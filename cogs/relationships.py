"""
Relationship commands: forming and breaking links.

Consent model
-------------
- Creating any link (marry / parent / child) needs the other party.
- Joining an existing cluster needs {newcomer, cluster main} (minus proposer).
- /leave is UNILATERAL (you can always exit).
- Removing SOMEONE ELSE (divorce / unparent) needs their consent
  (or an admin using the /admin commands).
- Every consent prompt re-validates at accept time.
"""

import discord
from discord.ext import commands

import db
import render
from consent import request_consent, send_consent_followup

# color palette + validator live in render.py (shared with /admin color)
COLOR_NAMES = render.COLOR_NAMES
normalize_color = render.normalize_color


class MainPicker(discord.ui.View):
    """Ephemeral prompt shown to the proposer when neither party is yet in a
    cluster: decide who will be the (single) main of the new cluster."""

    def __init__(self, cog, proposer_id, target_id):
        super().__init__(timeout=120)
        self.cog = cog
        self.proposer_id = proposer_id
        self.target_id = target_id

    async def interaction_check(self, interaction):
        if interaction.user.id != self.proposer_id:
            await interaction.response.send_message("Not your prompt.", ephemeral=True)
            return False
        return True

    async def _choose(self, interaction, main_id):
        sub_id = self.target_id if main_id == self.proposer_id else self.proposer_id
        self.disable_all_items()
        await interaction.response.edit_message(
            content=f"Main will be <@{main_id}>. Sending the proposal…", view=self
        )

        database = self.cog.bot.db

        async def validate():
            p = await db.get_person(database, self.proposer_id)
            t = await db.get_person(database, self.target_id)
            if (p and p["cluster_id"] is not None) or (t and t["cluster_id"] is not None):
                return False, "one of you joined a cluster in the meantime."
            return True, ""

        async def on_accept():
            await db.form_cluster(database, main_id, sub_id)
            return f"<@{main_id}> and <@{sub_id}> are now married."

        # target consents (proposer already consented by proposing + picking)
        await send_consent_followup(
            interaction,
            description=f"💍 <@{self.proposer_id}> proposes marriage to <@{self.target_id}> "
            f"(main: <@{main_id}>).",
            required_ids=[self.target_id],
            on_accept=on_accept,
            validate=validate,
        )
        self.stop()

    @discord.ui.button(label="I'm the main", style=discord.ButtonStyle.primary)
    async def me(self, button, interaction):
        await self._choose(interaction, self.proposer_id)

    @discord.ui.button(label="They're the main", style=discord.ButtonStyle.secondary)
    async def them(self, button, interaction):
        await self._choose(interaction, self.target_id)


class Relationships(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------------ marry
    @discord.slash_command(description="Propose marriage / join a poly cluster")
    async def marry(self, ctx, user: discord.Member):
        me, them = ctx.author.id, user.id
        if me == them:
            return await ctx.respond("You can't marry yourself.", ephemeral=True)
        if user.bot:
            return await ctx.respond("You can't marry a bot.", ephemeral=True)

        database = self.bot.db
        p = await db.get_person(database, me)
        t = await db.get_person(database, them)
        p_cluster = p["cluster_id"] if p else None
        t_cluster = t["cluster_id"] if t else None

        # both already partnered
        if p_cluster is not None and t_cluster is not None:
            if p_cluster == t_cluster:
                return await ctx.respond("You're already married to them.", ephemeral=True)
            return await ctx.respond(
                "You're both already in separate clusters. One of you must `/leave` first.",
                ephemeral=True,
            )

        # target is in a cluster, proposer is not → proposer joins as sub
        if t_cluster is not None:
            cid = t_cluster
            main = await db.cluster_main(database, cid)
            members = await db.cluster_members(database, cid)
            required = list(members)  # everyone already in the cluster must approve

            async def validate():
                pp = await db.get_person(database, me)
                if pp and pp["cluster_id"] is not None:
                    return False, "you joined a cluster in the meantime."
                if not await db.cluster_members(database, cid):
                    return False, "that cluster no longer exists."
                return True, ""

            async def on_accept():
                await db.join_cluster(database, cid, me)
                return f"<@{me}> joined the cluster — now married to everyone in it."

            desc = (
                f"💍 <@{me}> wants to join <@{main}>'s cluster "
                f"({len(members)} members). **Everyone in the cluster must approve.**"
            )
            return await request_consent(ctx, desc, required, on_accept, validate)

        # proposer is in a cluster, target is not → target joins as sub
        if p_cluster is not None:
            cid = p_cluster
            main = await db.cluster_main(database, cid)
            members = await db.cluster_members(database, cid)
            # everyone already in the cluster (except the proposer, who consents
            # by proposing) plus the newcomer must approve
            required = [m for m in members if m != me] + [them]

            async def validate():
                tt = await db.get_person(database, them)
                if tt and tt["cluster_id"] is not None:
                    return False, "they joined a cluster in the meantime."
                if not await db.cluster_members(database, cid):
                    return False, "the cluster no longer exists."
                return True, ""

            async def on_accept():
                await db.join_cluster(database, cid, them)
                return f"<@{them}> joined the cluster — now married to everyone in it."

            desc = (
                f"💍 <@{me}> invites <@{them}> into <@{main}>'s cluster "
                f"({len(members)} members). **Everyone in the cluster and <@{them}> must approve.**"
            )
            return await request_consent(ctx, desc, required, on_accept, validate)

        # neither in a cluster → pick a main, then get target's consent
        await ctx.respond(
            content=f"Neither of you is in a cluster yet. Who's the main of the new one, "
            f"you or <@{them}>?",
            view=MainPicker(self, me, them),
            ephemeral=True,
        )

    # ----------------------------------------------------------- parent/child
    async def _propose_parent(self, ctx, parent_id, child_id, verb):
        database = self.bot.db
        if parent_id == child_id:
            return await ctx.respond("That doesn't make sense.", ephemeral=True)
        if await db.has_edge(database, parent_id, child_id, "parent"):
            return await ctx.respond("That link already exists.", ephemeral=True)
        if await db.creates_parent_cycle(database, parent_id, child_id):
            return await ctx.respond(
                "That would create a parent/child loop.", ephemeral=True
            )

        # whichever party ISN'T the proposer must consent
        target = child_id if ctx.author.id == parent_id else parent_id

        async def validate():
            if await db.has_edge(database, parent_id, child_id, "parent"):
                return False, "that link already exists."
            if await db.creates_parent_cycle(database, parent_id, child_id):
                return False, "that would create a loop."
            return True, ""

        async def on_accept():
            await db.add_parent(database, parent_id, child_id)
            return f"<@{parent_id}> is now the parent of <@{child_id}>."

        await request_consent(ctx, verb, [target], on_accept, validate)

    @discord.slash_command(description="Declare that someone is YOUR parent")
    async def parent(self, ctx, user: discord.Member):
        if user.bot:
            return await ctx.respond("A bot can't be your parent.", ephemeral=True)
        await self._propose_parent(
            ctx, parent_id=user.id, child_id=ctx.author.id,
            verb=f"👪 <@{ctx.author.id}> says <@{user.id}> is their parent.",
        )

    @discord.slash_command(description="Declare that someone is YOUR child")
    async def child(self, ctx, user: discord.Member):
        if user.bot:
            return await ctx.respond("A bot can't be your child.", ephemeral=True)
        await self._propose_parent(
            ctx, parent_id=ctx.author.id, child_id=user.id,
            verb=f"👪 <@{ctx.author.id}> says <@{user.id}> is their child.",
        )

    # ------------------------------------------------------------ self-leave
    async def _leave_cluster(self, ctx):
        """Unilaterally remove the caller from their cluster (no consent)."""
        database = self.bot.db
        p = await db.get_person(database, ctx.author.id)
        if not p or p["cluster_id"] is None:
            return await ctx.respond("You're not in a cluster.", ephemeral=True)
        was_main = p["is_main"]
        await db.remove_from_cluster(database, ctx.author.id)
        note = " The main role passed to the earliest-joined remaining member." if was_main else ""
        await ctx.respond(f"<@{ctx.author.id}> left their cluster.{note}")

    @discord.slash_command(description="Leave your cluster — alias for /divorce with no target")
    async def leave(self, ctx):
        await self._leave_cluster(ctx)

    # ---------------------------------------------------------------- divorce
    @discord.slash_command(
        description="No target: divorce yourself out. With a target: remove them (needs their consent)."
    )
    async def divorce(self, ctx, user: discord.Member = None):
        me = ctx.author.id

        # no target (or targeting yourself) → unilateral self-divorce, like /leave
        if user is None or user.id == me:
            return await self._leave_cluster(ctx)

        them = user.id
        database = self.bot.db
        p = await db.get_person(database, me)
        t = await db.get_person(database, them)
        if not p or p["cluster_id"] is None or not t or t["cluster_id"] != p["cluster_id"]:
            return await ctx.respond("You two aren't in the same cluster.", ephemeral=True)

        cid = p["cluster_id"]

        async def validate():
            tt = await db.get_person(database, them)
            if not tt or tt["cluster_id"] != cid:
                return False, "they're no longer in your cluster."
            return True, ""

        async def on_accept():
            await db.remove_from_cluster(database, them)
            return f"<@{them}> was removed from the cluster."

        await request_consent(
            ctx,
            f"💔 <@{me}> wants to remove <@{them}> from the cluster. "
            f"(Note: this ejects them from the whole group, not just from you.)",
            [them],
            on_accept,
            validate,
        )

    # -------------------------------------------------------------- unparent
    @discord.slash_command(description="Remove a parent/child link (needs their consent)")
    async def unparent(self, ctx, user: discord.Member):
        me, them = ctx.author.id, user.id
        database = self.bot.db
        # figure out which direction the link runs
        if await db.has_edge(database, them, me, "parent"):
            parent_id, child_id = them, me
        elif await db.has_edge(database, me, them, "parent"):
            parent_id, child_id = me, them
        else:
            return await ctx.respond("There's no parent/child link with them.", ephemeral=True)

        async def validate():
            if not await db.has_edge(database, parent_id, child_id, "parent"):
                return False, "that link no longer exists."
            return True, ""

        async def on_accept():
            await db.remove_parent(database, parent_id, child_id)
            return f"Removed: <@{parent_id}> → <@{child_id}>."

        await request_consent(
            ctx,
            f"💔 <@{me}> wants to remove the parent/child link with <@{them}>.",
            [them],
            on_accept,
            validate,
        )

    # ---------------------------------------------------------- relationships
    @discord.slash_command(description="Show someone's relationships as text")
    async def relationships(self, ctx, user: discord.Member = None):
        target = user or ctx.author
        database = self.bot.db
        uid = target.id
        p = await db.get_person(database, uid)

        lines = [f"**Relationships for {target.display_name}:**"]

        if p and p["cluster_id"] is not None:
            members = await db.cluster_members(database, p["cluster_id"])
            main = await db.cluster_main(database, p["cluster_id"])
            others = [m for m in members if m != uid]
            role = "main" if p["is_main"] else "sub"
            lines.append(f"• Cluster ({role}, main is <@{main}>): {', '.join(f'<@{m}>' for m in others) or '—'}")
        else:
            lines.append("• Not in a cluster")

        parents = await db.parents_of(database, uid)
        lines.append(f"• Parents: {', '.join(f'<@{x}>' for x in parents) or '—'}")
        children = await db.children_of(database, uid)
        lines.append(f"• Children: {', '.join(f'<@{x}>' for x in children) or '—'}")

        await ctx.respond("\n".join(lines), ephemeral=True)

    # ------------------------------------------------------------------ color
    @discord.slash_command(
        description="Set your node's colour on the tree (hex like #4dabf7, a name, or blank to reset)"
    )
    async def color(
        self,
        ctx,
        value: discord.Option(
            str, "Hex (#4dabf7), a colour name, or 'reset'", required=False
        ) = None,
    ):
        database = self.bot.db
        if value is None:
            await db.set_color(database, ctx.author.id, None)
            return await ctx.respond("Your node colour is reset to the default.", ephemeral=True)

        norm = normalize_color(value)
        if norm is None:
            names = ", ".join(sorted(COLOR_NAMES))
            return await ctx.respond(
                f"That's not a valid colour. Use a hex code like `#4dabf7`, `reset`, "
                f"or one of: {names}.",
                ephemeral=True,
            )
        if norm == "RESET":
            await db.set_color(database, ctx.author.id, None)
            return await ctx.respond("Your node colour is reset to the default.", ephemeral=True)

        await db.set_color(database, ctx.author.id, norm)
        await ctx.respond(f"Your node colour is now `{norm}`. Run `/tree` to see it.", ephemeral=True)


def setup(bot):
    bot.add_cog(Relationships(bot))
