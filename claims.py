import re
import discord
from discord import app_commands
from discord.ext import commands, tasks
import database as db
from config import PRIORITY_CHANNEL_ID

OWNER_ID_PATTERN = re.compile(r"\b(\d{17,20})\b")

class PersistentClaimView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @staticmethod
    def universe_id_from_message(message: discord.Message) -> int | None:
        if not message.embeds:
            return None
        text = message.embeds[0].description or ""
        match = re.search(r"Universe ID:\s*\**(\d+)", text)
        return int(match.group(1)) if match else None

    @discord.ui.button(label="Claim", style=discord.ButtonStyle.success, custom_id="rosearch:claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = self.universe_id_from_message(interaction.message)
        if not uid:
            return await interaction.response.send_message("I couldn't identify this game. Please contact staff.", ephemeral=True)
        game = await db.get_game(uid)
        if not game:
            return await interaction.response.send_message("This game is no longer in the database.", ephemeral=True)
        if game["status"] == "verified":
            return await interaction.response.send_message("This lead has already been verified.", ephemeral=True)
        if game["status"] == "claimed" and (game.get("claim_expires_at") or 0) > __import__("time").time():
            return await interaction.response.send_message(f"Already claimed by <@{game['claimed_by']}>.", ephemeral=True)
        active = await db.get_active_claim_for_user(interaction.user.id)
        if active:
            return await interaction.response.send_message(f"You already have an active claim for **{active['name']}**.", ephemeral=True)
        expiry = await db.claim_game(uid, interaction.user.id)
        if not expiry:
            return await interaction.response.send_message("Someone else claimed this lead first. Refresh and try another.", ephemeral=True)
        try:
            await interaction.user.send(
                f"You claimed **{game['name']}**. You have 2 hours to reply here with the owner's numeric Discord ID (17–20 digits) and a screenshot image proving outreach."
            )
        except discord.Forbidden:
            # Keep the claim active; user can still submit proof by DM if they open DMs.
            pass
        await interaction.response.send_message(f"Claimed **{game['name']}**. Check your DMs and submit proof within 2 hours.", ephemeral=True)
        if game.get("thread_id"):
            thread = interaction.client.get_channel(game["thread_id"])
            if thread:
                await thread.send(f"🔒 <@{interaction.user.id}> claimed this lead until <t:{expiry}:R>.")

    @discord.ui.button(label="Priority", style=discord.ButtonStyle.primary, custom_id="rosearch:priority")
    async def priority(self, interaction: discord.Interaction, button: discord.ui.Button):
        uid = self.universe_id_from_message(interaction.message)
        game = await db.get_game(uid) if uid else None
        channel = interaction.client.get_channel(PRIORITY_CHANNEL_ID) if PRIORITY_CHANNEL_ID else None
        if not game:
            return await interaction.response.send_message("Game not found.", ephemeral=True)
        if not channel:
            return await interaction.response.send_message("Priority channel is not configured or unavailable.", ephemeral=True)
        embed = interaction.message.embeds[0].copy()
        embed.color = discord.Color.blurple()
        await channel.send(content=f"🚨 Priority lead flagged by {interaction.user.mention}", embed=embed, view=PersistentClaimView())
        await interaction.response.send_message("Priority lead posted.", ephemeral=True)

class ClaimsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.expiry_loop.start()

    def cog_unload(self):
        self.expiry_loop.cancel()

    @tasks.loop(minutes=2)
    async def expiry_loop(self):
        for game in await db.get_expired_claims():
            await db.reset_expired_claim(game["universe_id"])
            channel = self.bot.get_channel(game.get("channel_id") or 0)
            if channel and game.get("message_id"):
                try:
                    msg = await channel.fetch_message(game["message_id"])
                    await msg.edit(view=PersistentClaimView())
                except (discord.HTTPException, AttributeError):
                    pass
            thread = self.bot.get_channel(game.get("thread_id") or 0)
            if thread:
                await thread.send(f"⏰ Claim expired. **{game['name']}** is available again.")

    @expiry_loop.before_loop
    async def before_expiry_loop(self):
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is not None:
            return
        active = await db.get_active_claim_for_user(message.author.id)
        if not active:
            return
        match = OWNER_ID_PATTERN.search(message.content)
        image_attached = any((a.content_type or "").startswith("image/") for a in message.attachments)
        if not match or not image_attached:
            await message.reply("Please send both the owner's 17–20 digit Discord ID and a screenshot image in the same DM.")
            return
        ok = await db.verify_claim(active["universe_id"], message.author.id, active["sp_value"])
        if not ok:
            return await message.reply("I couldn't verify that claim. It may have expired or already been processed.")
        await message.reply(f"✅ Proof recorded for **{active['name']}**. You earned **{active['sp_value']} SP**.")
        channel = self.bot.get_channel(active.get("channel_id") or 0)
        if channel and active.get("message_id"):
            try:
                msg = await channel.fetch_message(active["message_id"])
                embed = msg.embeds[0]
                embed.color = discord.Color.purple()
                embed.add_field(name="Verified Scout", value=message.author.mention, inline=False)
                view = discord.ui.View()
                view.add_item(discord.ui.Button(label="Verified", style=discord.ButtonStyle.secondary, disabled=True))
                await msg.edit(embed=embed, view=view)
            except (discord.HTTPException, IndexError):
                pass

    @app_commands.command(name="scout", description="View a scout's points and verified activity")
    async def scout(self, interaction: discord.Interaction, user: discord.Member | None = None):
        target = user or interaction.user
        profile = await db.get_scout_profile(target.id)
        embed = discord.Embed(title=f"Scout Profile — {target.display_name}", color=discord.Color.blurple())
        embed.add_field(name="Scout Points", value=f"{profile['points']} SP")
        embed.add_field(name="Verified Claims", value=str(profile["verified_claims"]))
        embed.add_field(name="Approved Deals", value=str(profile["approved_gcs"]))
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="setmain", description="Link this account to your main Discord account")
    @app_commands.describe(main_account_id="Numeric Discord user ID of your main account")
    async def setmain(self, interaction: discord.Interaction, main_account_id: str):
        if not main_account_id.isdigit() or not (17 <= len(main_account_id) <= 20):
            return await interaction.response.send_message("Enter a valid 17–20 digit Discord user ID.", ephemeral=True)
        if int(main_account_id) == interaction.user.id:
            return await interaction.response.send_message("That is already your current account.", ephemeral=True)
        await db.set_main_account(interaction.user.id, int(main_account_id))
        await interaction.response.send_message("Your scout points will be credited to the linked main account.", ephemeral=True)

async def setup(bot: commands.Bot):
    bot.add_view(PersistentClaimView())
    await bot.add_cog(ClaimsCog(bot))
