# Film Buffs bot

A custom Discord bot plus an infrastructure-as-code setup script for **Film Buffs**, a private Discord server where a group of friends picks, watches and talks about movies.

- **Movies** live as posts in the `#pre-watch` forum (key `movies`; was `#movies`), one per film, created by the bot from TMDB data.
- **Letterboxd** is where people log what they watch. The bot pulls those logs in and keeps everything in SQLite, so we can build engagement stats later.
- **Spoilers** are kept out of `#pre-watch` entirely; each film gets a companion post in `#post-watch` (created together with its `#pre-watch` post; the two link to each other in text), tagged with its genres, its decade and 📓 Reviews once a Letterboxd review is posted there.
- **Weekly movie**: each member has one nomination (`/nominate`); every eligible nominated film is on the ballot in `#watch-planning` (`/vote`). The 🎬 weekly vote is always open and closes Sunday night (ranked choice, instant runoff; rankings carry over week to week), then the watch week with a server event. Picks are announced in `#watch-planning`; opt-in `@Weekly Pings` pings with the 🔔 Pings button on the ballot; members with it who still need to act are @mentioned in `#general` at 9 AM CT on Thursday (no nomination yet) and Sunday (top 3 not ranked yet). Reactions on posts don't count as votes.
- **Private groups** (`server.yaml` `groups:`): a role-gated category per group of friends (`#watch-planning`, `#watch-log`, `#chat`, `#voice`) with its own nominations and its own 🌙 monthly vote: it closes on the last day of the month before, the film is watched during its month and discussed in the group's `#voice` on the 1st. Its picks are announced in its `#watch-log`, pinging an opt-in `@<Group> Pings` role (🔔 Pings on its ballot). Nothing about a group shows outside its category; a group can pick any film it hasn't picked before.

| Doc | What's in it |
|---|---|
| [docs/STATUS.md](docs/STATUS.md) | What is built and live right now, known issues |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Remaining phases, agreed design decisions, open questions |
| [docs/DISCORD_NOTES.md](docs/DISCORD_NOTES.md) | Discord / TMDB / Letterboxd behavior we verified, and the limits that shaped the design |
| [CLAUDE.md](CLAUDE.md) | Working conventions for coding sessions on this repo |

## Stack

Python 3.12+ (the VPS runs 3.14), `discord.py` 2.7, `aiohttp`, `aiosqlite`, `feedparser`, `PyYAML`. Runs on the VPS as the systemd service `film-buffs-bot`, logging to journald. All stored times are UTC; display times are America/Chicago.

## Layout

```
filmbuffs/            the bot package (python -m filmbuffs)
  bot.py              bot class, startup, command sync (guild-only)
  config.py           .env + server.yaml + IDs from the state DB
  db.py               SQLite schema + migrations (data/filmbuffs.db)
  tmdb.py             TMDB client: search, details, autocomplete
  movies.py           movie posts in #pre-watch (create, embed, tags)
  weekly.py           weekly pick: ballot, ranked vote (instant runoff), watch week
  vote_ui.py          the Vote button and the private ranking picker
  tags.py             which forum tags a post carries (5-tag limit)
  spoilers.py         post-watch discussions (companion posts, Mark as spoiler)
  letterboxd.py       Letterboxd RSS: linking, polling, posting entries
  backfill.py         Letterboxd export parsing + TMDB title matching
  sync.py             full sync from a Letterboxd export (/letterboxd sync, backfill.py)
  backup.py           nightly SQLite backups, newest 3 kept
  botlogs.py          posts errors to #bot-logs (throttled)
  cogs/               slash commands, listeners, background loops
backfill.py           shell version of /letterboxd sync for the owner (dry run by default)
setup_server.py       reconciles the Discord server to server.yaml
filmbuffs/state.py    which Discord objects setup_server.py manages
server.yaml           declared server layout (channels, perms, tags, messages)
scripts/              one-off tools (check_connection.py)
deploy/               systemd unit
tests/                pytest
```

## First-time setup

There are two copies on the VPS:

- `~/src/film-buffs-bot`: for coding and `uv run pytest`. No `.env`, so it can't reach Discord.
- `/srv/film-buffs-bot`: the live copy the systemd service runs. Holds `.env`, `data/` and `backups/`. Only `deploy/deploy.sh` changes its code.

```bash
# coding copy
git clone https://github.com/SiddharthEngineer/film-buffs-bot.git ~/src/film-buffs-bot
cd ~/src/film-buffs-bot && uv sync

# live copy
sudo install -d -o deploy -g srv -m 2775 /srv/film-buffs-bot
git clone https://github.com/SiddharthEngineer/film-buffs-bot.git /srv/film-buffs-bot
cd /srv/film-buffs-bot
uv sync                                  # creates .venv from pyproject.toml + uv.lock
cp .env.example .env && chmod 600 .env   # then fill in the three values
```

As VPS administrator, provision the dedicated service account and private paths, then review and install the unit as described in the [service account runbook](deploy/SECURITY-MIGRATION.md).

`.env` needs `DISCORD_TOKEN`, `DISCORD_GUILD_ID` and `TMDB_API_KEY` (a TMDB v3 key or v4 read-access token both work).

Discord application settings: **Message Content** and **Server Members** intents on (Server Members since Phase 19: ping roles for new members, names on bot pages), **Presence** off, Public Bot off. The bot won't log in if the code asks for Server Members and the portal has it off. Invite with scopes `bot applications.commands` and permissions integer `2832634816326736` (View Channels, Manage Channels, Manage Roles, Manage Threads, Send Messages, Send Messages in Threads, Manage Messages, Pin Messages, Manage Webhooks, Embed Links, Add Reactions, Read Message History, Send Polls, Create Events). Pin Messages (added in Phase 5; used for the forum pins) is a separate permission from Manage Messages now. Manage Roles is only there because Discord requires it to set channel permission overwrites.

Check the connection (read-only, from `/srv/film-buffs-bot`):

```bash
sudo -u film-buffs-bot .venv/bin/python scripts/check_connection.py
```

## Changing the server layout

Edit `server.yaml` in the coding copy, commit, push and deploy, then in `/srv/film-buffs-bot`:

```bash
sudo -u film-buffs-bot .venv/bin/python setup_server.py           # plan
sudo -u film-buffs-bot .venv/bin/python setup_server.py --apply   # asks to confirm
```

- Every object has a stable `key`; the script tracks key → Discord ID in `data/filmbuffs.db`, so renames in YAML rename in Discord rather than duplicating. Never change a key.
- Only declared permission targets are managed; other overwrites are reported and left alone.
- Nothing is deleted except channels listed by ID under `retire:` (name must match, text channels with messages are refused unless `allow_messages: true`, categories only when empty).
- After an apply, run the plan again: it should say "No changes".

## Running the bot

```bash
uv run pytest -q                           # unit tests (coding copy)
deploy/deploy.sh                           # ship origin/main to the live copy and restart
deploy/deploy.sh <commit>                  # roll back to (or deploy) a specific commit
journalctl -u film-buffs-bot -f            # live logs
```

`deploy/deploy.sh` (run from either copy) checks the live copy has no local edits, checks out `origin/main` there, runs `uv sync --frozen`, flags unit differences for administrator review, restarts the service and prints the last log lines. Push first: the live copy pulls from GitHub, not from `~/src`.

Dependencies live in `pyproject.toml` (locked in `uv.lock`); add one with `uv add <pkg>`. The service runs `.venv/bin/python` directly, so it doesn't need uv at runtime. The unit template is `deploy/film-buffs-bot.service`. The VPS administrator manages the installed unit separately. See the [service account migration](deploy/SECURITY-MIGRATION.md) for user, permissions, and cutover checks.

## Commands

| Command | Where | What it does |
|---|---|---|
| `/addmovie title:<pick from list>` | any channel | Creates the movie's posts in `#pre-watch` and `#post-watch` (or links the existing one) without nominating it. Free text is rejected; pick from the autocomplete. |
| `/nominate [title]` (or **📋 Nominate** on a board) | any channel | Privately shows your one nomination with buttons: **🔎 Nominate a film / Change nomination** (type a title, pick from the TMDB matches), **🎬 Nominate <film>** when you're inside that film's `#pre-watch` or `#post-watch` post, and **🗑️ Withdraw**. With `title:` (autocomplete) it nominates straight away. Nominating creates the film's posts if there are none (like `/addmovie`) and replaces your old nomination. In a private group's channels it uses that group's nominations. |
| `/vote` (or **🗳️ Vote** on a board) | any channel | Opens the same private ranking picker as the board's Vote button for the open vote (in a group's channels: that group's monthly vote). |
| **🗳️ Vote** on the 🎬 or a group's 🌙 ballot | `#watch-planning` (main or a group's) | Any time: rank as many films as you like, best first, in a private picker (Undo last / Clear). Each vote's rankings are separate and carry over to its next vote; films that leave the ballot drop out and later ranks move up. 🆕 marks films that joined since you last ranked. |
| **🔔 Pings** on a ballot | `#watch-planning` (main or a group's) | Toggles `@Weekly Pings` on the weekly ballot, or the group's `@<Group> Pings` on a group's ballot (members only). The role also brings the 9 AM nominate / vote reminders (Phase 25). Group membership roles are assigned by an admin in Discord. |
| `/schedule` | any channel | This and next week's movie or vote and your nominations. In a group's channels: that group's this and next month's movie or vote (with the discussion time) and your nominations there. |
| `/watchlist show [user1…user6]` · `clear` | any channel | A private report from the **linked** Letterboxd accounts' public watchlists (`/letterboxd link`; read from Letterboxd, at most every 6 hours). No users: your own watchlist (an error if you haven't linked an account). One user: theirs. Two users: the films on **both** (the intersection). Three or more: every film on two or more of their watchlists, most shared first, with a count and whose lists it's on. Named users only; you're not added. `clear` removes yours. |
| `/help` | any channel | Privately lists every command you can use, grouped, with clickable links (admins also see `/admin`). Just the commands. |
| `/info` | any channel | Privately explains how everything works: nominating, voting and ties, results, post tags, Letterboxd link / sync / watchlists, pings, ideas. Members of a private group also get a section on its monthly vote (`filmbuffs/info.py`). |
| Apps → **Mark as spoiler** | any message in a `#pre-watch` post | Moves the message into the movie's post-watch discussion as its author, then deletes the original. |
| `/letterboxd link [username]` · `unlink` | any channel | Same as 🔗 **Link Letterboxd** on `#welcome`. Links your Letterboxd account (no username: shows which one is linked and your last sync). `unlink` stops posting. |
| `/letterboxd sync file:` | any channel | Same as 📦 **Sync History** on `#welcome`. Upload your Letterboxd export zip. Shows a preview (new / changed / removed entries, posts to create), then **Apply** or **Cancel**. Stores your history, edits the bot's embeds for entries you edited, deletes the bot's messages for entries you deleted, replaces your watchlist (watchlist films only break ties in the votes). The export must be from the account you linked with `/letterboxd link`; anything else is refused. |

## Admin cheat sheet

`/admin` commands are only shown to members with **Manage Server** (Administrators always count). If `server.yaml` → `ops.admin_role` names a role, the bot also accepts it; it is `null` (no extra role). Replies are ephemeral.

| Command | What it does |
|---|---|
| `/admin resync [post]` | Re-renders a movie's info card (no-spoilers reminder with its `#post-watch` link) and re-applies its tags from the database; also refreshes its post-watch post's title and starter. Run it inside the `#pre-watch` or post-watch post, or pick the post. Use it after editing a movie row by hand, or if a card or its tags look wrong. |
| `/admin availability` | Re-checks In Theaters / Streaming for every movie against TMDB now (it also runs daily at 05:00 Chicago) and replies with what changed. Takes a few minutes. |
| `/admin pick group:<main or a group> slot:<This/Next> title:` | Sets that week's (main) or month's (group) movie. Closes an open vote early (its rankings are kept), updates the event and announces it. Main: puts a previously picked film back to its old tag, and pins it right away if the week has started. Groups never change tags. |
| `/admin clear group: slot:<This/Next>` | Undoes that week's or month's pick: no movie then, the event is removed. Main: the film goes back to its old tag and its pins are removed, and the week shows "no pick (cleared by an admin)". A group can nominate a cleared film again. `/admin pick` can still set a film later. |
| `/admin discussion group: month:<This/Next month's movie> date:YYYY-MM-DD [time:HH:MM]` | Moves a group's discussion event (Central time, default 20:00). Editing the event in Discord works too; the bot never resets its time. |
| `/admin letterboxd-unlink member:<member>` | Unlinks someone's Letterboxd account (e.g. a wrong link or they asked). Their stored entries stay. |
| `/admin idea add text: [by:<member>]` · `done idea:` · `drop idea:` | Adds an idea to the pinned `#ideas` list in your own words (credited to `by:`, default you; no message link), or takes one off it. Apps → **Add to ideas** adds a member's message instead. |

**#bot-logs** (admins only) gets:
- 🟢 a startup notice: version, git commit, schema version, last backup.
- 🔴 errors from the bot, with a reference ID for looking up details in journald. The same error is posted at most once an hour (later posts say how many repeats were held back), and at most 5 messages go out per 10 minutes. Full tracebacks are always in `journalctl -u film-buffs-bot`.
- Letterboxd: a single error when a feed fails 4 polls in a row (about an hour) or Letterboxd refuses 4 rounds in a row, and a 🟡 notice when it works again. One-off failures only go to the journal. An entry that fails to post 5 times is given up on and reported.

**Backups:** (paths below are in `/srv/film-buffs-bot`) every night at 04:00 America/Chicago (`server.yaml` → `ops`), the bot snapshots `data/filmbuffs.db` into `backups/filmbuffs-<UTC time>.db` with SQLite's online backup API, checks it, and keeps only the newest 3 (`ops.backup_keep`). If the newest backup is over a day old when the bot starts, it makes one right away. Each backup is a complete, ordinary SQLite file.

```bash
ls -lh backups/                                              # what's there
sqlite3 backups/<file>.db "SELECT COUNT(*) FROM movies"      # peek inside one
```

Restoring (this replaces the live database; the bot must be stopped):

```bash
sudo systemctl stop film-buffs-bot
mv data/filmbuffs.db data/filmbuffs.db.broken; rm -f data/filmbuffs.db-wal data/filmbuffs.db-shm
cp backups/<file>.db data/filmbuffs.db
sudo systemctl start film-buffs-bot
```

Backups live on the same disk as the bot. For off-machine copies, pull `backups/` from another computer now and then (e.g. `scp` or `rsync`).

**Weekly pick:** timings live in `server.yaml` → `weekly` (restart the bot after changing them). Each week's state is in the `weeks` table:

```bash
sqlite3 data/filmbuffs.db "SELECT week_start, state, winner_tmdb_id, skip_reason FROM weeks"
```

If a step fails (e.g. Discord was down), it's retried every 30 seconds and the error goes to `#bot-logs`. Deleting a ballot message in `#watch-planning` makes the bot post a new one.

**Other handy checks:**

```bash
journalctl -u film-buffs-bot --since today        # today's logs
journalctl -u film-buffs-bot -p err               # errors only
uv run setup_server.py                            # should say "No changes"
```
