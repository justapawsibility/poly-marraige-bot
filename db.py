"""
Data layer + cluster logic.

Everything here takes an aiosqlite connection as its first argument so the
logic can be driven directly in tests without Discord.

TABLES
------
people        : discord_id (PK), cluster_id (NULL = single), is_main (0/1), joined_at (ISO str)
relationships : a, b, kind  where kind in ('spouse','parent')
                - spouse is symmetric and stored canonically (a < b)
                - parent is directional: a is the PARENT of b

CLUSTER MODEL (a "poly cluster")
--------------------------------
- Exactly one main, N subs. A person is in at most one cluster (exclusive).
- Fully connected: every member has a 'spouse' edge to every other member.
  These edges are maintained explicitly so the relationships table is the
  single source of truth for what gets drawn; cluster_id / is_main are just
  the metadata used to enforce the rules.
- cluster_id is an opaque integer counter (NOT a person id), so promoting a
  new main never invalidates it.
"""

from datetime import datetime, timezone


SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    discord_id INTEGER PRIMARY KEY,
    cluster_id INTEGER,
    is_main    INTEGER NOT NULL DEFAULT 0,
    joined_at  TEXT,
    color      TEXT
);
CREATE TABLE IF NOT EXISTS relationships (
    a    INTEGER NOT NULL,
    b    INTEGER NOT NULL,
    kind TEXT    NOT NULL,
    PRIMARY KEY (a, b, kind)
);
CREATE TABLE IF NOT EXISTS aliases (
    alias_id   INTEGER PRIMARY KEY,   -- this account is folded into...
    primary_id INTEGER NOT NULL       -- ...this one, on the tree only
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,           -- global tree-appearance overrides
    value TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _pair(a: int, b: int):
    """Canonical ordering for symmetric edges."""
    return (a, b) if a < b else (b, a)


async def init_db(db):
    await db.executescript(SCHEMA)
    # migrate older databases that predate the color column
    async with db.execute("PRAGMA table_info(people)") as cur:
        cols = [r[1] for r in await cur.fetchall()]
    if "color" not in cols:
        await db.execute("ALTER TABLE people ADD COLUMN color TEXT")
    await db.commit()


# --------------------------------------------------------------------------- #
# person helpers
# --------------------------------------------------------------------------- #

async def ensure_person(db, uid: int):
    """Make sure a row exists for this user (single by default)."""
    await db.execute("INSERT OR IGNORE INTO people (discord_id) VALUES (?)", (uid,))
    await db.commit()


async def get_person(db, uid: int):
    async with db.execute(
        "SELECT discord_id, cluster_id, is_main, joined_at, color FROM people WHERE discord_id = ?",
        (uid,),
    ) as cur:
        row = await cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "cluster_id": row[1],
        "is_main": bool(row[2]),
        "joined_at": row[3],
        "color": row[4],
    }


async def set_color(db, uid: int, color):
    """Set (or clear, with color=None) a person's custom node colour."""
    await ensure_person(db, uid)
    await db.execute("UPDATE people SET color = ? WHERE discord_id = ?", (color, uid))
    await db.commit()


async def cluster_members(db, cluster_id: int):
    async with db.execute(
        "SELECT discord_id FROM people WHERE cluster_id = ? ORDER BY joined_at",
        (cluster_id,),
    ) as cur:
        return [r[0] for r in await cur.fetchall()]


async def cluster_main(db, cluster_id: int):
    async with db.execute(
        "SELECT discord_id FROM people WHERE cluster_id = ? AND is_main = 1",
        (cluster_id,),
    ) as cur:
        row = await cur.fetchone()
    return row[0] if row else None


async def _next_cluster_id(db) -> int:
    async with db.execute("SELECT COALESCE(MAX(cluster_id), 0) + 1 FROM people") as cur:
        return (await cur.fetchone())[0]


# --------------------------------------------------------------------------- #
# edge helpers
# --------------------------------------------------------------------------- #

async def _add_edge(db, a: int, b: int, kind: str):
    if kind == "spouse":
        a, b = _pair(a, b)
    await db.execute(
        "INSERT OR IGNORE INTO relationships (a, b, kind) VALUES (?, ?, ?)", (a, b, kind)
    )


async def _remove_edge(db, a: int, b: int, kind: str):
    if kind == "spouse":
        a, b = _pair(a, b)
    await db.execute(
        "DELETE FROM relationships WHERE a = ? AND b = ? AND kind = ?", (a, b, kind)
    )


async def has_edge(db, a: int, b: int, kind: str) -> bool:
    if kind == "spouse":
        a, b = _pair(a, b)
    async with db.execute(
        "SELECT 1 FROM relationships WHERE a = ? AND b = ? AND kind = ?", (a, b, kind)
    ) as cur:
        return await cur.fetchone() is not None


async def parents_of(db, uid: int):
    async with db.execute(
        "SELECT a FROM relationships WHERE kind = 'parent' AND b = ?", (uid,)
    ) as cur:
        return [r[0] for r in await cur.fetchall()]


async def children_of(db, uid: int):
    async with db.execute(
        "SELECT b FROM relationships WHERE kind = 'parent' AND a = ?", (uid,)
    ) as cur:
        return [r[0] for r in await cur.fetchall()]


async def all_edges(db):
    """Return (spouse_pairs, parent_pairs) across everyone."""
    spouse, parent = [], []
    async with db.execute("SELECT a, b, kind FROM relationships") as cur:
        for a, b, kind in await cur.fetchall():
            if kind == "spouse":
                spouse.append((a, b))
            elif kind == "parent":
                parent.append((a, b))
    return spouse, parent


# --------------------------------------------------------------------------- #
# cluster operations
# --------------------------------------------------------------------------- #

async def form_cluster(db, main_uid: int, sub_uid: int):
    """Create a brand-new 2-person cluster. Both must currently be single."""
    cid = await _next_cluster_id(db)
    now = _now()
    await ensure_person(db, main_uid)
    await ensure_person(db, sub_uid)
    await db.execute(
        "UPDATE people SET cluster_id = ?, is_main = 1, joined_at = ? WHERE discord_id = ?",
        (cid, now, main_uid),
    )
    await db.execute(
        "UPDATE people SET cluster_id = ?, is_main = 0, joined_at = ? WHERE discord_id = ?",
        (cid, now, sub_uid),
    )
    await _add_edge(db, main_uid, sub_uid, "spouse")
    await db.commit()
    return cid


async def join_cluster(db, cluster_id: int, newcomer_uid: int):
    """Add a newcomer as a sub; spouse-link them to every existing member."""
    members = await cluster_members(db, cluster_id)
    await ensure_person(db, newcomer_uid)
    for m in members:
        await _add_edge(db, newcomer_uid, m, "spouse")
    await db.execute(
        "UPDATE people SET cluster_id = ?, is_main = 0, joined_at = ? WHERE discord_id = ?",
        (cluster_id, _now(), newcomer_uid),
    )
    await db.commit()


async def remove_from_cluster(db, uid: int):
    """
    Remove `uid` from their cluster (used by both /leave and /divorce).

    Handles two design-decision cases (see README):
      * If the departing member was the MAIN and 2+ remain → promote the
        earliest-joined remaining member to main.
      * If only one member would remain → that person becomes single too
        (a cluster of one isn't a cluster).
    """
    person = await get_person(db, uid)
    if not person or person["cluster_id"] is None:
        return
    cid = person["cluster_id"]
    was_main = person["is_main"]

    members = await cluster_members(db, cid)          # includes uid, ordered by joined_at
    remaining = [m for m in members if m != uid]

    # drop every spouse edge touching the departing member
    for m in members:
        if m != uid:
            await _remove_edge(db, uid, m, "spouse")

    # departing member becomes single
    await db.execute(
        "UPDATE people SET cluster_id = NULL, is_main = 0, joined_at = NULL WHERE discord_id = ?",
        (uid,),
    )

    if len(remaining) <= 1:
        # dissolve: the lone survivor (if any) becomes single
        for m in remaining:
            await db.execute(
                "UPDATE people SET cluster_id = NULL, is_main = 0, joined_at = NULL WHERE discord_id = ?",
                (m,),
            )
    elif was_main:
        # promote the earliest-joined remaining member (deterministic)
        new_main = remaining[0]  # cluster_members() is ordered by joined_at
        await db.execute(
            "UPDATE people SET is_main = 1 WHERE discord_id = ?", (new_main,)
        )

    await db.commit()


# --------------------------------------------------------------------------- #
# parent add + remove
# --------------------------------------------------------------------------- #

async def add_parent(db, parent_uid: int, child_uid: int):
    await ensure_person(db, parent_uid)
    await ensure_person(db, child_uid)
    await _add_edge(db, parent_uid, child_uid, "parent")
    await db.commit()


async def remove_parent(db, parent_uid: int, child_uid: int):
    await _remove_edge(db, parent_uid, child_uid, "parent")
    await db.commit()


async def creates_parent_cycle(db, parent_uid: int, child_uid: int) -> bool:
    """
    True if making parent_uid the parent of child_uid would create a cycle
    (i.e. child_uid is already an ancestor of parent_uid). Cheap DFS; fine at
    this scale and keeps the /tree hierarchy sane.
    """
    if parent_uid == child_uid:
        return True
    stack = [parent_uid]
    seen = set()
    while stack:
        node = stack.pop()
        if node == child_uid:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(await parents_of(db, node))
    return False


# --------------------------------------------------------------------------- #
# admin / misc
# --------------------------------------------------------------------------- #

async def wipe_all(db):
    await db.execute("DELETE FROM people")
    await db.execute("DELETE FROM relationships")
    await db.execute("DELETE FROM aliases")
    await db.commit()


# --------------------------------------------------------------------------- #
# aliases (display-only account merges)
# --------------------------------------------------------------------------- #

async def add_alias(db, alias_id: int, primary_id: int):
    """Fold `alias_id` into `primary_id` (tree display only)."""
    await db.execute(
        "INSERT OR REPLACE INTO aliases (alias_id, primary_id) VALUES (?, ?)",
        (alias_id, primary_id),
    )
    await db.commit()


async def remove_alias(db, alias_id: int):
    await db.execute("DELETE FROM aliases WHERE alias_id = ?", (alias_id,))
    await db.commit()


async def get_aliases(db):
    """Whole {alias_id: primary_id} map."""
    async with db.execute("SELECT alias_id, primary_id FROM aliases") as cur:
        return {r[0]: r[1] for r in await cur.fetchall()}


async def alias_primary(db, uid: int):
    """If `uid` is an alias, the primary it folds into; else None."""
    async with db.execute(
        "SELECT primary_id FROM aliases WHERE alias_id = ?", (uid,)
    ) as cur:
        row = await cur.fetchone()
    return row[0] if row else None


async def aliases_of(db, primary_id: int):
    """Alias accounts currently folded into `primary_id`."""
    async with db.execute(
        "SELECT alias_id FROM aliases WHERE primary_id = ?", (primary_id,)
    ) as cur:
        return [r[0] for r in await cur.fetchall()]


# --------------------------------------------------------------------------- #
# settings (global tree-appearance overrides)
# --------------------------------------------------------------------------- #

async def set_setting(db, key: str, value):
    """Store a global setting; value=None clears it (revert to theme default)."""
    if value is None:
        await db.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        await db.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value)
        )
    await db.commit()


async def get_settings(db):
    """All global settings as a {key: value} dict."""
    async with db.execute("SELECT key, value FROM settings") as cur:
        return {r[0]: r[1] for r in await cur.fetchall()}


async def everyone(db):
    async with db.execute("SELECT discord_id, cluster_id, is_main FROM people") as cur:
        return [
            {"id": r[0], "cluster_id": r[1], "is_main": bool(r[2])}
            for r in await cur.fetchall()
        ]
