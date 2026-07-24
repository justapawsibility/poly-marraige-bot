"""
Consent prompt.

A single message with Accept / Decline buttons. It can require approval from a
SET of users (needed for the rare "a sub invites an outsider" case, where both
the newcomer and the cluster's main must approve). Only required users can press
the buttons; everyone else gets an ephemeral brush-off.

- 5-minute window is native: the View's timeout=300 → on_timeout disables it.
- Re-validation: just before executing, validate() re-reads current state, so a
  proposal that became impossible during the 5 minutes (someone married
  elsewhere, etc.) fails cleanly instead of corrupting the graph.
"""

import discord


def _mentions(ids):
    return ", ".join(f"<@{i}>" for i in ids)


class ConsentView(discord.ui.View):
    def __init__(self, required_ids, on_accept, validate, description):
        super().__init__(timeout=300)  # 5 minutes
        self.required = set(required_ids)
        self.approved = set()
        self.on_accept = on_accept      # async () -> str  (message shown on success)
        self.validate = validate        # async () -> (ok: bool, reason: str)
        self.description = description
        self.message = None             # set by the caller after sending
        self.done = False

    async def interaction_check(self, interaction) -> bool:
        if interaction.user.id not in self.required:
            await interaction.response.send_message(
                "This proposal isn't waiting on you.", ephemeral=True
            )
            return False
        return True

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success)
    async def accept(self, button, interaction):
        self.approved.add(interaction.user.id)

        if not self.approved >= self.required:
            # still waiting on someone
            waiting = self.required - self.approved
            await interaction.response.edit_message(
                content=f"{self.description}\n\n"
                f"✅ Accepted by <@{interaction.user.id}>. Still waiting on: {_mentions(waiting)}",
                view=self,
            )
            return

        # everyone has approved → re-check the world hasn't changed
        ok, reason = await self.validate()
        self.done = True
        self.disable_all_items()
        if not ok:
            await interaction.response.edit_message(
                content=f"❌ Cancelled — {reason}", view=self
            )
        else:
            result = await self.on_accept()
            await interaction.response.edit_message(content=f"✅ {result}", view=self)
        self.stop()

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, button, interaction):
        self.done = True
        self.disable_all_items()
        await interaction.response.edit_message(
            content=f"❌ Declined by <@{interaction.user.id}>.", view=self
        )
        self.stop()

    async def on_timeout(self):
        if self.done:
            return
        self.disable_all_items()
        if self.message:
            try:
                await self.message.edit(
                    content="⌛ Proposal expired — no response within 5 minutes.",
                    view=self,
                )
            except discord.HTTPException:
                pass


def _prompt_text(description, required_ids):
    return (
        f"{description}\n\nWaiting on: {_mentions(required_ids)} "
        f"— press **Accept** (expires in 5 min)."
    )


async def request_consent(ctx, description, required_ids, on_accept, validate):
    """
    Send a consent prompt from a slash command and wire up the message handle
    so on_timeout can edit it. `required_ids` should already exclude the
    proposer (they consent by proposing).
    """
    view = ConsentView(required_ids, on_accept, validate, description)
    resp = await ctx.respond(content=_prompt_text(description, required_ids), view=view)
    view.message = await resp.original_response()
    return view


async def send_consent_followup(interaction, description, required_ids, on_accept, validate):
    """Same, but sent as a public follow-up from inside a button callback."""
    view = ConsentView(required_ids, on_accept, validate, description)
    msg = await interaction.followup.send(
        content=_prompt_text(description, required_ids), view=view
    )
    view.message = msg
    return view
