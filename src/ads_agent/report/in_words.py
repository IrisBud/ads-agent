"""One change in plain words: what it is, what happens then, and how to undo it.

The page, ``ads-agent apply`` and ``ads-agent edit`` all use these sentences. The short form
with the exact settings, for tables and the audit log, is ``Action.describe``.
"""

from __future__ import annotations

from pydantic import BaseModel

from ads_agent.changes.actions import ACTIONS
from ads_agent.changes.actions.set_campaign_budget import sharing
from ads_agent.changes.models import Change
from ads_agent.changes.put_back import endings_of
from ads_agent.memory.endings import find
from ads_agent.memory.history import History
from ads_agent.report.wording import dates, day, joined, many, money, quoted
from ads_agent.snapshot.models import Campaign, Snapshot

FAR_BELOW = 0.7  # of the click price limit: then the limit hardly matters


class InWords(BaseModel):
    title: str
    effect: str = ""
    undo: str = "Undo it in Google Ads."


def in_words(change: Change, snapshot: Snapshot, history: History | None = None) -> InWords:
    write = getattr(_Writer(change, snapshot, history), change.action, None)
    if write is None:  # a change type without its own words yet
        return InWords(title=ACTIONS[change.action].describe(change, snapshot))
    words: InWords = write()
    return words


class _Writer:
    """One method for each change type."""

    def __init__(self, change: Change, snapshot: Snapshot, history: History | None) -> None:
        self.change = change
        self.snapshot = snapshot
        self.history = history
        self.campaign = snapshot.campaign(change.campaign_id)
        self.place = f"'{self.campaign.name}'" if self.campaign else "the campaign"

    def cash(self, value: float) -> str:
        return money(value, self.snapshot.account.currency)

    # ------------------------------------------------------ words and links

    def add_negative_keyword(self) -> InWords:
        exact = self.change.match_type == "EXACT"
        word = f"'{self.change.keyword_text}'"
        return InWords(
            title=f"Block {f'the search {word}' if exact else f'searches with {word}'}",
            effect=f"Your ad no longer shows for {'it, so it costs' if exact else 'them, so they'}"
            f"{'' if exact else ' cost'} nothing.",
            undo="Take the word off the campaign's list of negative keywords.",
        )

    def add_keyword(self) -> InWords:
        return InWords(
            title=f"Add the keyword '{self.change.keyword_text}'",
            effect="Your ad can also show for this search. The budget stays the same.",
            undo="Pause the keyword.",
        )

    def pause_keyword(self) -> InWords:
        keyword = self.snapshot.keyword(self.change.ad_group_id, self.change.criterion_id)
        return InWords(
            title=f"Pause the keyword '{keyword.text if keyword else '?'}'",
            effect="Your ad no longer shows because of this keyword.",
            undo="One click switches it on again.",
        )

    def set_search_partners(self) -> InWords:
        on = self.change.enabled
        return InWords(
            title=f"Switch {'on' if on else 'off'} other websites for {self.place}",
            effect="Your ads also show on Google's partner websites."
            if on
            else "Your ads then show on Google itself only.",
            undo="One click in the campaign's settings turns it back.",
        )

    def update_sitelink_url(self) -> InWords:
        link = self.snapshot.sitelink(self.change.asset_id)
        return InWords(
            title=f"Send the link '{link.link_text if link else '?'}' to {self.change.url}",
            effect="People land on a page that works. It was checked just before.",
            undo="Put the old address back.",
        )

    def set_keyword_final_url(self) -> InWords:
        return InWords(
            title=f"Send a keyword's visitors to {self.change.url}",
            effect="People land on the page made for that service.",
            undo="Put the old address back.",
        )

    # --------------------------------------------------------------- money

    def set_campaign_budget(self) -> InWords:
        new = self.change.daily_budget or 0
        if self.campaign is None or not self.campaign.daily_budget:
            return InWords(title=f"Set the daily budget of {self.place} to {self.cash(new)}")
        old = self.campaign.daily_budget
        return InWords(
            title=f"{'Raise' if new > old else 'Lower'} the daily budget of {self.place} "
            f"from {self.cash(old)} to {self.cash(new)}",
            effect=self._month(self.campaign, new),
            undo=f"Set it back to {self.cash(old)} the same way.",
        )

    def _month(self, campaign: Campaign, new: float) -> str:
        if campaign.status != "ENABLED":
            return "The campaign is paused, so nothing changes until you switch it on."
        changed = {campaign.budget_id or campaign.id: new}
        most, now = (
            self.cash(round(self.snapshot.most_per_month(budgets))) for budgets in (changed, None)
        )
        others = [c.name for c in sharing(campaign, self.snapshot)]
        shared = f" The same budget also pays for {quoted(others)}." if others else ""
        return f"All your ads together can then cost at most {most} a month, now {now}.{shared}"

    def set_click_limit(self) -> InWords:
        new = self.change.click_limit or 0
        old = self.campaign.click_limit if self.campaign else None
        both = " Both halves of the running test get it, so they can still be compared."
        return InWords(
            title=f"Pay at most {self.cash(new)}{f' instead of {self.cash(old)}' if old else ''} "
            f"for one click in {self.place}{'' if old else ', where there was no limit'}",
            effect=self._clicks(old, new) + (both if self.change.twin_campaign_id else ""),
            undo=f"Set it back to {self.cash(old)} the same way."
            if old
            else "Take the limit off in Google Ads, in the campaign's settings under 'Bidding'.",
        )

    def _clicks(self, old: float | None, new: float) -> str:
        price = self.campaign.click_price if self.campaign else None
        if price is None:
            return "Google then never pays more than that for one click."
        period = self.snapshot.current
        average = (
            f"From {dates(period.start, period.end)} a click cost {self.cash(price)} on average"
        )
        if old and new > old and price < old * FAR_BELOW:
            return f"{average}, far below the limit. So a higher limit probably changes little."
        if old and new > old:
            return (
                "Your ads can then win more expensive clicks too. The budget stays the same, so "
                "on days when it is used up, you get fewer clicks for it."
            )
        if new < price:
            return (
                f"{average}, more than that. So your ads lose some places to others, and the "
                "clicks you get are cheaper."
            )
        return f"{average}, so most clicks stay. Only the expensive ones fall away."

    # ----------------------------------------------------------------- ads

    def change_ad_text(self) -> InWords:
        lines = self.change.lines
        old, new = [line.old for line in lines], [line.new for line in lines]
        ad = self.snapshot.ad(self.change.ad_id)
        where = "the ad"
        if ad and ad.ad_group:
            where += f" of '{ad.ad_group}'{'' if self.snapshot.is_on(ad) else ' (paused)'}"
        known = self.history.endings if self.history else []
        ended = [find(known, self.change.ad_id, line.old) for line in lines]
        effect = ["Google checks the text, usually within a day. The ad's other lines stay."]
        if all(e and e.after == x.new for e, x in zip(ended, lines, strict=True)):
            title = f"Put {quoted(new)} back into {where}"
            effect.insert(0, f"{quoted(old)} {'goes' if len(old) == 1 else 'go'} out.")
        elif len(lines) == 1:
            title = f"Change '{old[0]}' to '{new[0]}' in {where}"
        else:
            title = f"Change {many(len(lines), 'line')} in {where}"
            effect.insert(0, joined([f"'{x.old}' becomes '{x.new}'" for x in lines]) + ".")
        if self.change.twin_ad_ids:
            effect.append("The copy of the ad in your running test gets it too.")
        if ends := endings_of(self.change, self.history):
            back = quoted(dict.fromkeys(e.after for e in ends))
            effect.append(
                f"It shows until {day(ends[0].last_day)}. The first report after that asks you "
                f"to put {back} back."
            )
        return InWords(title=title, effect=" ".join(effect), undo="Change it back the same way.")
