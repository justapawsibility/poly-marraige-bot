"""
Entry point. Opens the SQLite connection, attaches it to the bot for cogs to
use via self.bot.db, loads cogs, and runs.
"""

import asyncio
import logging
import os
import sys

# Ensure this file's directory is importable regardless of how the bot is
# launched (Python 3.11+ may omit the script dir; odd working dirs break it too).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import aiosqlite
import discord
from discord.ext import commands

import config
import db

logging.basicConfig(level=config.LOG_LEVEL)
log = logging.getLogger("familytree")

# This bot only needs to resolve members for names/mentions. That requires the
# privileged SERVER MEMBERS intent — enable it in the Developer Portal too.
intents = discord.Intents.default()
intents.members = True

bot = discord.Bot(
    intents=intents,
    debug_guilds=[config.DEV_GUILD] if config.DEV_GUILD else None,
)

# Cogs are loaded explicitly (folder auto-discovery via load_extensions("cogs")
# is brittle and fails on Python 3.14). Accept EITHER layout: the cog files in a
# cogs/ subfolder, or flat alongside main.py.
COG_NAMES = ("relationships", "tree", "admin")
HERE = os.path.dirname(os.path.abspath(__file__))


def _cog_module(name):
    if os.path.isfile(os.path.join(HERE, "cogs", f"{name}.py")):
        return f"cogs.{name}"
    if os.path.isfile(os.path.join(HERE, f"{name}.py")):
        return name
    raise RuntimeError(
        f"Couldn't find {name}.py — looked in ./cogs/ and alongside main.py."
    )


async def _enforce_guild_whitelist(guild):
    if config.ALLOWED_GUILD_ID and guild.id != config.ALLOWED_GUILD_ID:
        log.warning(
            "Leaving guild %s (%s) — not the allowed guild (%s).",
            guild.id, guild.name, config.ALLOWED_GUILD_ID,
        )
        await guild.leave()


@bot.event
async def on_ready():
    log.info("Ready as %s (%s)", bot.user, bot.user.id)
    for guild in list(bot.guilds):
        await _enforce_guild_whitelist(guild)


@bot.event
async def on_guild_join(guild):
    await _enforce_guild_whitelist(guild)


@bot.event
async def on_application_command_error(ctx, error):
    error = getattr(error, "original", error)
    if isinstance(error, commands.CheckFailure):
        return await _safe(ctx, "You can't use that command.")
    if isinstance(error, discord.Forbidden):
        return await _safe(ctx, "I'm missing permissions to do that.")
    log.exception("Unhandled command error", exc_info=error)
    await _safe(ctx, "Something went wrong.")


async def _safe(ctx, msg):
    try:
        await ctx.respond(msg, ephemeral=True)
    except discord.InteractionResponded:
        await ctx.followup.send(msg, ephemeral=True)


async def main():
    bot.db = await aiosqlite.connect(config.DATABASE_PATH)
    await db.init_db(bot.db)
    for name in COG_NAMES:
        bot.load_extension(_cog_module(name))
    try:
        async with bot:
            await bot.start(config.TOKEN)
    finally:
        await bot.db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Shutting down.")
