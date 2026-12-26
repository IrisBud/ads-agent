"""The file that remembers: ``memory/<account>.json`` in the data folder.

Google forgets changes after 30 days. Here they stay, with the reason when the change was made
with Ads Agent, and with the final verdict. It also knows which lines in ads show until a day.
One file per Google Ads account; it never leaves this computer.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from ads_agent.memory.edits import API, OURS, Edit, Kind, read_edits
from ads_agent.memory.endings import Ending, still_there, with_new
from ads_agent.memory.history import History, Look, Record, look_back
from ads_agent.snapshot.models import Snapshot
from ads_agent.storage.files import load_json, write_json

SETTLED_DAYS = 2  # Google can still count leads for the last days
SAME_MOMENT = dt.timedelta(minutes=5)  # between our note and Google's entry for the change


class Note(BaseModel):
    """Why a change was made: written down when Ads Agent makes it, or told later."""

    at: dt.datetime = Field(description="In the account's own time zone")
    kind: Kind
    campaign_id: str | None = None
    reason: str = ""
    ours: bool = Field(True, description="Made with Ads Agent; if not, only the reason is known")


class Memory(BaseModel):
    since: dt.date = Field(description="Every change from this day on is known")
    until: dt.date = Field(description="Up to this day")
    reported: dt.date | None = Field(None, description="Day of the newest report")
    edits: list[Edit] = Field(default_factory=list)
    notes: list[Note] = Field(default_factory=list)
    looks: dict[str, Look] = Field(default_factory=dict, description="Final ones, by record")
    endings: list[Ending] = Field(default_factory=list, description="Lines that show until a day")


class MemoryStore:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def load(self, customer_id: str) -> Memory | None:
        path = self._path(customer_id)
        return load_json(path, Memory) if path.exists() else None

    def update(self, snapshot: Snapshot, today: dt.date | None = None) -> History:
        """Add what is new in Google's history, look at every change again, and save.

        ``today`` is given when only the change history is new, right before changes are made.
        """
        is_report = today is None
        today = today or snapshot.current.end + dt.timedelta(days=1)
        memory = _merge(self.load(snapshot.account.customer_id), snapshot, today)
        history = look_back(
            snapshot, memory.edits, since=memory.since, today=today, settled=memory.looks
        )
        history.previous = memory.reported
        history.endings = memory.endings
        if is_report:
            memory.reported = today
        done = snapshot.current.end - dt.timedelta(days=SETTLED_DAYS)
        for record in history.records:
            record.reasons = _reasons(record, memory.notes)
            look = record.look
            # "Can't be compared" is never final here: Google may just not have answered today.
            compared = look and look.final and look.outcome != "unknown"
            if look and compared and look.after and look.after.end <= done:
                memory.looks[record.id] = look
        self._save(snapshot.account.customer_id, memory)
        return history

    def note(
        self,
        customer_id: str,
        notes: list[Note],
        endings: Iterable[Ending] = (),
        gone: Iterable[tuple[str, str]] = (),
    ) -> None:
        """Right after a change was made: why, which lines have a last day, and which are gone.

        ``gone`` holds the ad and the line. ``update`` has always run before.
        """
        memory = self.load(customer_id)
        if memory:
            memory.notes += notes
            left = set(gone)
            memory.endings = with_new(
                [e for e in memory.endings if (e.ad_id, e.line) not in left], list(endings)
            )
            self._save(customer_id, memory)

    def _save(self, customer_id: str, memory: Memory) -> None:
        write_json(self._path(customer_id), memory, private=True)

    def _path(self, customer_id: str) -> Path:
        return self.folder / f"{customer_id}.json"


def _merge(known: Memory | None, snapshot: Snapshot, today: dt.date) -> Memory:
    """What is remembered plus what Google still knows."""
    since = snapshot.changes_since or today
    memory = known.model_copy() if known else Memory(since=since, until=today)
    if memory.until < since:  # over a month without a report: nobody knows what changed then
        memory.since = since
    memory.until = max(today, memory.until)
    by_id = {e.id: e for e in [*memory.edits, *read_edits(snapshot)]}
    memory.edits = sorted(by_id.values(), key=lambda e: e.at)
    for edit in memory.edits:
        if edit.by == API and any(note.ours and _made(note, edit) for note in memory.notes):
            edit.by = OURS
    memory.endings = still_there(memory.endings, snapshot)
    return memory


def _made(note: Note, edit: Edit) -> bool:
    same = note.kind == edit.kind and note.campaign_id == edit.campaign_id
    return same and abs(note.at - edit.at) <= SAME_MOMENT


def _reasons(record: Record, notes: list[Note]) -> list[str]:
    fitting = [n for n in notes if n.reason and any(_made(n, e) for e in record.edits)]
    return list(dict.fromkeys(n.reason for n in sorted(fitting, key=lambda n: n.at)))


def account_time(time_zone: str, now: dt.datetime | None = None) -> dt.datetime:
    """Now, the way Google's change history writes it: in the account's time zone, no offset."""
    now = now or dt.datetime.now(dt.UTC)
    try:
        return now.astimezone(ZoneInfo(time_zone)).replace(tzinfo=None)
    except (ZoneInfoNotFoundError, ValueError):  # Windows can lack the list of time zones
        return now.astimezone().replace(tzinfo=None)
