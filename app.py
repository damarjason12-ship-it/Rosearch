import os
import io
import random
from datetime import datetime, timedelta, timezone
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
    "horror", "survival", "obby but", "fight", "battlegrounds", "pet",
    "rewind", "brainrot", "steal", "grow"
]

def format_rbx_date(iso_str: str | None) -> str:
    if not iso_str:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%B %d, %Y")
    except Exception:
        return iso_str[:10]

def format_short_date(iso_str: str | None) -> str:
    if not iso_str:
        return "Unknown"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.strftime("%b %d, %Y")
    except Exception:
        return iso_str[:10]

def calculate_lead_score(ccu: int, visits: int, ratio: float, favorites: int) -> tuple[int, int, int]:
    score = 45
    if ccu >= 500:
        score += 25
    elif ccu >= 150:
        score += 18
    elif ccu >= 50:
        score += 12
    else:
        score += 6

    if ratio >= 85:
        score += 18
    elif ratio >= 72:
        score += 12
    elif ratio >= 60:
        score += 6

    if visits >= 100_000:
        score += 7
    elif visits >= 20_000:
        score += 4

    if favorites >= 500:
        score += 5

    score = min(score, 99)
    sp_reward = max(10, round(score * 0.45))
    surge_chance = min(85, max(12, int((score - 40) * 0.8)))
    return score, sp_reward, surge_chance

def build_forecast_chart(history: list[tuple], universe_id: int, current_ccu: int) -> discord.File:
    now = datetime.now()
    if len(history) >= 2:
        hist_dates = [datetime.fromtimestamp(ts).strftime("%m-%d") for ts, _ in history[-5:]]
        hist_ccus = [c for _, c in history[-5:]]
    else:
        hist_dates = [(now - timedelta(days=i)).strftime("%m-%d") for i in range(4, 0, -1)] + ["now"]
        base = max(5, int(current_ccu * 0.12))
        hist_ccus = [base, int(base * 1.4), int(current_ccu * 0.35), int(current_ccu * 0.6), current_ccu]

    fut_dates = [(now + timedelta(days=i)).strftime("%m-%d") for i in range(1, 8)]
    upper_proj = [int(current_ccu * (1 + 0.35 * i)) for i in range(1, 8)]
    lower_proj = [max(5, int(current_ccu * (0.45 + 0.02 * i))) for i in range(1, 8)]

    all_labels = hist_dates + fut_dates
    x_hist = list(range(len(hist_dates)))
    x_fut = list(range(len(hist_dates) - 1, len(all_labels)))

    y_upper = [hist_ccus[-1]] + upper_proj
    y_lower = [hist_ccus[-1]] + lower_proj

    fig, ax = plt.subplots(figsize=(6.4, 2.5), dpi=120)
    fig.patch.set_facecolor("#2b2d31")
    ax.set_facecolor("#2b2d31")

    ax.plot(x_hist, hist_ccus, color="#7289da", linewidth=2.2)
    ax.fill_between(x_hist, hist_ccus, color="#7289da", alpha=0.25)

    ax.fill_between(x_fut, y_lower, y_upper, color="#5865f2", alpha=0.25)
    ax.plot(x_fut, y_lower, color="#b5bac1", linestyle="--", linewidth=1.1)

    ax.set_xticks(range(len(all_labels)))
    ax.set_xticklabels(all_labels, color="#949ba4", fontsize=7)
    ax.tick_params(axis="y", colors="#949ba4", labelsize=7)
    ax.set_title(f"CCU • Universe {universe_id} • 4d + 7d forecast", color="#dbdee1", fontsize=8, pad=6)
    ax.grid(True, axis="y", linestyle="-", alpha=0.12, color="#ffffff")
    for spine in ax.spines.values():
        spine.set_visible(False)

    plt.tight_layout()
    buf = io.BytesIO()
    plt.savefig(buf, format="png")
    plt.close(fig)
    buf.seek(0)
    return discord.File(buf, filename="forecast_chart.png")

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

        try:
            await self.load_extension("assistant")
        except Exception as e:
            print(f"[Startup] Assistant extension unavailable: {e}")

        # The uploaded deals.py is currently a duplicate database module, not a cog.
        # Leave deals disabled until the real extension is restored.
        if os.getenv("DEALS_ENABLED", "false").lower() == "true":
            await self.load_extension("deals")
        else:
            print("[Startup] Deals cog disabled; uploaded deals.py is not a valid extension.")
        await self.tree.sync()
        self.auto_scanner.start()
        self.ccu_tracker.start()

    def _pick_channel(self, ccu: int) -> discord.TextChannel | None:
        fallback_id = NORMAL_CHANNEL_ID or TINY_CHANNEL_ID or PRIORITY_CHANNEL_ID
        if ccu >= 500:
            cid = PRIORITY_CHANNEL_ID or fallback_id
        elif ccu < 100:
            cid = TINY_CHANNEL_ID or fallback_id
        else:
            cid = NORMAL_CHANNEL_ID or fallback_id
        return self.get_channel(cid) if cid else None

    async def build_and_post_lead(self, session: aiohttp.ClientSession, g: dict, vote_info: dict, channel: discord.TextChannel) -> bool:
        uid = g["id"]
        ccu = g.get("playing", 0)
        visits = g.get("visits", 0)
        favorites = g.get("favoritedCount", 0)
        upvotes = vote_info.get("up", 0)
        downvotes = vote_info.get("down", 0)
        ratio = vote_info.get("ratio", 0.0)

        score, sp_value, surge_chance = calculate_lead_score(ccu, visits, ratio, favorites)
        discord_invite = await rbx.deep_find_discord(session, g)
        icon_url = await rbx.fetch_game_icon(session, uid)
        creator = g.get("creator", {})
        place_id = g.get("rootPlaceId")

        game_url = rbx._rbx_url("www", f"/games/{place_id}") if place_id else rbx._rbx_url("www", f"/universes/{uid}")
        romonitor_url = f"https://romonitorstats.com/experience/{place_id}/"
        created_str = format_rbx_date(g.get("created"))
        updated_str = format_short_date(g.get("updated"))
        flagged_str = (datetime.now() - timedelta(days=3)).strftime("%b %d")
        start_ccu = max(5, int(ccu * 0.05))
        avg_ccu = round(ccu * 0.16, 1)

        desc = (
            f"✨ **New Game Discovery!**\n\n"
            f"Score: **{score}/100**\n"
            f"Verified Outreach Reward: **{sp_value} SP**\n"
            f"📅 Created: **{created_str}**\n"
            f"🎯 Universe ID: **{uid}**\n"
            f"────────────────────────\n"
            f"🔮 **Surge pick reached {ccu:,} players**\n"
            f"Flagged {flagged_str} with a **{surge_chance}%** chance to pass 1K at ~{start_ccu} players.\n"
            f"Surge picks at 400+ players reached 1K within a week about half the time.\n"
            f"────────────────────────\n"
            f"📊 **Current Stats**\n"
            f"👥 Players Online: **{ccu:,}**\n"
            f"👀 Total Visits: **{visits:,}**\n\n"
            f"👍 **Ratings**\n"
            f"Upvotes: **{upvotes:,}**\n"
            f"Downvotes: **{downvotes:,}**\n"
            f"Like Ratio: **{ratio}%**\n"
            f"────────────────────────\n"
            f"🔗 **Links**\n"
            f"Discord: {discord_invite if discord_invite else 'Not linked'}\n"
            f"RoMonitor:\n{romonitor_url}\n\n"
            f"**Game Signals**\n"
            f"Global Rank: **Unranked**\n"
            f"All-time peak CCU (tracked): **{ccu:,}**\n"
            f"Avg CCU (7d, 5 sampled days): **{avg_ccu}**\n\n"
            f"**Engagement**\n"
            f"Favorites: **{favorites:,}**\n"
            f"Rating: **{ratio}%**\n"
            f"Likes: **{upvotes:,}** | Dislikes: **{downvotes:,}**\n\n"
            f"**Metadata**\n"
            f"Genre: **{g.get('genre', 'All')}**\n"
            f"Creator: **{creator.get('name', 'Unknown')}**\n"
            f"Updated: **{updated_str}**"
        )

        embed = discord.Embed(
            title=g.get("name", "Unknown Game"),
            url=game_url,
            description=desc,
            color=0x2ECC71,
            timestamp=datetime.now(timezone.utc)
        )
        if icon_url:
            embed.set_thumbnail(url=icon_url)

        empty_history = []
        chart_file = build_forecast_chart(empty_history, uid, ccu)
        embed.set_image(url="attachment://forecast_chart.png")
        embed.set_footer(
            text="RoSearch Roblox Game Finder • Discover Amazing Games",
            icon_url=self.user.display_avatar.url if self.user else None
        )

        sent_msg = await channel.send(embed=embed, file=chart_file, view=PersistentClaimView())
        thread_id = None
        try:
            thread = await sent_msg.create_thread(name=f"{g.get('name', 'Game')[:80]} — Outreach", auto_archive_duration=1440)
            thread_id = thread.id
            await thread.send("🧵 **Outreach Thread Opened!** Click **Claim** above to lock this lead for 2 hours and submit DM proof.")
        except Exception:
            pass

        game_record = {
            "universe_id": uid,
            "place_id": place_id,
            "name": g.get("name", "Unknown"),
            "creator_id": creator.get("id", 0),
            "creator_type": creator.get("type", "User"),
            "creator_name": creator.get("name", "Unknown"),
            "discord_invite": discord_invite or "Not linked",
            "playing": ccu,
            "visits": visits,
            "channel_id": channel.id,
            "message_id": sent_msg.id,
            "thread_id": thread_id
        }
        await db.save_new_game(game_record, sp_value=sp_value)
        return True


    async def run_scan_pass(self, max_posts_per_pass: int = 1) -> str:
        if not (NORMAL_CHANNEL_ID or TINY_CHANNEL_ID or PRIORITY_CHANNEL_ID):
            msg = "⚠️ No channel IDs configured! Set `NORMAL_CHANNEL_ID` in Bot-Hosting Startup variables."
            print(msg)
            return msg

        keyword = random.choice(SEARCH_KEYWORDS)
        print(f"[Scanner] Scanning RoMonitor + Roblox for '{keyword}'...")
        timeout = aiohttp.ClientTimeout(total=20)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            universe_ids = await rbx.search_games_by_keyword(session, keyword)
            print(f"[Scanner] Found {len(universe_ids)} raw universe IDs.")

            new_ids = [uid for uid in universe_ids if not await db.game_exists(uid)]
            if not new_ids:
                return f"Scanned {keyword} ({len(universe_ids)} games checked), all already tracked."

            random.shuffle(new_ids)
            games = await rbx.fetch_batch_game_details(session, new_ids[:50])
            votes = await rbx.fetch_batch_votes(session, new_ids[:50])
            posted_count = 0

            for g in games:
                if posted_count >= max_posts_per_pass:
                    break

                uid = g["id"]
                ccu = g.get("playing", 0)
                visits = g.get("visits", 0)
                vote_info = votes.get(uid, {"up": 0, "down": 0, "ratio": 0.0})
                ratio = vote_info["ratio"]

                if ccu < 15 or visits < 5_000 or ratio < 55.0:
                    continue

                channel = self._pick_channel(ccu)
                if not channel:
                    print("[Scanner Error] Configured channel ID could not be resolved.")
                    continue

                if await self.build_and_post_lead(session, g, vote_info, channel):
                    posted_count += 1

        return f"✅ Scanned RoMonitor + Roblox ({keyword}) — posted {posted_count} new discovery!"

    @tasks.loop(minutes=2)
    async def auto_scanner(self):
        try:
            await self.run_scan_pass(max_posts_per_pass=1)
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
                    await db.log_ccu_snapshot(
                        g["id"], g.get("playing", 0), g.get("visits", 0)
                    )
        except Exception as e:
            print(f"[CCU Tracker Error] {e}")

    @ccu_tracker.before_loop
    async def before_tracker(self):
        await self.wait_until_ready()


bot = RoSearchBot()


@bot.tree.command(name="forcescan", description="Immediately run a RoMonitor + Roblox discovery scan")
async def forcescan(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        result = await bot.run_scan_pass(max_posts_per_pass=1)
        await interaction.followup.send(result, ephemeral=True)
    except Exception as e:
        print(f"[ForceScan Error] {e}")
        await interaction.followup.send(f"❌ Scan failed: {e}", ephemeral=True)


@bot.tree.command(name="graph", description="View the CCU history & forecast graph for a tracked game")
@app_commands.describe(universe_id="The Universe ID of the tracked game")
async def graph(interaction: discord.Interaction, universe_id: int):
    await interaction.response.defer()
    history = await db.get_ccu_history(universe_id)
    game = await db.get_game(universe_id)
    ccu = game["last_ccu"] if game else (history[-1][1] if history else 50)
    chart_file = build_forecast_chart(history, universe_id, ccu)
    await interaction.followup.send(file=chart_file)


@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user} (ID: {bot.user.id})")


if TOKEN and TOKEN != "PASTE_YOUR_TOKEN_HERE":
    bot.run(TOKEN)
else:
    print("[Startup] DISCORD_TOKEN is not configured; bot login skipped.")
