"""Phase 27, one-off: merge #pre-watch and #post-watch into one #movies forum (DB only).

Run in /srv/film-buffs-bot with the bot stopped, after deploying, BEFORE
`setup_server.py --apply`:

    uv run scripts/merge_movie_forums.py            # dry run: prints what it would do
    uv run scripts/merge_movie_forums.py --apply

What it does, in one transaction (after a backup copy in backups/):
  • every movie's post becomes its #post-watch post: movies.thread_id and
    starter_message_id take spoiler_thread_id / spoiler_starter_message_id,
    which are cleared;
  • Letterboxd "logged this" notes in #pre-watch are forgotten
    (letterboxd_entries.movies_message_id = NULL; the posts are deleted with
    the forum);
  • setup state: `channel:movies` takes the post-watch forum's ID and its tag
    IDs (tag:movie_spoilers:* → tag:movies:*); the pre-watch forum is kept as
    `channel:pre_watch` so server.yaml's retire_managed can delete it; the old
    pre-watch tag keys are dropped.

Nothing on Discord changes; setup_server.py does the renaming, moving, tags
and deleting afterwards. Safe to re-run: once merged it says so and stops.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "filmbuffs.db"
BACKUP_DIR = ROOT / "backups"


def merge(conn: sqlite3.Connection, *, apply: bool) -> list[str]:
    """Return what was (or would be) done. Raises SystemExit on a refusal."""
    state = {k: (kind, did, extra) for k, kind, did, extra in conn.execute(
        "SELECT key, kind, discord_id, extra FROM managed_objects")}
    if "channel:movie_spoilers" not in state:
        return ["Already merged (no channel:movie_spoilers in the setup state); nothing to do."]
    if "channel:movies" not in state:
        raise SystemExit("channel:movies is missing from the setup state; refusing.")

    orphans = conn.execute(
        "SELECT tmdb_id, title FROM movies WHERE spoiler_thread_id IS NULL "
        "OR spoiler_starter_message_id IS NULL").fetchall()
    if orphans:
        names = ", ".join(f"{t} (TMDB {i})" for i, t in orphans[:10])
        raise SystemExit(f"{len(orphans)} movie(s) have no #post-watch post: {names}. "
                         "Their only post is in #pre-watch, which is about to be deleted. "
                         "Fix them first; refusing.")

    n_movies = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
    n_notes = conn.execute("SELECT COUNT(*) FROM letterboxd_entries "
                           "WHERE movies_message_id IS NOT NULL").fetchone()[0]
    old_tags = sorted(k for k in state if k.startswith("tag:movies:"))
    moved_tags = sorted(k for k in state if k.startswith("tag:movie_spoilers:"))
    pre_id, post_id = state["channel:movies"][1], state["channel:movie_spoilers"][1]
    done = [
        f"{n_movies} movies: post → their #post-watch post",
        f"{n_notes} Letterboxd #pre-watch notes forgotten",
        f"channel:pre_watch = {pre_id} (the #pre-watch forum, for retire_managed)",
        f"channel:movies = {post_id} (the #post-watch forum)",
        f"{len(moved_tags)} tag keys tag:movie_spoilers:* → tag:movies:*",
        f"{len(old_tags)} old #pre-watch tag keys dropped: "
        + ", ".join(k.rsplit(':', 1)[1] for k in old_tags),
    ]
    if not apply:
        return done

    now = datetime.now(timezone.utc).isoformat()
    with conn:   # one transaction
        conn.execute("UPDATE movies SET thread_id = spoiler_thread_id, "
                     "starter_message_id = spoiler_starter_message_id, "
                     "spoiler_thread_id = NULL, spoiler_starter_message_id = NULL")
        conn.execute("UPDATE letterboxd_entries SET movies_message_id = NULL "
                     "WHERE movies_message_id IS NOT NULL")
        kind, _, extra = state["channel:movies"]
        conn.execute("INSERT OR REPLACE INTO managed_objects(key, kind, discord_id, extra, "
                     "updated_at) VALUES ('channel:pre_watch', ?, ?, ?, ?)",
                     (kind, pre_id, extra, now))
        kind, _, extra = state["channel:movie_spoilers"]
        conn.execute("UPDATE managed_objects SET discord_id=?, extra=?, updated_at=? "
                     "WHERE key='channel:movies'", (post_id, extra, now))
        conn.execute("DELETE FROM managed_objects WHERE key='channel:movie_spoilers'")
        conn.execute("DELETE FROM managed_objects WHERE key LIKE 'tag:movies:%'")
        for k in moved_tags:
            conn.execute("UPDATE managed_objects SET key=?, updated_at=? WHERE key=?",
                         ("tag:movies:" + k.split(":", 2)[2], now, k))
    return done


def backup(conn: sqlite3.Connection, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"filmbuffs-before-forum-merge-{stamp}.db"
    with sqlite3.connect(path) as out:
        conn.backup(out)
    path.chmod(0o600)
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--backup-dir", type=Path, default=BACKUP_DIR)
    args = ap.parse_args(argv)
    if not args.db.exists():
        raise SystemExit(f"{args.db} doesn't exist")
    conn = sqlite3.connect(args.db)
    try:
        lines = merge(conn, apply=False)
        if args.apply and not lines[0].startswith("Already merged"):
            print(f"Backup: {backup(conn, args.backup_dir)}")
            lines = merge(conn, apply=True)
        print(("Done:" if args.apply else "Dry run; would do:") if not
              lines[0].startswith("Already") else "")
        for line in lines:
            print(f"  {line}")
        if args.apply and not lines[0].startswith("Already"):
            print("Next: uv run setup_server.py (plan), then --apply.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
