import os
import io
import random
from datetime import datetime
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import database as db
import roblox_api as rbx
from claims import PersistentClaimView

TOKEN = os.getenv("DISCORD_TOKEN", "PASTE_YOUR_TOKEN_HERE")
NORMAL_CHANNEL_ID = int(os.getenv("NORMAL_CHANNEL_ID", "0"))
TINY_CHANNEL_ID = int(os.getenv("TINY_CHANNEL_ID", "0"))
PRIORITY_CHANNEL_ID = int(os.getenv("PRIORITY_CHANNEL_ID", "0"))

SEARCH_KEYWORDS = [
    "simulator", "tycoon", "obby", "rng", "anime", "tower defense",
    "horror", "survival", "obby but", "fight", "battlegrounds", "pet"
]

def build_ccu_chart(history: list[tuple], game_name: str) -> discord.File | None:
    if len(history) < 2:
        return None

    times = [datetime.fromtimestamp(ts).strftime("%H:%M") for ts, _ in history]
    ccus = [ccu for _, ccu in history]

    fig, ax = plt.subplots(figsize=(6, 2.6), dpi=120)
    fig.patch.set_facecolor("#1e1f22")
    ax.set_facecolor("#2b2d31")
    ax.plot(times, ccus, color="#2ecc71", linewidth=2.2, marker="o", markersize=3)
    ax.fill_between(times, ccus, color="#2ecc71", alpha=0.15)
    ax.set_title(f"{game_name} — CCU History", color="white", fontsize=10, pad=8)
    ax.tick_params(colors="#b5bac1", labelsize=8)
    ax.grid(True, linestyle="--", alpha=0.2, color="#ffffff")
    for spine in ax.spines.values():
        spine.set_visible(False)

    plt.xticks(rotation=30)
    plt.tight_layout()

    buf = io.BytesIO()
    plt.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return discord.File(buf, filename="ccu_chart.png")

class RoSearchBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await db.init_db()
        await db.init_gc_table()
        await self.load_extension("claims")
        await self.load_extension("deals")
        await self.load_extension("assistant")
        await self.tree.sync()
        self.auto_scanner.start()
        self.ccu_tracker.start()

    async def run_scan_pass(self) -> str:
        if not (NORMAL_CHANNEL_ID or TINY_CHANNEL_ID or PRIORITY_CHANNEL_ID):
            msg = "⚠️ No channel IDs configured! Set `NORMAL_CHANNEL_ID` in Bot-Hosting Startup variables."
            print(msg)
            return msg

        keyword = random.choice(SEARCH_KEYWORDS)
        print(f"[Scanner] Scanning keyword: '{keyword}'...")
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            universe_ids = await rbx.search_games_by_keyword(session, keyword)
            print(f"[Scanner] Found {len(universe_ids)} raw universe IDs.")
            new_ids = [uid for uid in universe_ids if not await db.game_exists(uid)]
            if not new_ids:
                return f"Scanned `{keyword}` ({len(universe_ids)} games found), all already tracked."

            games = await rbx.fetch_batch_game_details(session, new_ids)
            votes = await rbx.fetch_batch_votes(session, new_ids)
            posted_count = 0

            for g in games:
                uid = g["id"]
                ccu = g.get("playing", 0)
                visits = g.get("visits", 0)
                ratio = votes.get(uid, 0.0)

                if ccu < 15 or visits < 5_000 or ratio < 60.0:
                    continue

                discord_invite = await rbx.deep_find_discord(session, g)
                creator = g.get("creator", {})

                if ccu >= 500:
                    target_channel_id = PRIORITY_CHANNEL_ID or NORMAL_CHANNEL_ID
                    sp_value = 20
                    tier_label = "🏆 HIGH PRIORITY (2X SP)"
                    color = 0xF1C40F
                elif ccu < 100:
                    target_channel_id = TINY_CHANNEL_ID or NORMAL_CHANNEL_ID
                    sp_value = 10
                    tier_label = "🌱 TINY GAME"
                    color = 0x3498DB
                else:
                    target_channel_id = NORMAL_CHANNEL_ID
                    sp_value = 10
                    tier_label = "🎯 NEW LEAD"
                    color = 0x2ECC71

                place_id = g.get("rootPlaceId")
                game_url = rbx._rbx_url("www", f"/games/{place_id}")

                channel = self.get_channel(target_channel_id)
                if not channel:
                    print(f"[Scanner Error] Could not find Discord channel ID {target_channel_id}")
                    continue

                embed = discord.Embed(
                    title=f"{tier_label} | {g.get('name', 'Unknown')}",
                    url=game_url,
                    color=color
                )
                embed.add_field(name="🟢 CCU", value=f"{ccu:,}", inline=True)
                embed.add_field(name="👁️ Visits", value=f"{visits:,}", inline=True)
                embed.add_field(name="👍 Like Ratio", value=f"{ratio}%", inline=True)
                embed.add_field(name="👤 Creator", value=f"{creator.get('name', 'Unknown')} ({creator.get('type', 'User')})", inline=True)
                embed.add_field(name="💬 Discord", value=discord_invite or "None found", inline=True)
                embed.add_field(name="⭐ Reward", value=f"{sp_value} SP", inline=True)
                embed.set_footer(text=f"Universe ID: {uid} • Place ID: {place_id}")

                sent_msg = await channel.send(embed=embed, view=PersistentClaimView())
                thread_id = None
                try:
                    thread = await sent_msg.create_thread(name=f"{g.get('name', 'Game')[:80]} — Outreach", auto_archive_duration=1440)
                    thread_id = thread.id
                    await thread.send("🧵 **Outreach Thread Opened!** Click **🎯 Claim Game** above to lock this lead for 2 hours and submit DM proof.")
                except Exception:
                    pass

                game_record = {
                    "universe_id": uid,
                    "place_id": place_id,
                    "name": g.get("name", "Unknown"),
                    "creator_id": creator.get("id", 0),
                    "creator_type": creator.get("type", "User"),
                    "creator_name": creator.get("name", "Unknown"),
                    "discord_invite": discord_invite or "None found",
                    "playing": ccu,
                    "visits": visits,
                    "channel_id": target_channel_id,
                    "message_id": sent_msg.id,
                    "thread_id": thread_id
                }
                await db.save_new_game(game_record, sp_value=sp_value)
                posted_count += 1

            return f"✅ Scanned `{keyword}` — posted **{posted_count}** qualifying new games!"

    @tasks.loop(minutes=10)
    async def auto_scanner(self):
        try:
            await self.run_scan_pass()
        except Exception as e:
            print(f"[Scanner Error] {e}")

    @auto_scanner.before_loop
    async def before_scanner(self):
        await self.wait_until_ready()

    @tasks.loop(minutes=30)
    async def ccu_tracker(self):
        try:
            tracked_ids = await db.get_tracked_universes()
            if not tracked_ids:
                return
            async with aiohttp.ClientSession() as session:
                games = await rbx.fetch_batch_game_details(session, tracked_ids)
                for g in games:
                    await db.log_ccu_snapshot(g["id"], g.get("playing", 0), g.get("visits", 0))
        except Exception as e:
            print(f"[CCU Tracker Error] {e}")

    @ccu_tracker.before_loop
    async def before_tracker(self):
        await self.wait_until_ready()

bot = RoSearchBot()

@bot.tree.command(name="forcescan", description="Immediately run a discovery scan pass")
async def forcescan(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        result = await bot.run_scan_pass()
        await interaction.followup.send(result, ephemeral=True)
    except Exception as e:
        print(f"[ForceScan Error] {e}")
        await interaction.followup.send(f"❌ Scan failed: `{e}`", ephemeral=True)

@bot.tree.command(name="graph", description="View the CCU history graph for a tracked game")
@app_commands.describe(universe_id="The Universe ID of the tracked game")
async def graph(interaction: discord.Interaction, universe_id: int):
    await interaction.response.defer()
    history = await db.get_ccu_history(universe_id)
    chart_file = build_ccu_chart(history, f"Universe {universe_id}")
    if not chart_file:
        await interaction.followup.send("📉 Not enough CCU snapshots collected yet for this game (needs at least 2).")
        return
    await interaction.followup.send(file=chart_file)

@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user} (ID: {bot.user.id})")

bot.run(TOKEN)
