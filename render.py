"""
Graphviz rendering. Pure: takes a plain spec dict, writes a PNG, returns path.
No Discord, no DB — so it can be exercised directly in tests.

REQUIRES the Graphviz *system* binary (`apt install graphviz`). The `graphviz`
pip package is only a wrapper that shells out to `dot`; without the binary,
render_family_png() raises graphviz.backend.ExecutableNotFound at call time.

spec = {
    "people":   {uid: {"role": "main"|"sub"|"single", "color": "#hex" | None}},
    "clusters": {cluster_id: {"main": uid, "members": [uid, ...]}},
    "parent_edges": [(parent_uid, child_uid), ...],
    "names":    {uid: "Display Name"},
    "title":    "optional string",
}

NOTE on colour: everyone shares one pastel fill (DEFAULT_FILL) unless they've set
a custom colour via /color. `role` no longer affects appearance — main vs sub is
a functional distinction (cluster rules), not a visual one, and there's no crown.
"""

import re

import graphviz

_HEX = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")


def _readable_text(hex_color: str) -> str:
    """Pick black or white text for legibility on the given fill colour."""
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return "#212529"
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
    return "#212529" if luminance > 0.6 else "#ffffff"


# Pastel palette. DEFAULT_FILL is what every unstyled node uses (no main/sub
# distinction any more); these names are also selectable via /color.
PASTELS = {
    "lavender": "#d0bfff", "sky": "#a5d8ff", "mint": "#b2f2bb", "peach": "#ffd8a8",
    "blush": "#fcc2d7", "lemon": "#ffec99", "aqua": "#c3fae8", "rose": "#ffc9c9",
}
DEFAULT_FILL = PASTELS["lavender"]   # soft lavender for everyone by default
BORDER = "#868e96"
MARRIAGE_WIDTH = "1.8"               # uniform — mains and subs look identical

# Curated palette for /color and /admin color (name → hex). Raw hex also works.
# Vivid names first, then the pastels layered on top for softer options.
COLOR_NAMES = {
    "red": "#e03131", "pink": "#e64980", "grape": "#be4bdb", "violet": "#7048e8",
    "indigo": "#3b5bdb", "blue": "#1971c2", "cyan": "#0c8599", "teal": "#099268",
    "green": "#2f9e44", "lime": "#66a80f", "yellow": "#f08c00", "orange": "#e8590c",
    "brown": "#846358", "gray": "#868e96", "grey": "#868e96", "black": "#212529",
    "white": "#f8f9fa",
    **PASTELS,
}
_INPUT_HEX = re.compile(r"^#?[0-9a-fA-F]{6}$|^#?[0-9a-fA-F]{3}$")


def normalize_color(value: str):
    """Return a clean '#hex' string, the sentinel 'RESET', or None if invalid."""
    v = value.strip().lower()
    if v in ("reset", "default", "none", "clear"):
        return "RESET"
    if v in COLOR_NAMES:
        return COLOR_NAMES[v]
    if _INPUT_HEX.match(v):
        return "#" + v.lstrip("#")
    return None


def _add_person_node(g, uid, info, names, default_fill=DEFAULT_FILL):
    """Add a person's box. One shared fill unless a custom colour is set; text
    auto-contrasts against the fill. `default_fill` is the server-wide fallback
    (overridable via /admin defaultcolor). No role-based colour, no crown."""
    custom = info.get("color")
    fill = custom if (custom and _HEX.match(custom)) else default_fill
    g.node(
        str(uid),
        label=names.get(uid, str(uid)),
        shape="box",
        style="rounded,filled",
        fillcolor=fill,
        fontcolor=_readable_text(fill),
        color=BORDER,
    )


# Style knob for the hierarchical view: "polyline" = straight lines that fan
# down from each couple (clean, no up-and-over); "ortho" = squared connectors
# (but routes child lines up-and-over when a child sits off to the side);
# "spline" = gently curved.
FAMILY_SPLINES = "polyline"

# Background/foreground per /tree variant.
#   light  → /tree        (white background, dark text/edges)
#   dark   → /tree_dark   (dark background, light text/edges)
#   clear  → /tree_clear  (transparent background; light text/edges, tuned for
#                          Discord's dark theme where it's usually viewed)
THEMES = {
    "light": {"bg": "white",       "title": "#212529", "parent": "#495057", "marriage": "#e8590c"},
    "dark":  {"bg": "#1e1e2e",      "title": "#f1f3f5", "parent": "#ced4da", "marriage": "#ff922b"},
    "clear": {"bg": "transparent",  "title": "#f1f3f5", "parent": "#ced4da", "marriage": "#ff922b"},
}


def build_family_tree(people, clusters, parent_edges, names, title=None, theme="light", arrows="blocky", overrides=None):
    """
    Top-down GENEALOGY layout (Graphviz `dot`):
      * couples/polycules sit side-by-side, joined at a small marriage point;
      * children descend FROM the couple's marriage point when both parents share
        a cluster, otherwise straight from each individual parent.
    `theme` selects background + text/edge colours (see THEMES).
    `overrides` is an optional dict of server-wide colour overrides that layer on
    top of the theme: keys "bg", "marriage", "parent" replace those theme colours,
    and "default_fill" replaces the fallback node colour. Falsy values are ignored.
    `arrows` selects parent→child routing:
      * "blocky" (default) — right-angle lines: a straight drop from the couple to
        a horizontal "bus" at the mid-rank, then 90° drops to each child.
      * "angled" — diagonal lines that fan straight out from the couple.
    Best on clean generational data; messy graphs still render, just busier.
    """
    base = THEMES.get(theme, THEMES["light"])
    ov = overrides or {}
    # layer global colour overrides on top of the theme (never mutate THEMES)
    t = {**base, **{k: ov[k] for k in ("bg", "marriage", "parent") if ov.get(k)}}
    default_fill = ov.get("default_fill") or DEFAULT_FILL
    blocky = arrows == "blocky"
    g = graphviz.Digraph("family_tree", engine="dot", format="png")
    g.attr(
        rankdir="TB",
        bgcolor=t["bg"],
        # ortho gives the right-angle "bus" look; the junction nodes below force
        # it downward (plain ortho would otherwise route up and over the couple).
        splines="ortho" if blocky else FAMILY_SPLINES,
        nodesep="0.35",
        # blocky adds an intermediate rank for the bus, so tighten the gap; equal
        # gaps put the bus exactly midway between the two layers.
        ranksep="0.5" if blocky else "0.7",
        pad="0.3",
    )
    g.attr("node", fontname="Helvetica", fontsize="11")
    g.attr("edge", fontname="Helvetica", fontsize="9")
    if title:
        g.attr(label=title, labelloc="t", fontsize="16",
               fontname="Helvetica-Bold", fontcolor=t["title"])

    for uid, info in people.items():
        _add_person_node(g, uid, info, names, default_fill)

    # marriage point per cluster, placed BETWEEN the spouses so children can
    # descend straight down from the middle. The canonical dot idiom is a chain
    # `spouseA -> point -> spouseB` inside a same-rank subgraph: it draws the
    # marriage line AND forces the point to sit between them. Uniform line width
    # for every member — no main/sub highlighting.
    #
    # marriage_node/person_cluster only need cluster membership, so fill those in
    # first (no drawing yet) — the parent/child "sources" pass below needs them to
    # figure out where each cluster's members sit in their sibling bus, BEFORE we
    # commit to a left/right order for the marriage line.
    marriage_node = {}
    person_cluster = {}
    for cid, c in clusters.items():
        m = f"m_{cid}"
        marriage_node[cid] = m
        for uid in c["members"]:
            person_cluster[uid] = cid

    # group parents by child, then map each "source" (a couple's marriage point,
    # or an individual parent) to the children hanging off it.
    parents_by_child = {}
    for parent, child in parent_edges:
        parents_by_child.setdefault(child, []).append(parent)

    sources = {}
    # uid (str) -> set of uid (str): siblings who aren't a couple but jointly
    # parent the same child individually (e.g. two exes, or friends coparenting)
    # — nudged to sit next to each other below, so the drop to their shared kid
    # doesn't have to zigzag across everyone in between.
    coparent_links = {}
    for child, parents in parents_by_child.items():
        parent_clusters = {person_cluster.get(p) for p in parents}
        shared = next(iter(parent_clusters)) if len(parent_clusters) == 1 else None
        if len(parents) >= 2 and shared is not None:
            # both parents in one cluster → descend from the marriage point
            sources.setdefault(marriage_node[shared], []).append(str(child))
        else:
            for p in parents:
                sources.setdefault(str(p), []).append(str(child))
            if len(parents) >= 2:
                for p in parents:
                    coparent_links.setdefault(str(p), set()).update(
                        str(q) for q in parents if q != p
                    )

    def _group_coparents(children):
        """Stable reorder pulling linked co-parents to sit right after each
        other, without disturbing anyone else's relative order."""
        in_bus = set(children)
        placed = set()
        result = []
        for c in children:
            if c in placed:
                continue
            result.append(c)
            placed.add(c)
            for partner in coparent_links.get(c, ()):
                if partner in in_bus and partner not in placed:
                    result.append(partner)
                    placed.add(partner)
        return result

    sources = {src: _group_coparents(children) for src, children in sources.items()}

    # uid (as str) -> (index in its sibling bus, size of that bus) — used below to
    # find spouses who "married in" to a bus (i.e. aren't a sibling there
    # themselves) so we can anchor them next to their partner's hook.
    child_position = {
        c: (i, len(children)) for children in sources.values() for i, c in enumerate(children)
    }

    # For a 2-member couple where exactly one spouse is a sibling in some bus and
    # the other isn't (a "married-in" spouse with no hook of their own), map the
    # sibling -> spouse so the hook-building pass below can anchor the spouse
    # right next to their partner. A plain same-rank marriage edge ISN'T enough
    # here: dot's crossing-minimizer treats same-rank edge direction as a soft
    # hint, not a hard adjacency constraint, so it's free to shove the unanchored
    # spouse wherever is cheapest on the rank — including clear across the
    # diagram, stretching the marriage line across every sibling in between.
    # Sibling (str) -> that couple's marriage-point node name, for the same
    # entries as attach_spouse. The marriage point also needs its own rail
    # anchor below — otherwise it stays wherever dot's crossing-minimizer first
    # put it (often dragged toward the couple's OWN single unanchored child, if
    # they have one), even though the spouse next to it is now correctly pinned.
    # Applies at any position, not just the edges of the bus — a married-in
    # spouse left to a plain (even heavily-weighted) same-rank edge can drag
    # its rail-anchored partner clean out of the partner's own hook-order slot,
    # since dot's crossing-minimizer decides ORDER independently of edge
    # weight; weight only fine-tunes coordinates within whatever order it
    # already picked. Only an only-child's trivial "bus of one" is skipped —
    # there's no adjacency conflict there for dot to mis-resolve.
    attach_spouse = {}
    attach_marriage = {}
    for cid, c in clusters.items():
        members = c["members"]
        if len(members) != 2:
            continue
        a, b = members
        a_pos, b_pos = child_position.get(str(a)), child_position.get(str(b))
        anchor, spouse, pos = (str(a), b, a_pos) if a_pos and not b_pos else \
                              (str(b), a, b_pos) if b_pos and not a_pos else (None, None, None)
        if anchor is None:
            continue
        _, length = pos
        if length > 1:
            attach_spouse[anchor] = spouse
            attach_marriage[anchor] = marriage_node[cid]

    # Same idea, for a linked co-parent (see coparent_links) who ISN'T a rail
    # child anywhere — e.g. two people who aren't a couple, jointly parenting
    # a kid, where only one of them is actually one of this couple's children.
    # Anchored next to their partner's hook exactly like a married-in spouse,
    # minus the marriage point (there isn't one). If both co-parents are
    # already siblings in the same bus, _group_coparents above already
    # handles it and this is skipped.
    attach_coparent = {}
    for anchor, partners in coparent_links.items():
        if child_position.get(anchor) is None:
            continue
        for partner in partners:
            if child_position.get(partner) is None and partner not in attach_coparent.values():
                attach_coparent.setdefault(anchor, partner)

    for cid, c in clusters.items():
        members = c["members"]
        m = marriage_node[cid]
        g.node(m, shape="point", width="0.07", color=t["marriage"])

        with g.subgraph() as s:
            s.attr(rank="same")
            for uid in members:
                s.node(str(uid))
            s.node(m)
            # chain the first two spouses THROUGH the point (order + visible line).
            # Positioning for the married-in side of a couple is handled by the
            # spouse/marriage rail-hooks above when one member is a rail child;
            # this plain edge is what's left for couples with no rail child at
            # all (e.g. two unconnected singles), where dot's default same-rank
            # placement already keeps them adjacent fine.
            s.edge(str(members[0]), m, dir="none", color=t["marriage"], penwidth=MARRIAGE_WIDTH)
            s.edge(m, str(members[1]), dir="none", color=t["marriage"], penwidth=MARRIAGE_WIDTH)
            # extra members of a 3+ polycule also connect to the point
            for uid in members[2:]:
                s.edge(str(uid), m, dir="none", color=t["marriage"], penwidth=MARRIAGE_WIDTH)

    # A couple's marriage point needs a heavy drop weight so the shared rail's
    # anchors stay aligned; an individual parent (a single-parent child) needs a
    # GENTLE weight — otherwise dot drags that parent out over the child and
    # stretches the couple's marriage line.
    couple_srcs = set(marriage_node.values())
    for src, children in sources.items():
        w = "10" if src in couple_srcs else "1"
        if blocky:
            # Build a real horizontal "rail": one hook directly above each child,
            # chained left-to-right at a shared mid-rank. Each child drops straight
            # down off its hook, so every drop lines up on ONE line. The couple's
            # drop lands on a dedicated point in the middle of the rail.
            # (A single ortho junction fanning to all kids instead gets split by
            # the router into offset parallel lines — the drops then don't align.)
            hooks = []
            # spouse_hook/marriage_hook nodes (added below) are positional aids
            # only — chaining them into the rail keeps their rank order correct,
            # but the segments touching them shouldn't be drawn as part of the
            # visible bus line, or the bus appears to dangle past the actual
            # child it's anchored to.
            anchor_hooks = set()
            # the couple's drop point lands directly on the middle child's own
            # hook (see below) rather than a separate dedicated point — this
            # index is which child that is.
            mid_child = len(children) // 2
            mid_hook = None
            for idx, c in enumerate(children):
                h = f"h_{src}_{c}"
                if idx == mid_child:
                    mid_hook = h
                g.node(h, shape="point", width="0.01", color=t["parent"])
                # weight keeps the anchor directly above the child so the drop is a
                # clean vertical into the TOP of the box (heavy on a couple rail;
                # gentle for a lone parent so the couple above isn't dragged apart)
                g.edge(h, c, color=t["parent"], arrowsize="0.7", weight=w)

                # a married-in spouse (see attach_spouse above) gets its own
                # invisible hook chained into the rail immediately next to this
                # child's hook, so it's pulled to sit right beside its partner
                # instead of wherever dot's crossing-minimizer finds cheapest.
                # Outermost child -> spouse goes on the outward (free) side so
                # nothing else has to shift; otherwise it trails to the right.
                spouse_hook = None
                spouse = attach_spouse.get(c)
                if spouse is not None:
                    spouse_hook = f"{h}_spouse"
                    g.node(spouse_hook, shape="point", width="0.01", style="invis")
                    g.edge(spouse_hook, str(spouse), style="invis", weight=w)
                    anchor_hooks.add(spouse_hook)

                    # anchor the couple's own marriage point too — without this it
                    # stays wherever it landed before (often dragged toward the
                    # couple's own child if they have exactly one, since that lone
                    # child's hook has no rail of its own to hold it in place).
                    marriage_hook = f"{h}_marriage"
                    g.node(marriage_hook, shape="point", width="0.01", style="invis")
                    g.edge(marriage_hook, attach_marriage[c], style="invis", weight=w)
                    anchor_hooks.add(marriage_hook)

                # same idea for a linked co-parent who isn't a sibling here at
                # all (see attach_coparent above) — no marriage point involved,
                # just a direct pull on their own position.
                coparent_hook = None
                coparent = attach_coparent.get(c)
                if coparent is not None:
                    coparent_hook = f"{h}_coparent"
                    g.node(coparent_hook, shape="point", width="0.01", style="invis")
                    g.edge(coparent_hook, str(coparent), style="invis", weight=w)
                    anchor_hooks.add(coparent_hook)

                if idx == 0:
                    if spouse_hook is not None:
                        hooks.append(spouse_hook)
                        hooks.append(marriage_hook)
                    if coparent_hook is not None:
                        hooks.append(coparent_hook)
                hooks.append(h)
                if idx != 0:
                    if spouse_hook is not None:
                        hooks.append(marriage_hook)
                        hooks.append(spouse_hook)
                    if coparent_hook is not None:
                        hooks.append(coparent_hook)
            if len(hooks) == 1:
                g.edge(src, hooks[0], dir="none", color=t["parent"], weight=w)
            else:
                # the couple's drop lands directly on an existing child's hook
                # (the middle one) instead of a separate dedicated point. A
                # separate point needs its own position resolved by weighing
                # "stay under the couple above" against "stay on the straight
                # bus line" — those two pulls rarely agree exactly, and
                # whichever one loses shows up as a visible kink somewhere.
                # Landing on a real hook sidesteps the tug-of-war entirely: it
                # already has a strong, unambiguous position (weight `w` to
                # its own child). Weight it even higher than that so this
                # relationship — not the hook's own bypass-rail neighbors —
                # dominates the hook's exact coordinate.
                g.edge(src, mid_hook, dir="none", color=t["parent"], weight=str(int(w) * 2))
                rail = hooks
                with g.subgraph() as s:
                    s.attr(rank="same")
                    for h in rail:
                        s.node(h)
                    # keep every consecutive pair chained (invisibly through
                    # anchors) so ordering/position stays locked in
                    for a, b in zip(rail, rail[1:]):
                        if a in anchor_hooks or b in anchor_hooks:
                            s.edge(a, b, style="invis")
                        else:
                            s.edge(a, b, dir="none", color=t["parent"])   # the rail itself
                    # separately, draw the VISIBLE bus as a direct line between
                    # consecutive real (non-anchor) hooks — anchors sit inline
                    # in `rail` only for positioning, and skipping straight
                    # over them here is what keeps the actual bus unbroken
                    # instead of stopping dead at the last real hook before one.
                    real_rail = [n for n in rail if n not in anchor_hooks]
                    for a, b in zip(real_rail, real_rail[1:]):
                        if rail.index(b) - rail.index(a) > 1:
                            s.edge(a, b, dir="none", color=t["parent"])
        else:
            for c in children:
                g.edge(src, c, color=t["parent"], arrowsize="0.7")

    return g


def render_family_png(spec, out_path: str, theme: str = "light", arrows: str = "blocky") -> str:
    g = build_family_tree(
        people=spec["people"],
        clusters=spec["clusters"],
        parent_edges=spec.get("parent_edges", []),
        names=spec.get("names", {}),
        title=spec.get("title"),
        theme=theme,
        arrows=arrows,
        overrides=spec.get("overrides"),
    )
    data = g.pipe(format="png")
    with open(out_path, "wb") as fh:
        fh.write(data)
    return out_path
