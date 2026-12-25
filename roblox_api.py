import re
import urllib.parse
import aiohttp

DISCORD_REGEX = re.compile(r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.com/invite)/([a-zA-Z0-9-]+)", re.IGNORECASE)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

def extract_discord_invite(text: str | None) -> str | None:
    if not text:
        return None
    match = DISCORD_REGEX.search(text)
    return "https://discord.gg" + match.group(1) if match else None

async def get_game_social_discord(session: aiohttp.ClientSession, universe_id: int) -> str | None:
    url = "https://games." + f"https://roblox.com{universe_id}/social-links/list"
    async with session.get(url, headers=HEADERS) as resp:
        if resp.status == 200:
            data = await resp.json()
            for link in data.get("data", []):
                invite = extract_discord_invite(link.get("url"))
                if invite:
                    return invite
    return None

async def deep_find_discord(session: aiohttp.ClientSession, game: dict) -> str | None:
    universe_id = game["id"]
    creator = game.get("creator", {})
    creator_id = creator.get("id")
    creator_type = creator.get("type")

    # 1. Check direct game social links
    invite = await get_game_social_discord(session, universe_id)
    if invite:
        return invite

    # 2. Check game description
    invite = extract_discord_invite(game.get("description"))
    if invite:
        return invite

    if not creator_id:
        return None

    # 3. If Group-owned, check Group description, shout, and other group games
    if creator_type == "Group":
        group_url = "https://groups." + f"https://roblox.com{creator_id}"
        async with session.get(group_url, headers=HEADERS) as resp:
            if resp.status == 200:
                g_data = await resp.json()
                invite = extract_discord_invite(g_data.get("description")) or extract_discord_invite((g_data.get("shout") or {}).get("body"))
                if invite:
                    return invite

        other_games_url = "https://games." + f"https://roblox.com{creator_id}/games?accessFilter=Public&limit=10"
        async with session.get(other_games_url, headers=HEADERS) as resp:
            if resp.status == 200:
                og_data = await resp.json()
                for og in og_data.get("data", []):
                    if og["id"] != universe_id:
                        invite = await get_game_social_discord(session, og["id"]) or extract_discord_invite(og.get("description"))
                        if invite:
                            return invite

    # 4. If User-owned, check their other public games
    elif creator_type == "User":
        user_games_url = "https://games." + f"https://roblox.com{creator_id}/games?accessFilter=Public&limit=10"
        async with session.get(user_games_url, headers=HEADERS) as resp:
            if resp.status == 200:
                ug_data = await resp.json()
                for ug in ug_data.get("data", []):
                    if ug["id"] != universe_id:
                        invite = await get_game_social_discord(session, ug["id"]) or extract_discord_invite(ug.get("description"))
                        if invite:
                            return invite

    return None

async def search_games_by_keyword(session: aiohttp.ClientSession, keyword: str) -> list[int]:
    encoded_kw = urllib.parse.quote(keyword)
    url = "https://apis." + f"https://roblox.com{encoded_kw}&pageType=all"
    universe_ids = []
    async with session.get(url, headers=HEADERS) as resp:
        if resp.status == 200:
            data = await resp.json()
            for group in data.get("searchResults", []):
                if group.get("contentGroupType") == "Game":
                    for item in group.get("contents", []):
                        uid = item.get("universeId")
                        if uid:
                            universe_ids.append(uid)
        else:
            print(f"[Roblox Search Warning] Status {resp.status} for keyword '{keyword}'")
    return list(set(universe_ids))

async def resolve_universe_id(session: aiohttp.ClientSession, query: str) -> int | None:
    match = re.search(r"/games/(\d+)", query)
    if match:
        place_id = int(match.group(1))
        url = "https://apis." + f"https://roblox.com{place_id}/universe"
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                return data.get("universeId")

    digits = re.search(r"\b(\d+)\b", query)
    if not digits:
        return None

    num = int(digits.group(1))
    url = "https://apis." + f"https://roblox.com{num}/universe"
    async with session.get(url, headers=HEADERS) as resp:
        if resp.status == 200:
            data = await resp.json()
            if data.get("universeId"):
                return data["universeId"]

    return num

async def fetch_batch_game_details(session: aiohttp.ClientSession, universe_ids: list[int]) -> list[dict]:
    if not universe_ids:
        return []
    results = []
    for i in range(0, len(universe_ids), 50):
        chunk = ",".join(map(str, universe_ids[i:i+50]))
        url = "https://games." + f"https://roblox.com{chunk}"
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                results.extend(data.get("data", []))
    return results

async def fetch_batch_votes(session: aiohttp.ClientSession, universe_ids: list[int]) -> dict[int, float]:
    ratios = {}
    if not universe_ids:
        return ratios
    for i in range(0, len(universe_ids), 50):
        chunk = ",".join(map(str, universe_ids[i:i+50]))
        url = "https://games." + f"https://roblox.com{chunk}"
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                for item in data.get("data", []):
                    up = item.get("upVotes", 0)
                    down = item.get("downVotes", 0)
                    total = up + down
                    ratios[item["id"]] = round((up / total) * 100, 1) if total > 0 else 0.0
    return ratios
