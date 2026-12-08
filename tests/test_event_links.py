"""Phase 27 follow-up: open weekly and group events point at the movie's
current #movies post (refreshed at every start; only wrong ones are edited)."""
import asyncio
from datetime import datetime, timezone

import discord

from test_phase10 import make


class FakeEvent:
    def __init__(self, eid, description, location=None):
        self.id, self.description, self.location = eid, description, location
        self.status = discord.EventStatus.active
        self.end_time = datetime(2026, 12, 14, tzinfo=timezone.utc)
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)
        self.description = kw.get("description", self.description)
        self.location = kw.get("location", self.location)
        return self


class FakeGuild:
    id = 1

    def __init__(self, events):
        self.events = {e.id: e for e in events}

    def get_scheduled_event(self, eid):
        return self.events.get(eid)

    async def fetch_scheduled_event(self, eid):
        return self.events[eid]


def test_weekly_event_gets_the_movies_post_and_is_left_alone_after(tmp_path):
    async def go():
        db, bot = await make(tmp_path)
        try:
            ev = FakeEvent(50, "old text", "https://discord.com/channels/1/999")  # old post
            bot.get_guild = lambda gid: FakeGuild([ev])
            await db.create_week("2026-12-07", state="picked")
            await db.update_week("2026-12-07", winner_tmdb_id=3, event_id=50)
            assert await bot.weekly.refresh_events() == 1
            assert await bot.weekly.refresh_events() == 0      # already right
            return ev
        finally:
            await db.close()
    ev = asyncio.run(go())
    (edit,) = ev.edits
    assert edit["location"] == "https://discord.com/channels/1/103"
    assert "https://discord.com/channels/1/103" in edit["description"]
    assert edit["end_time"] == ev.end_time


def test_group_event_text_gets_the_movies_post(tmp_path):
    async def go():
        db, bot = await make(tmp_path)
        try:
            ev = FakeEvent(60, "OSU's movie for December 2026: Film 4 (2004). "
                               "Post: https://discord.com/channels/1/999")
            bot.get_guild = lambda gid: FakeGuild([ev])
            await db.create_month("osu", "2026-12")
            await db.update_month("osu", "2026-12", state="picked", winner_tmdb_id=4,
                                  event_id=60)
            assert await bot.osu.refresh_events() == 1
            assert await bot.osu.refresh_events() == 0
            return ev
        finally:
            await db.close()
    ev = asyncio.run(go())
    (edit,) = ev.edits
    assert edit["description"].endswith("Post: https://discord.com/channels/1/104")
    assert "Film 4 (2004)" in edit["description"]
