"""Forum post pinning.

A forum allows one pinned post. Discord used to unpin the old one silently when
another was pinned; since late 2026 it refuses instead (400, code 30047
"Maximum number pinned threads in this channel reached (1)"). So unpin any other
pinned post in the same forum first.
"""
from __future__ import annotations

import discord


async def pin_post(thread: discord.Thread, reason: str) -> None:
    """Pin `thread` in its forum, unpinning whichever post is pinned there now."""
    guild = thread.guild
    # A pinned post never auto-archives (and archiving clears the pin), so it's active.
    for other in await guild.active_threads():
        if other.parent_id == thread.parent_id and other.id != thread.id and other.flags.pinned:
            await other.edit(pinned=False, reason=reason)
    await thread.edit(archived=False, pinned=True, reason=reason)
