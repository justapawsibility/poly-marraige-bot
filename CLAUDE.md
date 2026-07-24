# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

A Discord bot ("Family Tree Bot") built on **Pycord 2.8.0** that tracks
relationships between server members — marriages, poly clusters, and
parent/child links — and renders them as a Graphviz family-tree image.
SQLite (via `aiosqlite`) is the persistence layer.

## Runtime & environment

- Python 3.13 (a venv is checked in **at the project root**: `bin/`, `lib/`,
  `lib64/`, `include/`, `pyvenv.cfg` — NOT `.venv/` as the README's setup
  instructions describe). Activate with `source bin/activate` or invoke
  `bin/python` directly (this is also what `poly-marriage.service` does).
- System dependency: **Graphviz** must be installed (`apt install graphviz`)
  for `/tree*` commands to render.
- Secrets live in `.env` (gitignored): `DISCORD_TOKEN`, `DEV_GUILD`,
  `DATABASE_PATH`, `LOG_LEVEL`, `EXTRA_ADMIN_IDS`. See `.env.example` for the
  template and `config.py` for how they're loaded/defaulted.
- Run locally: `python3 main.py` (or via the systemd unit
  `poly-marriage.service`, which runs as a background service pointing at the
  in-repo venv).
- Never read, print, or otherwise expose the contents of `.env` — it holds
  the live bot token.

## Architecture

```
main.py                 bot setup, DB lifecycle, cog loading, error handler
config.py               env/config (TOKEN, DEV_GUILD, ADMIN_IDS, ...)
db.py                   schema + all queries + cluster/parent logic (pure, testable)
render.py               Graphviz rendering (pure — no Discord/DB imports)
consent.py              5-minute consent View + request/followup senders
cogs/relationships.py   /marry /parent /child /divorce /unparent /relationships /color /leave
cogs/tree.py            /tree /tree_dark /tree_clear (genealogy layout, BFS scoping, 3 themes)
cogs/admin.py           /admin subcommands (bypass consent; merge/unmerge, background/linecolor/defaultcolor)
```

`main.py` loads cogs explicitly by name (`COG_NAMES = ("relationships", "tree",
"admin")`) rather than via folder auto-discovery, and accepts either a
`cogs/` subfolder or flat layout — deliberate, since auto-discovery was found
to be brittle on newer Python. Keep new cogs registered there if added.

`db.py` and `render.py` are intentionally decoupled from Discord/aiosqlite
call sites where possible so their logic can be exercised without a live bot
token — the README references a `python3 selftest.py` script for this, but
that file is not currently present in the repo; verify before relying on it.

### Domain model (the part worth understanding before touching logic)

- A person is in **at most one** poly cluster; a cluster is **fully
  connected** (every member married to every other). One member is
  functionally "main" (drives promotion on exit) but this is not shown
  visually.
- Growth into a cluster requires **unanimous consent** (existing members +
  newcomer); consent prompts expire after 5 minutes and re-validate on
  accept (`consent.py`, `ConsentView`).
- `/divorce @x` ejects the whole person from the cluster, it does not sever
  a single edge — partial severing would break the "fully connected =
  cluster" invariant.
- Parent/child links are blocked from forming cycles
  (`db.creates_parent_cycle`).
- `/admin merge` folds two accounts into one visual node at **render time
  only** (`render.py` + the alias tables in `db.py`); the underlying edges
  are untouched and `/admin unmerge` reverses it cleanly. At least one of
  the two accounts must be unpartnered for a merge to be valid.
- Full command reference and the "reading the tree" visual legend are in
  `README.md` — treat it as up to date for user-facing behavior, but verify
  file existence claims (see `selftest.py` note above) rather than trusting
  it blindly.

### Documented design decisions (see README "Design decisions I had to make")

These were explicit judgment calls, not spec requirements — flag it to the
user if a change would touch one of these rather than silently altering the
behavior:
1. Main leaving a 2+-member cluster promotes the earliest-joined remaining
   member; the cluster does not dissolve.
2. `/divorce @x` ejects the whole person (see above).
3. Parent/child cycles are blocked outright.

## Pycord framework reference

Detailed Pycord 2.8 reference docs live outside this repo at
`/media/RAID1/ai-framework/pycord/pycord_framework/` — consult them for
anything beyond what's already implemented here (new command types, UI
components, voice, permissions/error patterns, deployment patterns):

| File | Covers |
|---|---|
| `README.md` | Index, quickstart, client-class decision tree, v2.7→v2.8 changelog highlights |
| `01-setup.md` | Install, bot creation, gateway intents, `.env` token handling, project layout |
| `02-application-commands.md` | Slash/user/message commands, `ApplicationContext`, groups, options, autocomplete, syncing, permissions |
| `03-events.md` | Event reference, `@event` vs `@listen`, `wait_for`, raw vs cached events |
| `04-ui-components.md` | Views, buttons, selects, modals, persistent views, `interaction_check` |
| `05-components-v2.md` | `DesignerView`/`DesignerModal`, `Container`, `Section`, `TextDisplay`, `Label`, `Checkbox`/`RadioGroup` |
| `06-cogs-and-tasks.md` | Cogs, extension loading/reloading, `discord.ext.tasks` loops |
| `07-embeds-messages-webhooks.md` | Embeds, files, message editing/history, DMs, webhooks, `ext.pages` paginator |
| `08-permissions-and-errors.md` | Checks, `default_member_permissions`, cooldowns, error handling |
| `09-voice.md` | Voice connect/playback (FFmpeg), voice events, receiving audio |
| `10-production-patterns.md` | ⚠️ Community/ecosystem practice, not official docs — sharding, deployment, DB integration, secrets |
| `cheat-sheet.md` | Fast lookup: response methods, `discord.utils`, timestamps, mentions, limits |
| `12-tobi-notes.md` | Personal conventions: `integration_types` (install target) vs `contexts` (invocation location) for slash commands — set both deliberately when adding user-installable commands |

Key version facts baked into that reference set (v2.8.0, May 2026): Python
**3.10+** required; `Label` now holds `Select`/`InputText` label/description
(those params were removed from the components themselves); `Emoji` renamed
to `GuildEmoji`; new modal components `Checkbox`/`CheckboxGroup`,
`RadioGroup`, `FileUpload`. This project pins `py-cord==2.8.0` in
`requirements.txt`, so these apply directly.

## AI behavior guardrails

`/media/RAID1/ai-framework/pycord/ai-guardrails.md` defines house rules for
AI assistance on this and related personal projects. Follow them here:

1. **Stay on task** — do only what was explicitly asked; don't expand scope
   or bolt on unrequested suggestions/refactors.
2. **No assumptions** — don't fill gaps or infer intent silently; ask when
   something is ambiguous, unless the user has said to make reasonable
   assumptions and proceed.
3. **No data leakage** — don't repeat or reference secrets, tokens, or
   project-specific details (e.g. `.env` contents, admin Discord IDs) outside
   the immediate task.
4. **Enforce tone and format** — match whatever tone/format the user
   specifies; default to concise and professional plain prose otherwise.
