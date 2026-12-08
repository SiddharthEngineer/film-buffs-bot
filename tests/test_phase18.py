"""Phase 18: simpler server, retire_managed: for channels and categories the setup
script created. Phase 27: one #movies forum (info cards, layout)."""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest

import setup_server
from filmbuffs.cards import CARD_VERSION
from filmbuffs.db import Database
from filmbuffs.movies import MovieService
from filmbuffs.state import State
from filmbuffs.tmdb import Movie, TMDBError


async def add(db, tmdb_id, thread_id, title):
    await db.insert_movie(tmdb_id=tmdb_id, thread_id=thread_id, starter_message_id=thread_id,
                          title=title, year=2001, status="backlog", flags=[], genre_tags=[],
                          added_by=None, pitch=None, source="addmovie")


class FakeStarter:
    def __init__(self, mid, embeds=(), content=None):
        self.id, self.embeds, self.content, self.edits = mid, list(embeds), content, []

    async def edit(self, **kw):
        self.edits.append(kw)


class FakeThread:
    def __init__(self, tid, starter):
        self.id, self.starter, self.archived, self.edits = tid, starter, True, []

    async def edit(self, **kw):
        self.edits.append(kw)
        self.archived = kw.get("archived", self.archived)

    async def fetch_message(self, mid):
        assert mid == self.starter.id
        return self.starter


class FakeTMDB:
    def __init__(self, movie):
        self._movie = movie

    async def movie(self, tmdb_id):
        return self._movie


async def card_update(tmp_path, starter, movie=None):
    db = Database(tmp_path / "t.db")
    await db.connect()
    await add(db, 9, 900, "Film")
    thread = FakeThread(900, starter)
    svc = MovieService(SimpleNamespace(db=db, tmdb=FakeTMDB(movie),
                                       config=SimpleNamespace(guild_id=1)))

    async def find_post(_):
        return thread
    svc.find_post = find_post
    try:
        await svc.update_card(9)
        return thread, await db.get_movie(9)
    finally:
        await db.close()


# ------------------------------------------------------------- info cards (Phase 27)

def test_update_card_drops_old_fields_and_button(tmp_path):
    e = discord.Embed(title="Film (2001)")
    e.add_field(name="Pitch", value="old pitch")
    e.add_field(name="🚫 No spoilers in this post", value="[Already seen it?](x)")
    starter = FakeStarter(900, embeds=[e])
    thread, row = asyncio.run(card_update(tmp_path, starter))
    assert [k.get("archived") for k in thread.edits] == [False, True]   # put back
    (edit,) = starter.edits
    assert edit["view"] is None and edit["embed"].fields == []
    assert row["card_version"] == CARD_VERSION


def test_former_post_watch_starter_becomes_an_info_card(tmp_path):
    starter = FakeStarter(900, content="⚠️ Spoilers ahead for **Film (2001)**")
    movie = Movie(9, "Film", 2001, 100, "Plot", None, ["Drama"], ["Someone"])
    thread, row = asyncio.run(card_update(tmp_path, starter, movie))
    (edit,) = starter.edits
    assert edit["content"] is None and edit["embed"].title.startswith("Film")
    assert row["card_version"] == CARD_VERSION


def test_former_post_watch_starter_without_tmdb_is_retried(tmp_path):
    starter = FakeStarter(900, content="⚠️ Spoilers")
    with pytest.raises(TMDBError):
        asyncio.run(card_update(tmp_path, starter, None))
    assert starter.edits == []


# ------------------------------------------------------------- server.yaml

def test_layout():
    cfg = setup_server.load_config("server.yaml")
    layout = [(c["name"], [ch["name"] for ch in c["channels"]]) for c in cfg["categories"]]
    assert layout == [
        ("🎬 Film Buffs", ["welcome", "general", "watch-planning", "watch-log", "Voice", "movies"]),
        ("🏈 OSU/Canton", ["watch-planning", "watch-log", "chat", "voice"]),
        ("🔧 Admin", ["bot-logs", "letterboxd-feed", "ideas"]),
    ]
    keys = {ch["key"] for c in cfg["categories"] for ch in c["channels"]}
    assert {"movies", "watch_party"} <= keys and "movie_spoilers" not in keys
    assert [r["key"] for r in cfg["retire_managed"]] == [
        "channel:announcements", "channel:trailers", "channel:wrapped", "channel:discussions",
        "category:chat", "category:planning", "category:voice",
        "channel:pre_watch", "category:movies", "category:recap"]
    forum = next(ch for c in cfg["categories"] for ch in c["channels"] if ch["key"] == "movies")
    assert "button" not in forum["topic"] and "pitch" not in forum["topic"]


@pytest.mark.parametrize("old,new,err", [
    ('{key: "channel:wrapped",       name: wrapped}', '{key: "channel:ideas", name: ideas}',
     "both declared and retired"),
    ('{key: "channel:wrapped",       name: wrapped}', '{key: "wrapped", name: wrapped}',
     "channel:/category: key"),
])
def test_retire_managed_config_errors(tmp_path, old, new, err):
    src = Path("server.yaml").read_text()
    assert old in src
    p = tmp_path / "s.yaml"
    p.write_text(src.replace(old, new, 1))
    with pytest.raises(setup_server.ConfigError, match=err):
        setup_server.load_config(p)


# ------------------------------------------------------------- retire_managed plan

class Text(discord.TextChannel):
    def __init__(self, cid, name, category_id=None, messages=0):
        self.id, self.name, self.category_id, self._type = cid, name, category_id, 0
        self._n, self.deleted = messages, False

    async def history(self, limit=None):  # type: ignore[override]
        for i in range(min(self._n, limit or self._n)):
            yield i

    async def delete(self, reason=None):  # type: ignore[override]
        self.deleted = True


class Category(discord.CategoryChannel):
    def __init__(self, cid, name, guild):
        self.id, self.name, self._g, self.deleted = cid, name, guild, False

    @property
    def channels(self):  # type: ignore[override]
        return [c for c in self._g.chans.values() if getattr(c, "category_id", None) == self.id]

    async def delete(self, reason=None):  # type: ignore[override]
        self.deleted = True


class Guild:
    def __init__(self):
        self.chans = {}

    def get_channel(self, cid):
        return self.chans.get(cid)

    async def fetch_channel(self, cid):
        return self.chans[cid]

    async def fetch_channels(self):
        return [c for c in self.chans.values() if not c.deleted]


def reconciler(tmp_path, retire, chans):
    cfg = {"categories": [{"key": "info", "name": "Info",
                           "channels": [{"key": "general", "name": "general"}]}],
           "retire_managed": retire}
    state = State(tmp_path / "s.db")
    guild = Guild()
    for key, obj in chans.items():
        guild.chans[obj.id] = obj if not callable(obj) else obj(guild)
        state.set(key, key.split(":")[0], obj.id)
    return setup_server.Reconciler(guild, cfg, state), guild, state


def test_retire_managed_deletes_channels_then_category_and_forgets_keys(tmp_path):
    g = Guild()
    cat = Category(1, "💬 Chat", g)
    gen, tr = Text(2, "general", 1), Text(3, "trailers-and-news", 1)
    r, guild, state = reconciler(tmp_path, [
        {"key": "category:chat", "name": "💬 Chat"},
        {"key": "channel:trailers", "name": "trailers-and-news"}],
        {"category:chat": cat, "channel:general": gen, "channel:trailers": tr})
    g.chans = guild.chans
    asyncio.run(r.plan_retire_managed())
    assert [(c.op, c.what) for c in r.changes] == [
        ("-", "text channel 'trailers-and-news'"), ("-", 'category "💬 Chat"')]
    gen.category_id = None                     # #general was moved out by an earlier change
    for c in r.changes:
        asyncio.run(c.run())
    assert tr.deleted and cat.deleted and not gen.deleted
    assert state.get("channel:trailers") is None and state.get("category:chat") is None


def test_retire_managed_refuses_messages_wrong_name_and_undeclared_children(tmp_path):
    r, *_ = reconciler(tmp_path, [{"key": "channel:announcements", "name": "announcements"}],
                       {"channel:announcements": Text(3, "announcements", messages=1)})
    with pytest.raises(setup_server.ConfigError, match="has messages"):
        asyncio.run(r.plan_retire_managed())
    (tmp_path / "b").mkdir()
    r, *_ = reconciler(tmp_path / "b", [{"key": "channel:announcements", "name": "news"}],
                       {"channel:announcements": Text(3, "announcements")})
    with pytest.raises(setup_server.ConfigError, match="refusing to delete"):
        asyncio.run(r.plan_retire_managed())
    (tmp_path / "c").mkdir()
    g = Guild()
    r, guild, _ = reconciler(tmp_path / "c", [{"key": "category:chat", "name": "💬 Chat"}],
                             {"category:chat": Category(1, "💬 Chat", g)})
    guild.chans[5] = Text(5, "someone's channel", 1)     # unmanaged, would be orphaned
    g.chans = guild.chans
    with pytest.raises(setup_server.ConfigError, match="still holds"):
        asyncio.run(r.plan_retire_managed())


def test_retire_managed_forgets_what_is_already_gone(tmp_path):
    r, guild, state = reconciler(tmp_path, [{"key": "channel:wrapped", "name": "wrapped"}], {})
    state.set("channel:wrapped", "channel", 99)
    asyncio.run(r.plan_retire_managed())
    (change,) = r.changes
    assert change.op == ">"
    asyncio.run(change.run())
    assert state.get("channel:wrapped") is None


def test_group_vote_is_described_as_independent():
    cfg = setup_server.load_config("server.yaml")
    wp = next(ch for c in cfg["categories"] if c.get("_group") == "osu"
              for ch in c["channels"] if ch["name"] == "watch-planning")
    assert "completely independent from the server's weekly vote" in wp["topic"]
    assert len(wp["topic"]) <= 1024
    # Phase 19: the board says it in short; /info has the details (Phase 23).
    assert "Separate from the server's weekly vote." in Path("filmbuffs/monthly.py").read_text()
    from filmbuffs.info import info_sections
    text = info_sections(str, str, 15, ["OSU"])[1][1]
    assert "completely separate from the weekly one" in text


def test_retire_category_survives_unknown_channel_type(tmp_path):
    # Live 2026-12-08: a type-20 channel made fetch_channels raise InvalidData.
    import discord
    g = Guild()
    cat = Category(1, "🍿 Movies", g)
    gen = Text(2, "general", 9)
    r, guild, state = reconciler(tmp_path, [{"key": "category:movies", "name": "🍿 Movies"}],
                                 {"category:movies": cat, "channel:general": gen})
    g.chans = guild.chans

    async def boom():
        raise discord.InvalidData("Unknown channel type 20")
    guild.fetch_channels = boom
    guild.channels = [c for c in guild.chans.values()]
    asyncio.run(r.plan_retire_managed())
    asyncio.run(r.changes[0].run())
    assert cat.deleted and state.get("category:movies") is None


# ------------------------------------------- retag with a stale archived flag (Phase 27)

class StaleThread:
    """Cache says not archived, but Discord has it archived."""
    def __init__(self, tid, tags):
        self.id, self.applied_tags, self.archived, self.edits = tid, tags, False, []
        self.really_archived = True

    async def edit(self, **kw):
        if self.really_archived and kw.get("archived") is not False:
            raise discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"),
                                        {"code": 50083, "message": "Thread is archived"})
        self.edits.append(kw)
        self.really_archived = kw.get("archived", self.really_archived)


async def retag_setup(tmp_path, threads):
    db = Database(tmp_path / "t.db")
    await db.connect()
    for tid in threads:
        await add(db, tid, tid, f"Film {tid}")
    svc = MovieService(SimpleNamespace(db=db, config=SimpleNamespace(guild_id=1)))

    async def find_post(tmdb_id):
        return threads[tmdb_id]
    svc.find_post = find_post
    svc.applied_tags = lambda *a: [SimpleNamespace(id=1)]
    return db, svc


def test_retag_retries_when_the_cached_thread_is_stale(tmp_path):
    async def go():
        thread = StaleThread(5, [])
        db, svc = await retag_setup(tmp_path, {5: thread})
        try:
            assert await svc.retag(5, keep_archived=True) is True
        finally:
            await db.close()
        return thread
    thread = asyncio.run(go())
    assert [k.get("archived") for k in thread.edits] == [False, True]
    assert thread.really_archived


def test_retag_all_once_edits_only_wrong_posts_and_runs_once(tmp_path, monkeypatch):
    import filmbuffs.movies as m

    async def no_sleep(_):
        pass
    monkeypatch.setattr(m.asyncio, "sleep", no_sleep)

    async def go():
        ok = StaleThread(5, [SimpleNamespace(id=1)])
        wrong = StaleThread(6, [])
        db, svc = await retag_setup(tmp_path, {5: ok, 6: wrong})
        try:
            await svc.retag_all_once()
            assert await db.get_meta(m.TAGS_VERSION_KEY) == m.TAGS_VERSION
            wrong.applied_tags = []          # would be retagged again if it ran
            await svc.retag_all_once()
        finally:
            await db.close()
        return ok, wrong
    ok, wrong = asyncio.run(go())
    assert ok.edits == [] and len(wrong.edits) == 2
