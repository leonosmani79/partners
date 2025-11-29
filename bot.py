import os
import datetime as dt
from typing import Optional, Dict

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

# --------- LOAD ENV VARIABLES --------- #
load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID"))

# --------- INTENTS / BOT SETUP --------- #
intents = discord.Intents.default()
intents.guilds = True
intents.members = True  # needed to read member roles

bot = commands.Bot(command_prefix="!", intents=intents)

# --------- CONFIG (IN MEMORY) --------- #
# Role + channel that CAN use @everyone
tag_role_id: Optional[int] = None
tag_channel_id: Optional[int] = None

# Role + channel that CANNOT use @everyone
notag_role_id: Optional[int] = None
notag_channel_id: Optional[int] = None

# Per-user partners text: user_id -> message
user_partners_messages: Dict[int, str] = {}

# Per-user cooldown: user_id -> last used datetime
user_last_partners_use: Dict[int, dt.datetime] = {}
COOLDOWN = dt.timedelta(hours=6)  # 6-hour cooldown PER USER


# --------- HELPERS --------- #
def is_admin(interaction: discord.Interaction) -> bool:
    perms = interaction.user.guild_permissions
    return perms.manage_guild or perms.administrator


def has_tag_role(member: discord.Member) -> bool:
    if tag_role_id is None:
        return False
    return any(role.id == tag_role_id for role in member.roles)


def has_notag_role(member: discord.Member) -> bool:
    if notag_role_id is None:
        return False
    return any(role.id == notag_role_id for role in member.roles)


def get_user_group(member: discord.Member) -> Optional[str]:
    """
    Returns:
      "tag"    -> user is in tag_role (can @everyone)
      "notag"  -> user is in notag_role (cannot @everyone)
      None     -> user in neither
    If user has both, we prefer "tag".
    """
    if has_tag_role(member):
        return "tag"
    if has_notag_role(member):
        return "notag"
    return None


# --------- EVENTS --------- #
@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (ID: {bot.user.id})")
    guild = discord.Object(id=GUILD_ID)

    bot.tree.copy_global_to(guild=guild)
    await bot.tree.sync(guild=guild)

    print("Slash commands synced.")


# --------- /partners --------- #
@bot.tree.command(
    name="partners",
    description="Use your partners message (6h cooldown per user).",
)
async def partners(interaction: discord.Interaction):
    member: discord.Member = interaction.user

    # Which group is this user in?
    group = get_user_group(member)
    if group is None:
        await interaction.response.send_message(
            "❌ You do not have a partners role. "
            "Ask an admin to add you to the correct role.",
            ephemeral=True,
        )
        return

    # Check config exists for that group
    if group == "tag":
        if tag_channel_id is None:
            await interaction.response.send_message(
                "❌ The tag partners channel has not been set. "
                "Ask an admin to use `/setpartners_tag`.",
                ephemeral=True,
            )
            return
        channel_id = tag_channel_id
    else:  # "notag"
        if notag_channel_id is None:
            await interaction.response.send_message(
                "❌ The no-tag partners channel has not been set. "
                "Ask an admin to use `/setpartners_notag`.",
                ephemeral=True,
            )
            return
        channel_id = notag_channel_id

    # Check this user has a saved message
    user_id = member.id
    if user_id not in user_partners_messages:
        await interaction.response.send_message(
            "❌ You don't have a saved partners message yet.\n"
            "Set one with `/setpartnerstext` first.",
            ephemeral=True,
        )
        return

    # Per-user cooldown check
    now = dt.datetime.utcnow()
    last_used = user_last_partners_use.get(user_id)

    if last_used is not None:
        next_available = last_used + COOLDOWN
        if now < next_available:
            remaining = next_available - now
            hours = remaining.seconds // 3600
            minutes = (remaining.seconds % 3600) // 60
            await interaction.response.send_message(
                f"⏳ You are on cooldown.\n"
                f"You can use this again in **{hours}h {minutes}m**.",
                ephemeral=True,
            )
            return

    # Fetch channel
    channel = interaction.guild.get_channel(channel_id)
    if channel is None or not isinstance(channel, discord.abc.Messageable):
        await interaction.response.send_message(
            "❌ The configured partners channel is invalid. "
            "Ask an admin to set it again.",
            ephemeral=True,
        )
        return

    # Get this user's saved message
    raw_message = user_partners_messages[user_id]
    text_to_send = raw_message.replace("{user}", member.mention)

    # If in no-tag group, block @everyone / @here
    if group == "notag":
        lowered = text_to_send.lower()
        if "@everyone" in lowered or "@here" in lowered:
            await interaction.response.send_message(
                "❌ Your partners message cannot contain `@everyone` or `@here` "
                "because your role is not allowed to use those mentions.",
                ephemeral=True,
            )
            return

    # Send the message
    await channel.send(text_to_send)

    # Update per-user cooldown
    user_last_partners_use[user_id] = now

    await interaction.response.send_message(
        "✅ Your partners message has been sent.",
        ephemeral=True,
    )


# --------- /setpartners_tag (admin only) --------- #
@bot.tree.command(
    name="setpartners_tag",
    description="Set role + channel for partners group that CAN use @everyone (admin only).",
)
@app_commands.describe(
    role="Role that can use /partners with @everyone",
    channel="Channel where tag-group partners messages will be sent",
)
async def setpartners_tag(
    interaction: discord.Interaction,
    role: discord.Role,
    channel: discord.TextChannel,
):
    global tag_role_id, tag_channel_id

    if not is_admin(interaction):
        await interaction.response.send_message(
            "❌ You do not have permission to use this command.",
            ephemeral=True,
        )
        return

    tag_role_id = role.id
    tag_channel_id = channel.id

    await interaction.response.send_message(
        f"✅ Tag partners configuration updated.\n"
        f"**Role:** {role.mention}\n"
        f"**Channel:** {channel.mention}\n"
        f"Members with this role can use `@everyone` (if the bot has permission).",
        ephemeral=True,
    )


# --------- /setpartners_notag (admin only) --------- #
@bot.tree.command(
    name="setpartners_notag",
    description="Set role + channel for partners group that CANNOT use @everyone (admin only).",
)
@app_commands.describe(
    role="Role that can use /partners WITHOUT @everyone",
    channel="Channel where no-tag partners messages will be sent",
)
async def setpartners_notag(
    interaction: discord.Interaction,
    role: discord.Role,
    channel: discord.TextChannel,
):
    global notag_role_id, notag_channel_id

    if not is_admin(interaction):
        await interaction.response.send_message(
            "❌ You do not have permission to use this command.",
            ephemeral=True,
        )
        return

    notag_role_id = role.id
    notag_channel_id = channel.id

    await interaction.response.send_message(
        f"✅ No-tag partners configuration updated.\n"
        f"**Role:** {role.mention}\n"
        f"**Channel:** {channel.mention}\n"
        f"Members with this role CANNOT use `@everyone` / `@here` in their message.",
        ephemeral=True,
    )


# --------- /setpartnerstext (each user sets their own) --------- #
@bot.tree.command(
    name="setpartnerstext",
    description="Set YOUR partners message text.",
)
@app_commands.describe(
    message="Your partners message. Use {user} to mention yourself.",
)
async def setpartnerstext(
    interaction: discord.Interaction,
    message: str,
):
    member: discord.Member = interaction.user
    user_id = member.id

    # Must be admin, tag role, or no-tag role to set text
    if not (
        is_admin(interaction) or
        has_tag_role(member) or
        has_notag_role(member)
    ):
        await interaction.response.send_message(
            "❌ You are not allowed to set a partners message.\n"
            "You need a partners role or admin.",
            ephemeral=True,
        )
        return

    user_partners_messages[user_id] = message

    await interaction.response.send_message(
        "✅ Your partners message has been saved.\n"
        f"Preview:\n`{message}`",
        ephemeral=True,
    )


# --------- RUN BOT --------- #
bot.run(TOKEN)
