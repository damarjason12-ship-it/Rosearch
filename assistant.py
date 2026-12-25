import re
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands
from config import GEMINI_API_KEY, GEMINI_MODEL
import roblox_api as rbx

GAME_ID_RE = re.compile(r"(?:games/(\d+)|universe(?:Id)?[=/\s]+(\d+))", re.I)

async def ask_gemini(prompt: str) -> str:
    if not GEMINI_API_KEY:
        return "Gemini is not configured. Add GEMINI_API_KEY in your hosting variables."
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, params={"key": GEMINI_API_KEY}, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 700}
        }, timeout=aiohttp.ClientTimeout(total=35)) as response:
            data = await response.json(content_type=None)
            if response.status != 200:
                return f"Gemini request failed (HTTP {response.status}). Check the API key and model setting."
            try:
                return data["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, TypeError):
                return "Gemini returned an empty response."

class AssistantCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def inspect_game(self, interaction: discord.Interaction, game_id: int):
        await interaction.response.defer(thinking=True)
        async with aiohttp.ClientSession() as session:
            games = await rbx.fetch_batch_game_details(session, [game_id])
            if not games:
                return await interaction.followup.send("I couldn't find that Universe ID. Make sure you supplied a Roblox Universe ID.")
            game = games[0]
            votes = await rbx.fetch_batch_votes(session, [game_id])
        vote = votes.get(game_id, {"up": 0, "down": 0, "ratio": 0})
        prompt = (
            "You are RoSearch, a Roblox game scouting analyst. Evaluate this public game data. "
            "Do not claim certainty about ownership, revenue, or acquisition value. Give a concise scouting summary, "
            "strengths, risks, and outreach angle.\n\n"
            f"Name: {game.get('name')}\nDescription: {game.get('description', '')[:2500]}\n"
            f"Players: {game.get('playing', 0)}\nVisits: {game.get('visits', 0)}\n"
            f"Favorites: {game.get('favoritedCount', 0)}\nLike ratio: {vote['ratio']}%\n"
            f"Creator: {game.get('creator', {}).get('name', 'Unknown')}\n"
        )
        result = await ask_gemini(prompt)
        embed = discord.Embed(title=f"RoSearch Analysis: {game.get('name', 'Unknown')}", description=result[:4000], color=discord.Color.blurple())
        embed.url = f"https://www.roblox.com/games/{game.get('rootPlaceId', '')}"
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="scan", description="Analyze a Roblox game by game URL, Place ID, or Universe ID")
    async def scan(self, interaction: discord.Interaction, game: str):
        match = GAME_ID_RE.search(game)
        numeric = match.group(1) or match.group(2) if match else (game if game.isdigit() else None)
        if not numeric:
            return await interaction.response.send_message("Send a Roblox game URL or numeric Place/Universe ID.", ephemeral=True)
        game_id = int(numeric)
        # Resolve a Place ID to its Universe ID when needed.
        async with aiohttp.ClientSession() as session:
            details = await rbx.fetch_batch_game_details(session, [game_id])
            if not details:
                # The supplied ID may be a Place ID. Roblox game details supports placeIds on this endpoint.
                data = await rbx._json(session, "https://games.roblox.com/v1/games/multiget-place-details", params={"placeIds": game_id})
                place = data[0] if isinstance(data, list) and data else {}
                game_id = int(place.get("universeId") or 0)
        if not game_id:
            return await interaction.response.send_message("I couldn't resolve that Roblox ID.", ephemeral=True)
        await self.inspect_game(interaction, game_id)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or self.bot.user not in message.mentions:
            return
        text = message.content.replace(f"<@{self.bot.user.id}>", "").replace(f"<@!{self.bot.user.id}>", "").strip()
        if not text:
            return
        answer = await ask_gemini(
            "You are RoSearch, a helpful Roblox game scouting assistant. Answer clearly and distinguish verified facts from estimates.\n\n" + text
        )
        await message.reply(answer[:1900], mention_author=False)

async def setup(bot: commands.Bot):
    await bot.add_cog(AssistantCog(bot))
