"""
Admin overrides — bypass consent. Usable by server Administrators and by any
user ID in config.ADMIN_IDS (the owner is baked in there).

Force-ADD for spouses is available via /admin marry; force-ADD for parent/child
is /admin adopt.
"""

import discord
from discord.ext import commands

import config
import db
from render import COLOR_NAMES, normalize_color


class ConfirmReset(discord.ui.View):
    def __init__(self, author_id):
        super().__init__(timeout=30)
        self.author_id = author_id
        self.value = None

    async def interaction_check(self, interaction):
        return interaction.user.id == self.author_id

    @discord.ui.button(label="Wipe everything", style=discord.ButtonStyle.danger)
    async def confirm(self, button, interaction):
        self.value = True
        self.disable_all_items()
        await interaction.response.edit_message(content="Wiping…", view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, button, interaction):
        self.value = False
        self.disable_all_items()
        await interaction.response.edit_message(content="Cancelled.", view=self)
        self.stop()


class Admin(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # No default_member_permissions: that would HIDE the command from anyone
    # without the Administrator role — including allow-listed users who aren't
    # server admins. So visibility is open to everyone; cog_check below does the
    # real gating, and non-authorised users get a polite refusal if they try.
    admin = discord.SlashCommandGroup("admin", "Admin overrides")

    async def cog_check(self, ctx):
        # allowed if a server Administrator OR on the config allow-list (owner)
        return (
            ctx.author.guild_permissions.administrator
            or ctx.author.id in config.ADMIN_IDS
        )

    @admin.command(description="Force-marry two people (first is the main); bypasses consent")
    async def marry(self, ctx, a: discord.Member, b: discord.Member):
        if a.id == b.id:
            return await ctx.respond("Those are the same person.", ephemeral=True)
        if a.bot or b.bot:
            return await ctx.respond("Bots can't marry.", ephemeral=True)

        database = self.bot.db
        pa = await db.get_person(database, a.id)
        pb = await db.get_person(database, b.id)
        ca = pa["cluster_id"] if pa else None
        cb = pb["cluster_id"] if pb else None

        # both already partnered
        if ca is not None and cb is not None:
            if ca == cb:
                return await ctx.respond("They're already married.", ephemeral=True)
            return await ctx.respond(
                "They're in separate clusters — eject one first (`/admin eject`).",
                ephemeral=True,
            )

        # one is partnered → the other joins that cluster (existing main stays)
        if cb is not None:
            await db.join_cluster(database, cb, a.id)
            main = await db.cluster_main(database, cb)
            return await ctx.respond(f"<@{a.id}> joined <@{main}>'s cluster.")
        if ca is not None:
            await db.join_cluster(database, ca, b.id)
            main = await db.cluster_main(database, ca)
            return await ctx.respond(f"<@{b.id}> joined <@{main}>'s cluster.")

        # neither partnered → new cluster, first person is the main
        await db.form_cluster(database, a.id, b.id)
        await ctx.respond(f"Married <@{a.id}> and <@{b.id}>.")

    @admin.command(description="Force-remove someone from their cluster; bypasses consent")
    async def divorce(self, ctx, user: discord.Member):
        p = await db.get_person(self.bot.db, user.id)
        if not p or p["cluster_id"] is None:
            return await ctx.respond("They're not in a cluster.", ephemeral=True)
        await db.remove_from_cluster(self.bot.db, user.id)
        await ctx.respond(f"Removed <@{user.id}> from their cluster.")

    @admin.command(description="Force-add a parent/child link (parent → child order); bypasses consent")
    async def adopt(self, ctx, parent: discord.Member, child: discord.Member):
        if parent.id == child.id:
            return await ctx.respond("That's the same person.", ephemeral=True)
        if parent.bot or child.bot:
            return await ctx.respond("Bots can't have parent/child links.", ephemeral=True)
        database = self.bot.db
        if await db.has_edge(database, parent.id, child.id, "parent"):
            return await ctx.respond("That link already exists.", ephemeral=True)
        if await db.creates_parent_cycle(database, parent.id, child.id):
            return await ctx.respond(
                "That would create a parent/child loop.", ephemeral=True
            )
        await db.add_parent(database, parent.id, child.id)
        await ctx.respond(f"<@{parent.id}> is now the parent of <@{child.id}>.")

    @admin.command(description="Set (or reset) someone's node colour on the tree")
    async def color(
        self,
        ctx,
        user: discord.Member,
        value: discord.Option(
            str, "Hex (#4dabf7), a colour name, or 'reset'/blank", required=False
        ) = None,
    ):
        database = self.bot.db
        if value is None:
            await db.set_color(database, user.id, None)
            return await ctx.respond(f"Reset <@{user.id}>'s node colour to default.")

        norm = normalize_color(value)
        if norm is None:
            names = ", ".join(sorted(COLOR_NAMES))
            return await ctx.respond(
                f"Invalid colour. Use a hex code like `#4dabf7`, `reset`, or one of: {names}.",
                ephemeral=True,
            )
        if norm == "RESET":
            await db.set_color(database, user.id, None)
            return await ctx.respond(f"Reset <@{user.id}>'s node colour to default.")

        await db.set_color(database, user.id, norm)
        await ctx.respond(f"Set <@{user.id}>'s node colour to `{norm}`.")

    # ----- server-wide tree appearance (global; admin-only) ------------------ #

    async def _apply_setting(self, ctx, key, label, value, extras=None):
        """Shared handler for the global colour settings: blank/'reset' clears it
        (revert to theme default), a recognised special literal (e.g. 'transparent')
        is stored as-is, otherwise validate as a colour. `extras` maps lowercased
        literals → stored value."""
        database = self.bot.db
        raw = (value or "").strip().lower()
        if value is None or raw in ("reset", "default", "none", "clear", ""):
            await db.set_setting(database, key, None)
            return await ctx.respond(f"Reset {label} to the default.")
        if extras and raw in extras:
            await db.set_setting(database, key, extras[raw])
            return await ctx.respond(f"Set {label} to {extras[raw]} for everyone.")
        norm = normalize_color(value)
        if norm == "RESET":
            await db.set_setting(database, key, None)
            return await ctx.respond(f"Reset {label} to the default.")
        if norm is None:
            names = ", ".join(sorted(COLOR_NAMES))
            return await ctx.respond(
                f"Invalid colour. Use a hex code like `#4dabf7`, `reset`, or one of: {names}.",
                ephemeral=True,
            )
        await db.set_setting(database, key, norm)
        await ctx.respond(f"Set {label} to `{norm}` for everyone.")

    @admin.command(description="Set the tree background colour for everyone (blank/'reset' = default)")
    async def background(
        self,
        ctx,
        value: discord.Option(
            str, "Hex (#1e1e2e), a colour name, 'transparent', or 'reset'/blank",
            required=False,
        ) = None,
    ):
        await self._apply_setting(
            ctx, "bg", "the tree background", value, extras={"transparent": "transparent"}
        )

    @admin.command(description="Set a line colour on the tree for everyone (blank/'reset' = default)")
    async def linecolor(
        self,
        ctx,
        which: discord.Option(
            str,
            "Which lines to recolour",
            choices=[
                discord.OptionChoice(name="Marriage lines", value="marriage"),
                discord.OptionChoice(name="Parent/child lines", value="parent"),
            ],
        ),
        value: discord.Option(
            str, "Hex (#e8590c), a colour name, or 'reset'/blank", required=False
        ) = None,
    ):
        label = "the marriage line colour" if which == "marriage" else "the parent/child line colour"
        await self._apply_setting(ctx, which, label, value)

    @admin.command(description="Set the default node colour for everyone (unstyled nodes; blank/'reset' = default)")
    async def defaultcolor(
        self,
        ctx,
        value: discord.Option(
            str, "Hex (#d0bfff), a colour name, or 'reset'/blank", required=False
        ) = None,
    ):
        await self._apply_setting(ctx, "default_fill", "the default node colour", value)

    @admin.command(description="Force-remove a parent/child link (parent → child order)")
    async def unparent(self, ctx, parent: discord.Member, child: discord.Member):
        if not await db.has_edge(self.bot.db, parent.id, child.id, "parent"):
            return await ctx.respond("That link doesn't exist.", ephemeral=True)
        await db.remove_parent(self.bot.db, parent.id, child.id)
        await ctx.respond(f"Removed: <@{parent.id}> → <@{child.id}>.")

    @admin.command(
        description="Merge two accounts into one node on the tree (at least one must be unpartnered)"
    )
    async def merge(self, ctx, primary: discord.Member, alias: discord.Member):
        if primary.id == alias.id:
            return await ctx.respond("Those are the same person.", ephemeral=True)
        if primary.bot or alias.bot:
            return await ctx.respond("Bots can't be merged.", ephemeral=True)
        database = self.bot.db

        # structural checks — no chains or double-merges
        if await db.alias_primary(database, alias.id) is not None:
            return await ctx.respond(
                f"<@{alias.id}> is already merged into someone — unmerge it first.",
                ephemeral=True,
            )
        if await db.aliases_of(database, alias.id):
            return await ctx.respond(
                f"<@{alias.id}> already has accounts merged into it. Make it the "
                f"**primary** instead, or unmerge those first.",
                ephemeral=True,
            )
        if await db.alias_primary(database, primary.id) is not None:
            return await ctx.respond(
                f"<@{primary.id}> is itself merged into another account — merge into "
                f"that one instead.",
                ephemeral=True,
            )

        # a merged node can live in AT MOST one cluster, so refuse if the primary's
        # side is already partnered AND the incoming alias is partnered too
        group = [primary.id] + await db.aliases_of(database, primary.id)
        group_partnered = False
        for x in group:
            gp = await db.get_person(database, x)
            if gp and gp["cluster_id"] is not None:
                group_partnered = True
                break
        pa = await db.get_person(database, alias.id)
        alias_partnered = pa is not None and pa["cluster_id"] is not None
        if group_partnered and alias_partnered:
            return await ctx.respond(
                "Both accounts are married (each in a cluster). At least one must be "
                "unpartnered to merge — divorce one first, then merge.",
                ephemeral=True,
            )

        await db.add_alias(database, alias.id, primary.id)
        await ctx.respond(
            f"Merged <@{alias.id}> into <@{primary.id}> — they'll draw as a single "
            f"node (shown as <@{primary.id}>) on the tree. Use `/admin unmerge` to undo."
        )

    @admin.command(description="Undo a merge (pass either of the merged accounts)")
    async def unmerge(self, ctx, user: discord.Member):
        database = self.bot.db
        pr = await db.alias_primary(database, user.id)
        if pr is not None:
            await db.remove_alias(database, user.id)
            return await ctx.respond(f"Unmerged <@{user.id}> from <@{pr}>.")
        merged = await db.aliases_of(database, user.id)
        if merged:
            for a in merged:
                await db.remove_alias(database, a)
            who = ", ".join(f"<@{a}>" for a in merged)
            return await ctx.respond(f"Unmerged {who} from <@{user.id}>.")
        await ctx.respond(f"<@{user.id}> isn't merged with anyone.", ephemeral=True)

    @admin.command(description="Wipe ALL relationship data (irreversible)")
    async def reset(self, ctx):
        view = ConfirmReset(ctx.author.id)
        await ctx.respond(
            "⚠️ This deletes **every** relationship on the server. Are you sure?",
            view=view,
            ephemeral=True,
        )
        await view.wait()
        if view.value:
            await db.wipe_all(self.bot.db)


def setup(bot):
    bot.add_cog(Admin(bot))
