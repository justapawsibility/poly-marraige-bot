"""
Family-tree drawing commands. All three are the same top-down genealogy layout
(couples side-by-side, children below); they differ only in background theme:

/tree            — light background      (whole server, or user:@x for depth-3)
/tree_dark       — dark background
/tree_clear      — transparent background (looks best in Discord's dark mode)

Each accepts an optional  user:@x  to centre on everyone within 3 hops of @x.
"""

import asyncio
import os
import tempfile

import discord
from discord.ext import commands

import db
import render

DEPTH = 3


def _style_option():
    """Shared slash-command option: parent→child line routing. Fresh instance per
    command (Pycord reads it at decoration time)."""
    return discord.Option(
        str,
        "Arrow style for parent → child lines",
        choices=[
            discord.OptionChoice(name="Blocky — 90° right angles (default)", value="blocky"),
            discord.OptionChoice(name="Angled — diagonal lines", value="angled"),
        ],
        default="blocky",
    )


def _adjacency(spouse, parent):
    """Undirected adjacency over all edge kinds (for the depth BFS). Neighbor
    lists use dict-as-ordered-set (insertion order) rather than a plain set —
    the tree layout treats sibling order as meaningful (it's what decides
    left-to-right position in the rendered bus), so an arbitrary hash-bucket
    order here would make the same family re-render in a different, unstable
    layout on every restart."""
    adj = {}
    for a, b in list(spouse) + list(parent):
        adj.setdefault(a, {})[b] = None
        adj.setdefault(b, {})[a] = None
    return adj


def _bfs(adj, start, depth):
    seen = {start: None}
    frontier = [start]
    for _ in range(depth):
        nxt = {}
        for node in frontier:
            for neighbor in adj.get(node, {}):
                if neighbor not in seen:
                    nxt[neighbor] = None
        seen.update(nxt)
        frontier = list(nxt)
        if not frontier:
            break
    return seen


async def build_spec(database, guild, center=None, depth=DEPTH):
    spouse, parent = await db.all_edges(database)

    # fold each merged (alias) account into its primary before anything else
    aliases = await db.get_aliases(database)          # {alias_id: primary_id}
    primary_aliases = {}
    for a_id, p_id in aliases.items():
        primary_aliases.setdefault(p_id, []).append(a_id)

    def rz(u):
        return aliases.get(u, u)

    def _fold(edges, symmetric):
        # dict-as-ordered-set dedup — a plain set() here would keep the edges
        # unique but reorder them by hash bucket, and that order flows all the
        # way through to sibling left-to-right position in the rendered tree.
        out = {}
        for a, b in edges:
            ra, rb = rz(a), rz(b)
            if ra == rb:
                continue                              # self-loop after merge → drop
            key = (min(ra, rb), max(ra, rb)) if symmetric else (ra, rb)
            out[key] = None
        return list(out)

    spouse = _fold(spouse, True)
    parent = _fold(parent, False)
    adj = _adjacency(spouse, parent)

    if center is not None:
        nodes = _bfs(adj, rz(center), depth)
    else:
        nodes = dict.fromkeys(adj.keys())
        # include anyone with a cluster even if (somehow) edgeless
        for person in await db.everyone(database):
            if person["cluster_id"] is not None:
                nodes.setdefault(rz(person["id"]))
    for alias_id in aliases:                          # alias accounts are never drawn
        nodes.pop(alias_id, None)
    if not nodes:
        return None

    # filter edges to the visible node set
    spouse = [(a, b) for a, b in spouse if a in nodes and b in nodes]
    parent = [(a, b) for a, b in parent if a in nodes and b in nodes]

    # per-node role + cluster grouping
    people = {}
    cluster_groups = {}
    for uid in nodes:
        # a merged node's cluster comes from whichever of {itself, its aliases}
        # is partnered (the merge rule guarantees at most one can be)
        eff = None
        for cand in (uid, *primary_aliases.get(uid, [])):
            cp = await db.get_person(database, cand)
            if cp and cp["cluster_id"] is not None:
                eff = cp
                break
        if eff is not None:
            role = "main" if eff["is_main"] else "sub"
            cluster_groups.setdefault(eff["cluster_id"], []).append(uid)
        else:
            role = "single"
        p = await db.get_person(database, uid)        # colour/label from the primary
        people[uid] = {"role": role, "color": p["color"] if p else None}

    # only draw a union node when 2+ of a cluster's members are visible
    clusters = {}
    for cid, members in cluster_groups.items():
        if len(members) >= 2:
            main = rz(await db.cluster_main(database, cid))
            clusters[cid] = {
                "main": main if main in members else members[0],
                "members": members,
            }

    names = {}
    for uid in nodes:
        member = guild.get_member(uid) if guild else None
        names[uid] = member.display_name if member else f"User {uid}"

    title = None
    if center is not None:
        cc = rz(center)
        c = guild.get_member(cc) if guild else None
        title = f"{c.display_name if c else cc} — family tree (depth {depth})"

    # global appearance overrides (set via /admin background/linecolor/defaultcolor)
    settings = await db.get_settings(database)
    overrides = {
        "bg": settings.get("bg"),
        "marriage": settings.get("marriage"),
        "parent": settings.get("parent"),
        "default_fill": settings.get("default_fill"),
    }

    return {
        "people": people,
        "clusters": clusters,
        "parent_edges": parent,
        "names": names,
        "title": title,
        "overrides": overrides,
    }


class Tree(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _render_and_send(self, ctx, user, theme="light", arrows="blocky"):
        await ctx.defer()  # rendering shells out to Graphviz — don't blow the 3s window

        center = user.id if user else None
        spec = await build_spec(self.bot.db, ctx.guild, center=center)
        if spec is None:
            msg = (
                f"{user.display_name} has no relationships yet."
                if user
                else "Nobody has any relationships yet — go `/marry` someone."
            )
            return await ctx.followup.send(msg)

        path = os.path.join(tempfile.gettempdir(), f"tree_{ctx.interaction.id}.png")
        try:
            # render is blocking (subprocess) → run it off the event loop
            await asyncio.to_thread(render.render_family_png, spec, path, theme, arrows)
        except render.graphviz.backend.ExecutableNotFound:
            return await ctx.followup.send(
                "⚠️ Graphviz isn't installed on the host, so I can't draw the tree. "
                "Install the system package (`apt install graphviz`) and try again."
            )
        except Exception as e:  # noqa: BLE001 — surface render failures instead of hanging
            return await ctx.followup.send(f"⚠️ Couldn't render the tree: `{e}`")

        await ctx.followup.send(file=discord.File(path))
        try:
            os.remove(path)
        except OSError:
            pass

    @discord.slash_command(
        description="Draw the family tree (couples together, kids below)"
    )
    async def tree(self, ctx, user: discord.Member = None, style: _style_option() = "blocky"):
        await self._render_and_send(ctx, user, theme="light", arrows=style)

    @discord.slash_command(
        description="Family tree on a dark background"
    )
    async def tree_dark(self, ctx, user: discord.Member = None, style: _style_option() = "blocky"):
        await self._render_and_send(ctx, user, theme="dark", arrows=style)

    @discord.slash_command(
        description="Family tree with a transparent background (best in dark mode)"
    )
    async def tree_clear(self, ctx, user: discord.Member = None, style: _style_option() = "blocky"):
        await self._render_and_send(ctx, user, theme="clear", arrows=style)


def setup(bot):
    bot.add_cog(Tree(bot))
