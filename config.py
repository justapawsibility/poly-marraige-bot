
"""Configuration — everything secret comes from the environment."""
import os
from dotenv import load_dotenv
 
load_dotenv()
 
TOKEN = os.environ["DISCORD_TOKEN"]                       # required; fail loudly if missing
DEV_GUILD = int(os.getenv("DEV_GUILD", "0")) or None      # set this while developing → instant command sync
ALLOWED_GUILD_ID = int(os.getenv("ALLOWED_GUILD_ID", "0")) or None  # if set, bot leaves any other guild
DATABASE_PATH = os.getenv("DATABASE_PATH", "familytree.db")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
 
# Users who may run /admin commands regardless of their Discord server role.
# The owner ID is baked in; add more via EXTRA_ADMIN_IDS (comma-separated).
ADMIN_IDS = {1207914459411259412}
ADMIN_IDS |= {
    int(x) for x in os.getenv("EXTRA_ADMIN_IDS", "").replace(" ", "").split(",") if x
}
 
