import os
import re
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
import database as db
import roblox_api as rbx
from claims import PersistentClaimView

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

SYSTEM_PROMPT = (
    "You are RoSearch AI, a Roblox game acquisition and scouting assistant for a game-buying studio. "
    "Help scouts evaluate Roblox games (CCU, visits, like ratio, genre saturation, monetization potential), "
    "estimate fair buyout/acquisition ranges, and write short, human, non-spammy DM outreach scripts to game owners. "
    "Keep answers concise, practical, and under 1,500 characters."
)

class AssistantCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def ask_gemini(self, prompt: str) -> str:
        if not GEMINI_API_KEY:
            return "⚠️ `GEMINI_API_KEY` is not set in your Bot-Hosting environment variables yet."

        url = f"https://googleapis.com{GEMINI_API_KEY}"
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": prompt}]}]
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload) as resp:
                if resp.status != 200:
                    err = await resp.text()
                    return f"⚠️ AI request failed (`{resp.status}`): {err[:200]}"
                data = await resp.json()
                try:
                    return data["candidates"][0]["content"]["parts"][0]["text"]
                except (KeyError, IndexError):
                    return "⚠️ Received an empty response from the AI."

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not self.bot.user:
            return

        # Trigger when @RoSearch is mentioned in a server channel or thread
        if self.bot.user in message.mentions:
            clean_prompt = re.sub(rf"<@!?{self.bot.user.id}>", "", message.content).strip()
            if not clean_prompt:
                return await message.reply("👋 Mention me with a question! Example: `@RoSearch write a short outreach DM for an anime simulator owner` or `@RoSearch evaluate 250 CCU with 82% likes`.")

            # Include thread/embed context if replying inside a game outreach thread
            context_note = ""
            if isinstance(message.channel, discord.Thread):
                context_note = f"\n[Context: The scout is currently inside the thread '{message.channel.name}'.]"

            async with message.channel.typing():
                reply_text = await self.ask_gemini(clean_prompt + context_note)
                for chunk in [reply_text[i:i+1900] for i in range(0, len(reply_text), 1900)]:
                    await message.reply(chunk)

    @app_commands.command(name="scan", description="Scan a specific Roblox game link, Place ID, or Universe ID on demand")
    @app_commands.describe(game="Roblox game link, Place ID, or Universe ID")
    async def manual_scan(self, interaction: discord.Interaction, game: str):
        await interaction.response.defer()

        async with aiohttp.ClientSession() as session:
            universe_id = await rbx.resolve_universe_id(session, game)
            if not universe_id:
                return await interaction.followup.send("❌ Could not find a valid Roblox game from that link or ID.")

            details = await rbx.fetch_batch_game_details(session, [universe_id])
            if not details:
                return await interaction.followup.send(f"❌ No game details returned for Universe ID `{universe_id}`.")

            g = details[0]
            votes = await rbx.fetch_batch_votes(session, [universe_id])
            ratio = votes.get(universe_id, 0.0)
            ccu = g.get("playing", 0)
            visits = g.get("visits", 0)
            place_id = g.get("rootPlaceId")
            creator = g.get("creator", {})
            discord_invite = await rbx.deep_find_discord(session, g)

            sp_value = 20 if ccu >= 500 else 10
            game_url = "https://www." + f"https://roblox.com{place_id}"

            already_tracked = await db.game_exists(universe_id)
            existing_game = await db.get_game(universe_id) if already_tracked else None

            embed = discord.Embed(
                title=f"🔎 Manual Scan | {g.get('name', 'Unknown')}",
                url=game_url,
                color=0x5865F2
            )
            embed.add_field(name="🟢 CCU", value=f"{ccu:,}", inline=True)
            embed.add_field(name="👁️ Visits", value=f"{visits:,}", inline=True)
            embed.add_field(name="👍 Like Ratio", value=f"{ratio}%", inline=True)
            embed.add_field(name="👤 Creator", value=f"{creator.get('name', 'Unknown')} ({creator.get('type', 'User')})", inline=True)
            embed.add_field(name="💬 Discord", value=discord_invite or "None found", inline=True)
            embed.add_field(name="⭐ Reward", value=f"{sp_value} SP", inline=True)
            embed.set_footer(text=f"Universe ID: {universe_id} • Place ID: {place_id}")

            if already_tracked and existing_game:
                status_text = existing_game["status"].upper()
                embed.add_field(name="📌 Tracker Status", value=f"Already in database (**{status_text}**)", inline=False)
                return await interaction.followup.send(embed=embed)

            sent_msg = await interaction.followup.send(embed=embed, view=PersistentClaimView(), wait=True)
            thread_id = None
            try:
                thread = await sent_msg.create_thread(name=f"{g.get('name', 'Game')[:80]} — Outreach", auto_archive_duration=1440)
                thread_id = thread.id
                await thread.send("🧵 **Outreach Thread Opened!** Click **🎯 Claim Game** above to lock this lead for 2 hours and submit DM proof.")
            except Exception:
                pass

            game_record = {
                "universe_id": universe_id,
                "place_id": place_id,
                "name": g.get("name", "Unknown"),
                "creator_id": creator.get("id", 0),
                "creator_type": creator.get("type", "User"),
                "creator_name": creator.get("name", "Unknown"),
                "discord_invite": discord_invite or "None found",
                "playing": ccu,
                "visits": visits,
                "channel_id": interaction.channel_id,
                "message_id": sent_msg.id,
                "thread_id": thread_id
            }
            await db.save_new_game(game_record, sp_value=sp_value)

async def setup(bot: commands.Bot):
    await bot.add_cog(AssistantCog(bot))
