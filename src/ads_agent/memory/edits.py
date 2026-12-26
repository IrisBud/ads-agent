"""Google's change history in our own words: what was changed, from what to what."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, Field

from ads_agent.snapshot.gaql import pick
from ads_agent.snapshot.models import AdUrl, ChangeEvent, Snapshot

Kind = Literal[
    "budget",
    "price",
    "bidding",
    "networks",
    "hours",
    "places",
    "devices",
    "switch",
    "keywords",
    "page",
    "ad",
    "extras",
    "blocked",
    "people",
    "other",
]
Op = Literal["added", "removed", "on", "off", "changed"]

# Who sees the ads, where they land or what a click costs: worth two quiet weeks to compare.
BIG = {
    "budget",
    "price",
    "bidding",
    "networks",
    "hours",
    "places",
    "devices",
    "switch",
    "keywords",
    "page",
}
SOFT = {"ad", "extras"}  # what the ad says: shows in how many people click it

API = "GOOGLE_ADS_API"  # every connected program, Ads Agent too
OURS = "ADS_AGENT"  # not Google's word: set when a note shows that Ads Agent made the change
COPY = "OTHER"  # for example Google copying a campaign to start a test

STATUS: dict[str, Op] = {"ENABLED": "on", "PAUSED": "off", "REMOVED": "removed"}
BIDDING = (
    "biddingStrategy",
    "commission",
    "manualCpc",
    "manualCpm",
    "manualCpv",
    "maximizeConversions",
    "maximizeConversionValue",
    "percentCpc",
    "targetCpa",
    "targetCpm",
    "targetImpressionShare",
    "targetRoas",
)
CLICK_LIMIT = "targetSpend.cpcBidCeilingMicros"
PEOPLE = ("ageRange", "gender", "parentalStatus", "incomeRange", "userList", "userInterest")
DEVICE_IDS = ("30000", "30001", "30002", "30004")


class Edit(BaseModel):
    """One change. ``thing`` names it, ``ref`` is Google's id for it within its campaign."""

    id: str
    at: dt.datetime = Field(description="In the account's own time zone")
    by: str = Field(description="Where it was made, in Google's words")
    kind: Kind
    op: Op
    campaign_id: str | None = None
    ad_group_id: str | None = None
    thing: str = ""
    ref: str = ""
    old: float | None = None
    new: float | None = None
    both: bool = Field(False, description="An ad that both halves of a test show")

    def key(self) -> tuple[str, str]:
        """What was changed. The same thing has the same key in both halves of a test: only
        ads and ad groups get new ids there."""
        if self.kind in ("ad", "page"):
            return self.kind, ""
        return self.kind, self.thing if self.kind == "switch" else (self.ref or self.thing)


def read_edits(snapshot: Snapshot) -> list[Edit]:
    """Oldest first. What has no effect by itself (a photo in the library) is left out."""
    names = _Names(snapshot)
    edits = []
    for event in snapshot.changes:
        try:
            at = dt.datetime.fromisoformat(event.changed_at)
        except ValueError:
            continue
        ad_id = event.resource_name.rsplit("/", 1)[-1] if event.resource_type == "AD" else ""
        ad = names.ads.get(ad_id)
        group = event.ad_group_id or (ad.ad_group_id if ad else None)
        campaign = event.campaign_id or (ad.campaign_id if ad else None) or names.campaign_of(group)
        for number, (kind, op, more) in enumerate(_read(event, names)):
            edits.append(
                Edit(
                    id=f"{event.id or event.changed_at}/{number}",
                    at=at,
                    by=event.client_type,
                    kind=kind,
                    op=op,
                    campaign_id=campaign,
                    ad_group_id=group,
                    both=ad_id in names.shared_ads,
                    **more,
                )
            )
    return sorted(edits, key=lambda e: e.at)


class _Names:
    """Google often gives only an id; the snapshot, or an older change, knows the name."""

    def __init__(self, snapshot: Snapshot) -> None:
        trials = {c.id for c in snapshot.every_campaign if c.base_id}
        self.ads: dict[str, AdUrl] = {}
        self.shared_ads: set[str] = set()
        for ad in snapshot.ad_urls:
            if ad.ad_id in self.ads:  # Google shows the same ad in both halves of a test
                self.shared_ads.add(ad.ad_id)
            if ad.ad_id not in self.ads or ad.campaign_id not in trials:
                self.ads[ad.ad_id] = ad
        self.groups = {k.ad_group_id: k.ad_group_name for k in snapshot.keywords}
        self.keywords = {k.criterion_id: k.text for k in snapshot.keywords}
        self.links = {s.asset_id for s in snapshot.sitelinks}
        self._campaigns = {ad.ad_group_id: ad.campaign_id for ad in snapshot.ad_urls}
        self._campaigns |= {k.ad_group_id: k.campaign_id for k in snapshot.keywords}
        for event in snapshot.changes:
            seen = {**event.old, **event.new}
            if "keyword" in seen and "criterionId" in seen:
                self.keywords[str(seen["criterionId"])] = pick(seen, "keyword.text", "")
            if event.resource_type == "AD_GROUP" and "name" in seen:
                self.groups[event.resource_name.rsplit("/", 1)[-1]] = seen["name"]

    def campaign_of(self, ad_group_id: str | None) -> str | None:
        return self._campaigns.get(ad_group_id or "")


Found = Iterator[tuple[Kind, Op, dict[str, Any]]]


def _read(event: ChangeEvent, names: _Names) -> Found:
    kind, tail = event.resource_type, event.resource_name.rsplit("/", 1)[-1]
    whole: Op = {"CREATE": "added", "REMOVE": "removed"}.get(event.operation, "changed")  # type: ignore[assignment]
    op = STATUS.get(event.new.get("status", ""), whole) if whole == "changed" else whole
    if kind == "CAMPAIGN" and whole == "changed":
        yield from _campaign(event)
    elif kind == "CAMPAIGN":
        yield "switch", whole, {}
    elif kind == "CAMPAIGN_BUDGET" and whole == "changed":
        yield "budget", op, _amounts(event, "amountMicros")
    elif kind == "AD_GROUP":
        name = {"thing": names.groups.get(tail, ""), "ref": tail}
        if whole != "changed" or "status" in event.fields:
            yield "switch", op, name
        elif "cpcBidMicros" in event.fields:
            yield "price", op, name | _amounts(event, "cpcBidMicros")
        else:
            yield "other", op, name
    elif kind in ("AD_GROUP_CRITERION", "CAMPAIGN_CRITERION"):
        yield _criterion(event, names, op, tail.rsplit("~", 1)[-1])
    elif kind in ("AD", "AD_GROUP_AD"):
        page = any("finalUrls" in f for f in event.fields) and whole == "changed"
        yield "page" if page else "ad", op, {"ref": tail.rsplit("~", 1)[-1]}
    elif kind in ("CAMPAIGN_ASSET", "AD_GROUP_ASSET", "CUSTOMER_ASSET"):
        *_, asset, what = ("", *tail.split("~"))
        yield "extras", op, {"thing": what, "ref": asset}
    elif kind == "ASSET" and event.fields and whole == "changed":
        field = next((f.split(".")[0] for f in event.fields if "Asset." in f), "")
        what = "SITELINK" if tail in names.links else field.removesuffix("Asset").upper()
        yield "extras", "changed", {"thing": what, "ref": tail}
    elif kind == "AD_GROUP_BID_MODIFIER":
        yield "devices", op, {"ref": tail.rsplit("~", 1)[-1]}


def _campaign(event: ChangeEvent) -> Found:
    rest = list(event.fields)

    def take(*starts: str) -> list[str]:
        found = [f for f in rest if f.startswith(starts)]
        rest[:] = [f for f in rest if f not in found]
        return found

    if take(*BIDDING):
        take("targetSpend")  # part of the same switch
        now = next((k for k in (*BIDDING, "targetSpend") if k in event.new), "")
        yield "bidding", "changed", {"thing": now}
    if take(CLICK_LIMIT):
        yield "price", "changed", _amounts(event, CLICK_LIMIT)
    for field in take("networkSettings."):
        on: Op = "on" if pick(event.new, field) else "off"
        yield "networks", on, {"thing": field.split(".")[1]}
    if take("status"):
        yield "switch", STATUS.get(event.new.get("status", ""), "changed"), {}
    if take("geoTargetTypeSetting"):
        yield "places", "changed", {}
    if take("campaignBudget"):
        yield "budget", "changed", {}
    if rest:
        yield "other", "changed", {"thing": rest[0]}


def _criterion(
    event: ChangeEvent, names: _Names, op: Op, ref: str
) -> tuple[Kind, Op, dict[str, Any]]:
    """Google keeps keywords, blocked words, places, hours and age groups in one kind of list."""
    seen = {**event.old, **event.new}
    more: dict[str, Any] = {"ref": ref}
    if "bidModifier" in seen:
        more["new"] = event.new.get("bidModifier")
    if "keyword" in seen:
        more["thing"] = pick(seen, "keyword.text", "")
        return "blocked" if seen.get("negative") else "keywords", op, more
    if "finalUrls" in event.fields:
        more["thing"] = names.keywords.get(ref, "")
        return "page", "changed", more
    if "cpcBidMicros" in event.fields:
        return "price", "changed", more | _amounts(event, "cpcBidMicros")
    if "adSchedule" in seen:
        return "hours", op, more
    if any(p in seen for p in PEOPLE):
        left_out = op == "added" and seen.get("negative")
        return "people", "off" if left_out else op, more | {"thing": _group(seen)}
    if "device" in seen or ref in DEVICE_IDS:
        return "devices", op, more
    if event.resource_type == "AD_GROUP_CRITERION":
        if ref in names.keywords:
            return "keywords", op, more | {"thing": names.keywords[ref]}
        return "people", op, more
    # For a place Google names no details; a language (id 1000 to 1999) is no change of reach.
    language = "language" in seen or (len(ref) == 4 and ref.startswith("1"))
    return "other" if language else "places", op, more


def _group(seen: dict[str, Any]) -> str:
    """'AGE_RANGE_18_24' -> '18 to 24', 'MALE' -> 'men'."""
    age = str(pick(seen, "ageRange.type", ""))
    if age:
        years = age.removeprefix("AGE_RANGE_").lower().replace("_up", " and older")
        return "unknown age" if years == "undetermined" else f"age {years.replace('_', ' to ')}"
    gender = str(pick(seen, "gender.type", ""))
    return {"MALE": "men", "FEMALE": "women", "UNDETERMINED": "unknown gender"}.get(gender, "")


def _amounts(event: ChangeEvent, field: str) -> dict[str, Any]:
    def amount(side: dict[str, Any]) -> float | None:
        value = pick(side, field)
        return None if value is None else round(float(value) / 1_000_000, 2)

    return {"old": amount(event.old), "new": amount(event.new)}
