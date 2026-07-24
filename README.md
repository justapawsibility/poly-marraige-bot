# Family Tree Bot

A Discord bot (Pycord 2.8) that tracks relationships — including **polygamous
clusters** — and draws them as a graph with Graphviz.

## Setup

```bash
# 1. system dependency (the graph engine)
apt install graphviz            # Debian/Ubuntu

# 2. python deps
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. secrets
cp .env.example .env            # then fill in DISCORD_TOKEN and DEV_GUILD

# 4. run
python3 main.py
```

**Privileged intent:** enable **SERVER MEMBERS** in the Discord Developer
Portal (needed to resolve display names). Set `DEV_GUILD` to your server ID so
slash commands sync instantly.

Verify the logic + rendering without a bot token:

```bash
python3 selftest.py             # writes sample_tree.png (+ _dark, _clear)
```

## Commands

| Command | What it does |
|---|---|
| `/tree` | Draw the family tree — **genealogy style**, couples side-by-side with kids below (whole server) |
| `/tree user:@x` | Same, centred on everything within 3 hops of @x |
| `/tree_dark` | Same tree on a **dark background** |
| `/tree_clear` | Same tree with a **transparent background** (best in Discord's dark mode) |

All three `/tree*` commands share two options: `user:@x` (centre on someone,
depth 3) and `style:` (**blocky** 90° angles — default — or **angled** diagonals).
| `/marry @x` | Propose marriage / join a poly cluster (consent) |
| `/parent @x` | Declare @x is **your parent** (consent) |
| `/child @x` | Declare @x is **your child** (consent) |
| `/divorce [@x]` | **No target:** divorce yourself out (no consent). **With @x:** remove them (their consent) |
| `/unparent @x` | Remove a parent/child link (their consent) |
| `/relationships [@x]` | Text summary of someone's links |
| `/color [hex-or-name]` | Set your node's colour on the tree (blank = reset to default) |
| `/leave` | Alias for `/divorce` with no target |
| `/admin marry/divorce/adopt/color/unparent/reset` | Admin overrides (bypass consent) |
| `/admin merge @primary @alias` | Draw two accounts as one node (see below); `/admin unmerge @x` undoes it |
| `/admin background <colour>` | Set the tree background for everyone (blank/`reset` = theme default; `transparent` allowed) |
| `/admin linecolor <marriage\|parent> <colour>` | Recolour the marriage lines or the parent/child arrows for everyone |
| `/admin defaultcolor <colour>` | Set the fallback node colour for everyone (unstyled nodes) |

The three appearance commands set **global** overrides that layer on top of every
theme (`/tree`, `/tree_dark`, `/tree_clear`) until reset, so one admin controls the
server-wide look. Individual `/color` choices still win over the default node
colour. All accept a hex code (`#4dabf7`), a colour name, or blank/`reset` to
revert. (Note: a light custom background can make `/tree_dark`'s light text hard to
read — reset the background, or switch theme, to fix.)

Admin commands are usable by server **Administrators** and by any user ID listed
in `ADMIN_IDS` in `config.py` (the owner ID is baked in; add more via the
`EXTRA_ADMIN_IDS` env var). They're visible to everyone in the command picker,
but anyone not authorised gets a refusal if they try to run one.

### Merging accounts (`/admin merge`)

If one person has two Discord accounts, an admin can merge them so they draw as a
**single node** on the tree. This is **display-only and reversible** — the
underlying relationship data is untouched; the fold happens only at draw time, so
`/admin unmerge` cleanly reverses it. `@primary`'s name is the label shown.

Every relationship on the `@alias` account (its parent/child links, and its
marriage if it has one) is combined onto the primary's node, and the alias itself
is never drawn. To keep clusters valid, **at least one of the two accounts must be
unpartnered** (not in a marriage/polycule) — otherwise the merged node would be
married to two unconnected groups at once. Two accounts married *to each other*
are therefore blocked automatically (both are partnered). `/admin unmerge` accepts
either of the two accounts.

## How poly clusters work

- One **main**, any number of **subs**. You're in **at most one** cluster. (Main
  is a *functional* role — it drives the promotion rules below — not a visual
  label; there's no crown or special colour.)
- A cluster is **fully connected**: every member is married to every other
  member. Adding a 4th person auto-links them to the existing three.
- **Growth consent is unanimous:** everyone already in the cluster, *plus* the
  newcomer, must approve (whoever proposed already consents). Any decline — or
  the 5-minute timeout — cancels the join. Once approved, the newcomer is
  automatically married to every existing member.
- All consent prompts **expire after 5 minutes** and **re-validate on accept**
  (a proposal that became impossible in the meantime fails cleanly).

## Reading the tree

- The tree is drawn **top-down, genealogy style**: married people sit
  side-by-side, joined at a small orange point, and children hang **below** their
  parents. When both of a child's parents are in the same cluster, the child
  descends from the couple's shared point; otherwise straight from each parent.
- **Marriage / polycule** = orange lines joining spouses *through* the central
  point (a couple is one line through the point; a 3+ polycule fans every member
  into it). **Parent → child** = a grey arrow pointing **down** from parent to
  child.
- **Main vs sub is not shown visually** — no crown, no colour difference, no
  thicker line. It's purely functional (promotion + cluster rules).
- **Node colours:** every node uses the same soft **pastel** by default. Anyone
  can override their own box with `/color` — a hex like `#4dabf7`, or a name.
  Names include the vivid set (`red`, `blue`, `teal`, …) and a pastel set
  (`lavender`, `sky`, `mint`, `peach`, `blush`, `lemon`, `aqua`, `rose`). Text
  auto-switches black/white for contrast; `/color` with no value resets to the
  default pastel.
- **Three background themes**, identical layout: `/tree` (light), `/tree_dark`
  (dark), `/tree_clear` (transparent, for dark mode).
- **Arrow style** is a per-command option, `style:` — **Blocky** (default): 90°
  right-angle lines that drop from each couple to a horizontal "bus" at the mid
  level, then straight down to each child; **Angled**: diagonal lines that fan
  out from the couple. (Angled uses the `FAMILY_SPLINES` knob in `render.py`.)

## Design decisions I had to make (not in our spec — tell me to change any)

1. **When the main leaves a cluster** (`/leave` or `/admin divorce`) and 2+ members
   remain: the **earliest-joined remaining member is promoted to main**. The
   group stays married. (Alternative: dissolve the whole cluster. One-line
   change in `db.remove_from_cluster`.)

2. **`/divorce @x` ejects the whole person** from the cluster — it does *not*
   sever just the you↔them link while leaving them married to the others.
   Partial severing would break the "fully connected = a cluster" model. In a
   2-person cluster this is a normal divorce; in a bigger one it removes them
   entirely.

3. **Parent/child loops are blocked** — you can't make A the parent of B if B is
   already an ancestor of A (it would break the tree hierarchy).

## Known limitations (honest)

- **Graphviz is a hard dependency.** If it's not installed, `/tree` returns a
  clear error instead of a graph; everything else still works.
- **Rendering is tuned for ~20 people.** Big poly clusters get busier; the
  couples-together layout keeps it readable but very large graphs will still be
  dense. We can add depth/scope limits if needed.
- **Consent prompts are not persistent across bot restarts** — a restart during
  a live 5-minute prompt kills that prompt (intentional; simpler and matches the
  5-min window). Stored relationships are of course persistent (SQLite).

## Files

```
main.py                 bot setup, DB lifecycle, cog loading, error handler
config.py               env/config
db.py                   schema + all queries + cluster logic (testable)
render.py               Graphviz rendering (pure, no Discord/DB)
consent.py              5-minute consent view + senders
cogs/relationships.py   marry/parent/child/leave/divorce/unparent
cogs/tree.py            /tree, /tree_dark, /tree_clear (genealogy layout, 3 themes)
cogs/admin.py           admin overrides
selftest.py             logic + render check (no token needed)
```
