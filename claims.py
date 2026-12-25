import os
import re
import discord
from discord import app_commands
from discord.ext import commands, tasks
import database as db

ID_REGEX = re.compile(r"\b(\d{17,20})\b")
PRIORITY_CHANNEL_ID = int(os.getenv("PRIORITY_CHANNEL_ID", "0"))

class PersistentClaimView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    def _get_universe_id(self, interaction: discord.Interaction) -> int | None:
        if not interaction.message or not interaction.message.embeds:
            return None
        embed = interaction.message.embeds[0]
        text_blob = (embed.description or "") + "\n" + (embed.footer.text or "")
        match = re.search(r"Universe ID:\s*(\d+)", text_blob)
        return int(match.group(1)) if match else None

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.success, custom_id="rosearch:claim_game")
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        universe_id = self._get_universe_id(interaction)
        if not universe_id:
            return await interaction.response.send_message("❌ Could not find Universe ID.", ephemeral=True)

        game = await db.get_game(universe_id)
        if not game:
            return await interaction.response.send_message("❌ Game not found in database.", ephemeral=True)

        if game["status"] == "claimed" and game.get("claim_expires_at"):
            import time
            if int(game["claim_expires_at"]) > int(time.time()):
                return await interaction.response.send_message(
                    f"⏳ Already claimed by <@{game['claimed_by']}> until <t:{game['claim_expires_at']}:R>.",
                    ephemeral=True
                )
        if game["status"] == "verified":
            return await interaction.response.send_message("✅ This game has already been verified!", ephemeral=True)

        existing = await db.get_active_claim_for_user(interaction.user.id)
        if existing:
            return await interaction.response.send_message(
                f"⚠️ You already have an active claim on **{existing['name']}** (expires <t:{existing['claim_expires_at']}:R>). Submit DM proof first!",
                ephemeral=True
            )

        expires_at = await db.claim_game(universe_id, interaction.user.id, duration_seconds=7200)
        if not expires_at:
            return await interaction.response.send_message("⏳ This game was just claimed by another scout. Try another lead.", ephemeral=True)

        embed = interaction.message.embeds[0]
        embed.color = 0xE67E22
        embed.add_field(name="🔒 Claimed By", value=f"<@{interaction.user.id}> (Expires <t:{expires_at}:R>)", inline=False)

        disabled_view = discord.ui.View()
        disabled_view.add_item(discord.ui.Button(label="Claimed", style=discord.ButtonStyle.secondary, disabled=True))
        await interaction.message.edit(embed=embed, view=disabled_view)

        if game.get("thread_id"):
            thread = interaction.guild.get_thread(game["thread_id"])
            if thread:
                await thread.send(f"🔒 <@{interaction.user.id}> claimed **{game['name']}**! Proof due <t:{expires_at}:R>.")

        dm_sent = True
        try:
            dm_embed = discord.Embed(
                title=f"🎯 Claimed: {game['name']}",
                description=(
                    f"You have **2 hours** (until <t:{expires_at}:R>) to submit proof of contact with the game owner.\n\n"
                    "**Reply right here in this DM with BOTH:**\n"
                    "1️⃣ The owner's **numeric Discord User ID** (17–20 digits)\n"
                    "2️⃣ A **screenshot attachment** showing your DM / friend request / outreach to the owner"
                ),
                color=0x2ECC71
            )
            await interaction.user.send(embed=dm_embed)
        except discord.Forbidden:
            dm_sent = False

        if dm_sent:
            await interaction.response.send_message("✅ Claimed! Check your DMs to submit your owner ID + screenshot proof within 2 hours.", ephemeral=True)
        else:
            await interaction.response.send_message(
                "⚠️ Claimed, **but your DMs are closed!** Enable DMs from server members and send me the owner's Discord ID + screenshot attachment within 2 hours.",
                ephemeral=True
            )

    @discord.ui.button(label="Priority", style=discord.ButtonStyle.primary, custom_id="rosearch:priority_flag")
    async def priority_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        universe_id = self._get_universe_id(interaction)
        if not universe_id:
            return await interaction.response.send_message("❌ Could not find Universe ID.", ephemeral=True)

        game = await db.get_game(universe_id)
        if not game:
            return await interaction.response.send_message("❌ Game not found in database.", ephemeral=True)

        p_channel = interaction.client.get_channel(PRIORITY_CHANNEL_ID)
        if not p_channel:
            return await interaction.response.send_message("⚠️ `PRIORITY_CHANNEL_ID` is not set in Bot-Hosting.", ephemeral=True)

        embed = interaction.message.embeds[0].copy()
        embed.color = 0x5865F2
        embed.add_field(name="🚀 Flagged Priority By", value=f"<@{interaction.user.id}>", inline=False)
        await p_channel.send(content=f"🚨 **Priority Lead Escalated by <@{interaction.user.id}>!**", embed=embed, view=PersistentClaimView())
        await interaction.response.send_message(f"🚀 Sent **{game['name']}** to <#{PRIORITY_CHANNEL_ID}>!", ephemeral=True)

class ClaimsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.check_expired_claims.start()

    def cog_unload(self):
        self.check_expired_claims.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is not None:
            return

        active_claim = await db.get_active_claim_for_user(message.author.id)
        if not active_claim:
            return

        id_match = ID_REGEX.search(message.content)
        has_image = any(
            (att.content_type and att.content_type.startswith("image/"))
            or (att.filename and att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")))
            for att in message.attachments
        )

        if not id_match or not has_image:
            missing = []
            if not id_match:
                missing.append("the owner's **numeric Discord User ID** (17–20 digits)")
            if not has_image:
                missing.append("a **screenshot image attachment**")
            return await message.reply(f"⚠️ Incomplete proof for **{active_claim['name']}**. Please send {' and '.join(missing)} in a single message.")

        owner_discord_id = id_match.group(1)
        sp_reward = active_claim["sp_value"]
        await db.verify_claim(active_claim["universe_id"], message.author.id, sp_reward)

        await message.reply(
            f"✅ **Proof Verified for {active_claim['name']}!**\n"
            f"• **Owner Discord ID:** `{owner_discord_id}`\n"
            f"• **Reward:** `+{sp_reward} SP` credited to your Scout profile!"
        )

        channel = self.bot.get_channel(active_claim["channel_id"])
        if channel and active_claim.get("message_id"):
            try:
                msg = await channel.fetch_message(active_claim["message_id"])
                embed = msg.embeds[0]
                embed.color = 0x9B59B6
                embed.add_field(name="✅ Verified Scout", value=f"<@{message.author.id}> (Owner ID: `{owner_discord_id}`)", inline=False)
                verified_view = discord.ui.View()
                verified_view.add_item(discord.ui.Button(label="Verified", style=discord.ButtonStyle.primary, disabled=True))
                await msg.edit(embed=embed, view=verified_view)
            except Exception:
                pass

        if active_claim.get("thread_id"):
            thread = self.bot.get_channel(active_claim["thread_id"])
            if thread is None:
                thread = getattr(self.bot, "get_thread", lambda _id: None)(active_claim["thread_id"])
            if thread:
                await thread.send(f"✅ Proof verified by <@{message.author.id}>! Owner Discord ID: `{owner_discord_id}` (+{sp_reward} SP).")

    @tasks.loop(minutes=2)
    async def check_expired_claims(self):
        expired = await db.get_expired_claims()
        for game in expired:
            await db.reset_expired_claim(game["universe_id"])
            channel = self.bot.get_channel(game["channel_id"])
            if channel and game.get("message_id"):
                try:
                    msg = await channel.fetch_message(game["message_id"])
                    embed = msg.embeds[0]
                    embed.color = 0x2ECC71
                    await msg.edit(embed=embed, view=PersistentClaimView())
                except Exception:
                    pass

            if game.get("thread_id"):
                thread = self.bot.get_channel(game["thread_id"])
                if thread is None:
                    thread = getattr(self.bot, "get_thread", lambda _id: None)(game["thread_id"])
                if thread:
                    await thread.send(f"⏰ <@{game['claimed_by']}>'s 2-hour claim expired! **{game['name']}** is back up for grabs.")

    @check_expired_claims.before_loop
    async def before_expired_check(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="scout", description="View your Scout Points, verified claims, and approved GCs")
    @app_commands.describe(user="Optional scout to inspect")
    async def scout_profile(self, interaction: discord.Interaction, user: discord.Member | None = None):
        target = user or interaction.user
        profile = await db.get_scout_profile(target.id)
        embed = discord.Embed(title=f"🕵️ Scout Profile — {target.display_name}", color=0x5865F2)
        embed.add_field(name="⭐ Scout Points (SP)", value=f"**{profile['points']} SP**", inline=True)
        embed.add_field(name="✅ Verified Claims", value=str(profile["verified_claims"]), inline=True)
        embed.add_field(name="🤝 Approved GCs", value=str(profile["approved_gcs"]), inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="setmain", description="Link this alt account to your main Discord account so SP goes to your main")
    @app_commands.describe(main_account_id="Your main Discord User ID")
    async def set_main(self, interaction: discord.Interaction, main_account_id: str):
        if not main_account_id.isdigit() or not 17 <= len(main_account_id) <= 20:
            return await interaction.response.send_message(
                "❌ Please provide a valid 17–20 digit Discord User ID.", ephemeral=True
            )
        if int(main_account_id) == interaction.user.id:
            return await interaction.response.send_message("❌ You cannot link an account to itself.", ephemeral=True)
        linked = await db.set_main_account(interaction.user.id, int(main_account_id))
        if not linked:
            return await interaction.response.send_message("❌ That link would create a circular account chain.", ephemeral=True)
        await interaction.response.send_message(
            f"🔗 Linked! All Scout Points you earn on this account will now credit <@{main_account_id}>.",
            ephemeral=True
        )


async def setup(bot: commands.Bot):
    bot.add_view(PersistentClaimView())
    await bot.add_cog(ClaimsCog(bot))
