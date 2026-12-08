"""Phase 27: #pre-watch and #post-watch merge into one #movies forum."""
import asyncio
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from filmbuffs.db import Database
from filmbuffs.state import State

spec = importlib.util.spec_from_file_location(
    "merge_movie_forums", Path(__file__).resolve().parent.parent / "scripts/merge_movie_forums.py")
merge_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge_mod)


async def seed(path: Path, *, orphan=False):
    db = Database(path)
    await db.connect()
    for tid, (pre, post) in {1: (100, 200), 2: (101, 201)}.items():
        await db.insert_movie(tmdb_id=tid, thread_id=pre, starter_message_id=pre, title=f"F{tid}",
                              year=2001, status="backlog", flags=[], genre_tags=["g_drama"],
                              added_by=None, pitch=None, source="addmovie")
        if not (orphan and tid == 2):
            await db.set_spoiler_post(tid, post, post + 1000)
    await db.insert_entry(dict(guid="g1", discord_user_id=5, username="sam", source="rss",
                               kind="review", tmdb_id=1, film_title="F1", film_year=2001,
                               state="posted", liked=0, rewatch=0,
                               letterboxd_url="https://letterboxd.com/sam/film/f1/"))
    await db.update_entry("g1", spoiler_message_id=7, movies_message_id=8, feed_message_id=9)
    await db.close()
    st = State(path)
    st.set("channel:movies", "channel", 10, {"targets": [1]})
    st.set("channel:movie_spoilers", "channel", 20, {"targets": [2]})
    for k, i in (("backlog", 11), ("g_drama", 12), ("spoilers", 13)):
        st.set(f"tag:movies:{k}", "tag", i, {"channel": 10})
    for k, i in (("reviews", 21), ("g_drama", 22), ("d_1990s", 23)):
        st.set(f"tag:movie_spoilers:{k}", "tag", i, {"channel": 20})
    st.db.close()


def rows(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        movies = {r["tmdb_id"]: dict(r) for r in conn.execute("SELECT * FROM movies")}
        entry = dict(conn.execute("SELECT * FROM letterboxd_entries").fetchone())
        state = {r["key"]: (r["discord_id"], r["extra"])
                 for r in conn.execute("SELECT * FROM managed_objects")}
        return movies, entry, state
    finally:
        conn.close()


def test_dry_run_changes_nothing(tmp_path, capsys):
    db = tmp_path / "t.db"
    asyncio.run(seed(db))
    before = rows(db)
    assert merge_mod.main(["--db", str(db), "--backup-dir", str(tmp_path / "b")]) == 0
    assert rows(db) == before and not (tmp_path / "b").exists()
    assert "Dry run" in capsys.readouterr().out


def test_apply_merges_posts_and_state_once(tmp_path, capsys):
    db = tmp_path / "t.db"
    asyncio.run(seed(db))
    args = ["--db", str(db), "--backup-dir", str(tmp_path / "b"), "--apply"]
    assert merge_mod.main(args) == 0
    (backup,) = (tmp_path / "b").iterdir()
    assert rows(backup)[2]["channel:movie_spoilers"][0] == 20           # pre-merge copy
    movies, entry, state = rows(db)
    assert (movies[1]["thread_id"], movies[1]["starter_message_id"]) == (200, 1200)
    assert (movies[2]["thread_id"], movies[2]["starter_message_id"]) == (201, 1201)
    assert movies[1]["spoiler_thread_id"] is None and movies[1]["spoiler_starter_message_id"] is None
    assert movies[1]["genre_tags"] == '["g_drama"]'
    assert entry["movies_message_id"] is None
    assert (entry["spoiler_message_id"], entry["feed_message_id"]) == (7, 9)
    assert state["channel:movies"] == (20, '{"targets": [2]}')
    assert state["channel:pre_watch"] == (10, '{"targets": [1]}')
    assert "channel:movie_spoilers" not in state
    tags = {k: v[0] for k, v in state.items() if k.startswith("tag:")}
    assert tags == {"tag:movies:reviews": 21, "tag:movies:g_drama": 22, "tag:movies:d_1990s": 23}

    capsys.readouterr()
    assert merge_mod.main(args) == 0                                     # re-run: no-op
    assert "Already merged" in capsys.readouterr().out
    assert rows(db) == (movies, entry, state)


def test_refuses_when_a_movie_has_no_post_watch_post(tmp_path):
    db = tmp_path / "t.db"
    asyncio.run(seed(db, orphan=True))
    before = rows(db)
    with pytest.raises(SystemExit, match="1 movie"):
        merge_mod.main(["--db", str(db), "--backup-dir", str(tmp_path / "b"), "--apply"])
    assert rows(db) == before


def test_bot_refuses_to_start_before_the_merge(tmp_path, monkeypatch):
    import filmbuffs.config as config_mod
    db = tmp_path / "t.db"
    asyncio.run(seed(db))
    monkeypatch.setattr(config_mod, "load_dotenv", lambda *a, **k: None)
    for k, v in (("DISCORD_TOKEN", "x"), ("DISCORD_GUILD_ID", "1"), ("TMDB_API_KEY", "k")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(config_mod, "State", lambda: State(db))
    with pytest.raises(RuntimeError, match="merge_movie_forums"):
        config_mod.Config()
