"""Forum pins: Discord refuses a second pinned post (30047), so pin_post
unpins the forum's current one first."""
import asyncio
from types import SimpleNamespace

from filmbuffs.pins import pin_post


class Thread:
    def __init__(self, tid, parent_id, pinned=False, guild=None):
        self.id, self.parent_id, self.guild = tid, parent_id, guild
        self.flags = SimpleNamespace(pinned=pinned)
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)
        if "pinned" in kw:
            self.flags.pinned = kw["pinned"]


def test_pin_post_unpins_only_the_same_forums_pin_first():
    threads = []

    async def active_threads():
        return threads
    guild = SimpleNamespace(active_threads=active_threads)
    old = Thread(1, parent_id=10, pinned=True, guild=guild)
    other_forum = Thread(2, parent_id=20, pinned=True, guild=guild)
    unpinned = Thread(3, parent_id=10, guild=guild)
    new = Thread(4, parent_id=10, guild=guild)
    threads += [old, other_forum, unpinned, new]

    asyncio.run(pin_post(new, "This week's movie"))

    assert not old.flags.pinned and old.edits == [{"pinned": False, "reason": "This week's movie"}]
    assert other_forum.flags.pinned and other_forum.edits == []
    assert unpinned.edits == []
    assert new.flags.pinned and new.edits[-1]["archived"] is False


def test_pin_post_already_pinned_is_left_alone_then_repinned():
    async def active_threads():
        return [t]
    t = Thread(1, parent_id=10, pinned=True, guild=SimpleNamespace(active_threads=active_threads))
    asyncio.run(pin_post(t, "r"))
    assert t.edits == [{"archived": False, "pinned": True, "reason": "r"}]
