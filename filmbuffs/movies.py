"""Movie posts in the #movies forum: one per film, with its info card, members'
Letterboxd entries and the discussion. Shared by /addmovie, Letterboxd and backfill."""
from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from typing import TYPE_CHECKING

import discord

from .availability import FIELD_NAME as WATCH_FIELD, JUSTWATCH_CREDIT, Availability, card_line
from .cards import CARD_VERSION
from .tags import compose_tag_keys, genre_tag_keys
from .tmdb import Movie, TMDBError

if TYPE_CHECKING:
    from .bot import FilmBuffsBot

log = logging.getLogger(__name__)

ARCHIVED_THREAD = 50083
# Bump to re-check every post's tags once at startup (2: Phase 27 posts the
# card rebuild couldn't retag because their cached thread was stale).
TAGS_VERSION = "2"
TAGS_VERSION_KEY = "tags_version"

EMBED_COLOR = 0xE5A00D
# Fields older cards carry that are dropped on refresh: the pre-3R spoiler line,
# the pre-Phase 18 `pitch:`, and the no-spoilers reminder that linked the
# movie's #post-watch post (until the two forums merged).
OLD_FIELDS = ("Spoiler line", "Pitch", "🚫 No spoilers in this post")


def set_availability(e: discord.Embed, av: Availability | None) -> discord.Embed:
    """Put the "Where to watch (US)" field last (or drop it), and credit JustWatch
    in the footer whenever the field is shown (TMDB's terms)."""
    for i in reversed([i for i, f in enumerate(e.fields)
                       if f.name == WATCH_FIELD or f.name in OLD_FIELDS]):
        e.remove_field(i)
    text = card_line(av)
    if text:
        e.add_field(name=WATCH_FIELD, value=text, inline=False)
    # The footer used to say "👍 this message to vote for it"; 👍 no longer count.
    if text:
        e.set_footer(text=JUSTWATCH_CREDIT)
    else:
        e.remove_footer()
    return e


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


def added_by_text(added_by: discord.abc.User | int | str) -> str:
    """Plain name (Phase 19): `<@id>` in an embed shows as a raw ID on phones that
    haven't loaded the member. A bare ID (no name known) still falls back to it."""
    if isinstance(added_by, str):
        return added_by
    if isinstance(added_by, int):
        return f"<@{added_by}>"
    return discord.utils.escape_markdown(added_by.display_name)


def set_added_by(e: discord.Embed, name: str) -> discord.Embed:
    for i, f in enumerate(e.fields):
        if f.name == "Added by":
            e.set_field_at(i, name=f.name, value=name, inline=f.inline)
    return e


def build_embed(movie: Movie, added_by: discord.abc.User | int | str | None,
                availability: Availability | None = None) -> discord.Embed:
    e = discord.Embed(title=movie.display, url=movie.tmdb_url,
                      description=truncate(movie.overview, 600) or "*No synopsis on TMDB.*",
                      color=EMBED_COLOR)
    if movie.poster_url:
        e.set_thumbnail(url=movie.poster_url)
    e.add_field(name="Year", value=str(movie.year or "—"), inline=True)
    e.add_field(name="Runtime", value=movie.runtime_text or "—", inline=True)
    e.add_field(name="Director" if len(movie.directors) <= 1 else "Directors",
                value=", ".join(movie.directors) or "—", inline=True)
    e.add_field(name="Genres", value=", ".join(movie.genres) or "—", inline=False)
    e.add_field(name="Links",
                value=f"[TMDB]({movie.tmdb_url}) · [Letterboxd]({movie.letterboxd_url})",
                inline=False)
    if added_by is not None:
        e.add_field(name="Added by", value=added_by_text(added_by), inline=True)
    return set_availability(e, availability)


class MovieService:
    def __init__(self, bot: "FilmBuffsBot"):
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    @property
    def forum(self) -> discord.ForumChannel:
        ch = self.bot.get_channel(self.bot.config.channels["movies"])
        if not isinstance(ch, discord.ForumChannel):
            raise RuntimeError("#movies forum not found")
        return ch

    async def find_post(self, tmdb_id: int) -> discord.Thread | None:
        """The existing post for a movie. Forgets posts that were deleted by hand."""
        row = await self.bot.db.get_movie(tmdb_id)
        if row is None:
            return None
        thread = self.bot.get_channel(row["thread_id"])
        if thread is None:
            try:
                thread = await self.bot.fetch_channel(row["thread_id"])
            except discord.NotFound:
                log.warning("Post for TMDB %s (thread %s) was deleted; forgetting it",
                            tmdb_id, row["thread_id"])
                await self.bot.db.delete_movie(tmdb_id)
                return None
        return thread  # type: ignore[return-value]

    def applied_tags(self, status: str, flags: list[str], genres: list[str],
                     has_reviews: bool = False) -> list[discord.ForumTag]:
        keys = compose_tag_keys(status, flags, genres, self.bot.config.max_genre_tags,
                                has_reviews)
        tags = []
        for k in keys:
            if k not in self.bot.config.tags:
                log.error("Forum tag %s isn't in server.yaml", k)
                continue
            tag = self.forum.get_tag(self.bot.config.tags[k].id)
            if tag is not None:
                tags.append(tag)
            else:
                log.error("Forum tag %s (%s) is missing; re-run setup_server.py",
                          k, self.bot.config.tags[k].id)
        return tags

    async def ensure_post(self, movie: Movie, *, added_by: discord.abc.User | int | None,
                          status: str, source: str) -> tuple[discord.Thread, bool]:
        """Return (post, created). Creates the post if the movie has none yet."""
        async with self._locks[movie.id]:
            existing = await self.find_post(movie.id)
            if existing is not None:
                return existing, False

            genres = genre_tag_keys(movie.genres, self.bot.config.genre_map)
            # In Theaters / Streaming up front, so a new post needs no later edit.
            # If TMDB fails, the daily availability check fills them in.
            svc = getattr(self.bot, "availability", None)
            av = await svc.for_new_post(movie.id) if svc else None
            flags: list[str] = av.flags if av else []
            shown = added_by
            if isinstance(added_by, int):
                from .names import member_name
                shown = await member_name(self.bot, added_by)
            created = await self.forum.create_thread(
                name=truncate(movie.display, 100),
                embed=build_embed(movie, shown, av),
                applied_tags=self.applied_tags(status, flags, genres),
                reason=f"Movie post ({source})",
            )
            thread, message = created.thread, created.message
            uid = added_by if isinstance(added_by, int) or added_by is None else added_by.id
            await self.bot.db.insert_movie(
                tmdb_id=movie.id, thread_id=thread.id, starter_message_id=message.id,
                title=movie.title, year=movie.year, status=status, flags=flags,
                genre_tags=genres, added_by=uid, pitch=None, source=source,
                poster_url=movie.poster_url or "")
            await self.bot.db.set_card_version(movie.id, CARD_VERSION)
            if av is not None:
                await self.bot.db.set_availability(movie.id, av.to_json(), flags)
            log.info("Created post %s for TMDB %s (%s) via %s",
                     thread.id, movie.id, movie.display, source)
            return thread, True

    async def retag(self, tmdb_id: int, *, keep_archived: bool = False) -> bool:
        """Re-apply tags from the DB row (after a status or flag change, or a
        Letterboxd review being posted or removed). True if the tags changed."""
        row = await self.bot.db.get_movie(tmdb_id)
        thread = await self.find_post(tmdb_id)
        if row is None or thread is None:
            return False
        tags = self.applied_tags(row["status"], json.loads(row["flags"]),
                                 json.loads(row["genre_tags"]),
                                 await self.bot.db.has_posted_review(tmdb_id))
        if {t.id for t in tags} == {t.id for t in thread.applied_tags}:
            return False
        # Archived posts must be un-archived in the same edit, or Discord refuses it.
        was_archived = thread.archived
        extra = {"archived": False} if was_archived else {}
        try:
            await thread.edit(applied_tags=tags, reason="Movie tags", **extra)
        except discord.HTTPException as e:
            # The cached thread can be stale: update_card may have just re-archived
            # it (live 2026-12-08: 400 50083 "Thread is archived"). Un-archive and retry.
            if e.code != ARCHIVED_THREAD or was_archived:
                raise
            was_archived = True
            await thread.edit(applied_tags=tags, archived=False, reason="Movie tags")
        if was_archived and keep_archived:
            # Bulk refreshes would otherwise un-archive every post at once
            # (active-thread cap, DISCORD_NOTES).
            await thread.edit(archived=True, reason="Movie tags updated")
        return True

    async def retag_all_once(self) -> None:
        """One-off per TAGS_VERSION bump: re-apply every post's tags (only the
        posts whose tags are wrong get edited)."""
        if await self.bot.db.get_meta(TAGS_VERSION_KEY) == TAGS_VERSION:
            return
        rows = await self.bot.db.all_movies()
        fixed = 0
        for row in rows:
            try:
                if await self.retag(row["tmdb_id"], keep_archived=True):
                    fixed += 1
                    await asyncio.sleep(1)
            except discord.HTTPException:
                log.exception("Could not retag TMDB %s", row["tmdb_id"])
                return          # version not stored: tried again at the next start
        await self.bot.db.set_meta(TAGS_VERSION_KEY, TAGS_VERSION)
        log.info("Retagged %d of %d movie post(s)", fixed, len(rows))

    async def update_card(self, tmdb_id: int) -> None:
        """Re-render the info card: added by, where to watch (drops the old
        button and legacy fields). A starter that isn't an info card yet (a
        former #post-watch post, whose starter was a spoiler warning) gets a
        fresh card built from TMDB; raises TMDBError if TMDB can't be reached."""
        row = await self.bot.db.get_movie(tmdb_id)
        thread = await self.find_post(tmdb_id)
        if row is None or thread is None:
            return
        starter = await thread.fetch_message(row["starter_message_id"])
        av = Availability.from_json(row["availability"])
        kwargs: dict = {"view": None}   # removes the pre-Phase 18 button
        if starter.embeds and starter.embeds[0].title:
            e = starter.embeds[0]
            if row["added_by"]:
                from .names import member_name
                set_added_by(e, await member_name(self.bot, row["added_by"]))
            kwargs["embed"] = set_availability(e, av)
        else:
            movie = await self.bot.tmdb.movie(tmdb_id)
            if movie is None:
                raise TMDBError(f"TMDB has no movie {tmdb_id}")
            shown = None
            if row["added_by"]:
                from .names import member_name
                shown = await member_name(self.bot, row["added_by"])
            kwargs["embed"] = build_embed(movie, shown, av)
            kwargs["content"] = None
            kwargs["allowed_mentions"] = discord.AllowedMentions.none()
        was_archived = thread.archived
        if was_archived:
            await thread.edit(archived=False, reason="Updating the movie's info card")
        await starter.edit(**kwargs)
        await self.bot.db.set_card_version(tmdb_id, CARD_VERSION)
        if was_archived:
            # Put it back: guilds have a cap on active threads (DISCORD_NOTES), and
            # bulk refreshes would otherwise un-archive every post at once.
            await thread.edit(archived=True, reason="Info card updated")

    async def refresh_old_cards(self) -> None:
        """One-off per CARD_VERSION bump: bring existing posts' cards and tags up to date."""
        rows = await self.bot.db.movies_needing_card(CARD_VERSION)
        if rows:
            log.info("Refreshing %d info card(s) to version %d", len(rows), CARD_VERSION)
        for row in rows:
            try:
                await self.update_card(row["tmdb_id"])
                await self.retag(row["tmdb_id"], keep_archived=True)
            except (discord.HTTPException, TMDBError):
                # card_version isn't bumped, so it's tried again at the next start.
                log.exception("Could not refresh the card for TMDB %s", row["tmdb_id"])
            await asyncio.sleep(1)   # gentle on rate limits for bulk edits
