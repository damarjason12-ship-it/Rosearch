import os
import re
import discord
from discord import app_commands
from discord.ext import commands
import database as db

GC_REVIEW_CHANNEL_ID = int(os.getenv("GC_REVIEW_CHANNEL_ID", "0"))
GC_APPROVAL_BONUS_SP = 100

class PersistentGCReviewView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    def _extract_request_id(self, interaction: discord.Interaction) -> int | None:
        if not interaction.message or not interaction.message.embeds:
            return None
        footer = interaction.message.embeds[0].footer.text or ""
        match = re.search(r"GC Request #(\d+)", footer)
        return int(match.group(1)) if match else None

    @discord.ui.button(label="✅ Approve GC (+100 SP)", style=discord.ButtonStyle.green, custom_id="rosearch:gc_approve")
    async def approve_gc(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("❌ Only admins/staff can review GC requests.", ephemeral=True)

        req_id = self._extract_request_id(interaction)
        if not req_id:
            return await interaction.response.send_message("❌ Request ID missing.", ephemeral=True)

        req = await db.get_gc_request(req_id)
        if not req or req["status"] != "pending":
            return await interaction.response.send_message("⚠️ This GC request has already been reviewed.", ephemeral=True)

        await db.resolve_gc_request(req_id, "approved", interaction.user.id, bonus_sp=GC_APPROVAL_BONUS_SP)

        embed = interaction.message.embeds[0]
        embed.color = 0x2ECC71
        embed.add_field(name="✅ Decision", value=f"Approved by <@{interaction.user.id}> (+{GC_APPROVAL_BONUS_SP} SP)", inline=False)

        disabled_view = discord.ui.View()
        disabled_view.add_item(discord.ui.Button(label="✅ Approved", style=discord.ButtonStyle.success, disabled=True))
        await interaction.message.edit(embed=embed, view=disabled_view)

        # Notify scout via DM
        scout = interaction.client.get_user(req["scout_id"])
        if scout:
            try:
                await scout.send(f"🎉 Your **GC Request #{req_id}** (`{req['game_link']}`) was **APPROVED**! `+{GC_APPROVAL_BONUS_SP} SP` has been added to your Scout profile.")
            except discord.Forbidden:
                pass

        await interaction.response.send_message(f"✅ Approved GC Request #{req_id} and awarded +{GC_APPROVAL_BONUS_SP} SP.", ephemeral=True)

    @discord.ui.button(label="❌ Deny", style=discord.ButtonStyle.red, custom_id="rosearch:gc_deny")
    async def deny_gc(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not interaction.user.guild_permissions.manage_guild:
            return await interaction.response.send_message("❌ Only admins/staff can review GC requests.", ephemeral=True)

        req_id = self._extract_request_id(interaction)
        if not req_id:
            return await interaction.response.send_message("❌ Request ID missing.", ephemeral=True)

        req = await db.get_gc_request(req_id)
        if not req or req["status"] != "pending":
            return await interaction.response.send_message("⚠️ This GC request has already been reviewed.", ephemeral=True)

        await db.resolve_gc_request(req_id, "denied", interaction.user.id)

        embed = interaction.message.embeds[0]
        embed.color = 0xE74C3C
        embed.add_field(name="❌ Decision", value=f"Denied by <@{interaction.user.id}>", inline=False)

        disabled_view = discord.ui.View()
        disabled_view.add_item(discord.ui.Button(label="❌ Denied", style=discord.ButtonStyle.danger, disabled=True))
        await interaction.message.edit(embed=embed, view=disabled_view)

        scout = interaction.client.get_user(req["scout_id"])
        if scout:
            try:
                await scout.send(f"❌ Your **GC Request #{req_id}** (`{req['game_link']}`) was **DENIED** by staff.")
            except discord.Forbidden:
                pass

        await interaction.response.send_message(f"❌ Denied GC Request #{req_id}.", ephemeral=True)

class DealsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="gcrequest", description="Submit a game owner group chat deal for acquisition approval")
    @app_commands.describe(
        game_link="Full Roblox game link",
        owner_discord_id="The game owner's numeric Discord ID",
        asking_price="Owner's asking price (e.g., 150k Robux / $500 / Negotiable)",
        notes="Revenue, CCU stability, or extra context for admins"
    )
    async def gc_request(
        self,
        interaction: discord.Interaction,
        game_link: str,
        owner_discord_id: str,
        asking_price: str,
        notes: str = "None"
    ):
        if not owner_discord_id.isdigit():
            return await interaction.response.send_message("❌ `owner_discord_id` must be a numeric Discord User ID.", ephemeral=True)

        review_channel = self.bot.get_channel(GC_REVIEW_CHANNEL_ID)
        if not review_channel:
            return await interaction.response.send_message("⚠️ `GC_REVIEW_CHANNEL_ID` is not configured yet. Ask an admin to set it.", ephemeral=True)

        req_id = await db.create_gc_request(
            scout_id=interaction.user.id,
            game_link=game_link,
            owner_discord_id=owner_discord_id,
            asking_price=asking_price,
            notes=notes
        )

        embed = discord.Embed(
            title="🤝 New Group Chat Acquisition Request",
            url=game_link if game_link.startswith("http") else None,
            color=0xF39C12
        )
        embed.add_field(name="🕵️ Scout", value=f"<@{interaction.user.id}> (`{interaction.user.id}`)", inline=True)
        embed.add_field(name="👑 Owner ID", value=f"`{owner_discord_id}`", inline=True)
        embed.add_field(name="💰 Asking Price", value=asking_price, inline=True)
        embed.add_field(name="🎮 Game Link", value=game_link, inline=False)
        embed.add_field(name="📝 Notes", value=notes, inline=False)
        embed.set_footer(text=f"GC Request #{req_id}")

        await review_channel.send(embed=embed, view=PersistentGCReviewView())
        await interaction.response.send_message(
            f"✅ Submitted **GC Request #{req_id}** to staff! You'll get a DM and **+{GC_APPROVAL_BONUS_SP} SP** once approved.",
            ephemeral=True
        )

    @app_commands.command(name="leaderboard", description="View the top RoSearch scouts ranked by Scout Points")
    async def leaderboard(self, interaction: discord.Interaction):
        top_scouts = await db.get_leaderboard(limit=10)
        if not top_scouts:
            return await interaction.response.send_message("📉 No scouts on the leaderboard yet!", ephemeral=True)

        lines = []
        medals = ["🥇", "🥈", "🥉"]
        for idx, s in enumerate(top_scouts, start=1):
            prefix = medals[idx - 1] if idx <= 3 else f"**#{idx}**"
            lines.append(
                f"{prefix} <@{s['discord_id']}> — **{s['points']:,} SP** "
                f"(`{s['verified_claims']}` claims • `{s['approved_gcs']}` GCs)"
            )

        embed = discord.Embed(
            title="🏆 RoSearch Scout Leaderboard",
            description="\n".join(lines),
            color=0xF1C40F
        )
        await interaction.response.send_message(embed=embed)

async def setup(bot: commands.Bot):
    bot.add_view(PersistentGCReviewView())
    await bot.add_cog(DealsCog(bot))
