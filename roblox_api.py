import re
import uuid
import urllib.parse
import aiohttp

DISCORD_REGEX = re.compile(r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord\.com/invite)/([a-zA-Z0-9-]+)", re.IGNORECASE)
ROMONITOR_PLACE_REGEX = re.compile(r"/experience/(\d+)", re.IGNORECASE)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/html"
}

def _rbx_url(subdomain: str, path: str) -> str:
    return f"https://{subdomain}.roblox.com{path}"

def extract_discord_invite(text: str | None) -> str | None:
    if not text:
        return None
    match = DISCORD_REGEX.search(text)
    return f"https://discord.gg{match.group(1)}" if match else None

async def get_game_social_discord(session: aiohttp.ClientSession, universe_id: int) -> str | None:
    url = _rbx_url("games", f"/v1/games/{universe_id}/social-links/list")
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

    invite = await get_game_social_discord(session, universe_id)
    if invite:
        return invite

    invite = extract_discord_invite(game.get("description"))
    if invite:
        return invite

    if not creator_id:
        return None

    if creator_type == "Group":
        group_url = _rbx_url("groups", f"/v1/groups/{creator_id}")
        async with session.get(group_url, headers=HEADERS) as resp:
            if resp.status == 200:
                g_data = await resp.json()
                invite = extract_discord_invite(g_data.get("description")) or extract_discord_invite((g_data.get("shout") or {}).get("body"))
                if invite:
                    return invite

        other_games_url = _rbx_url("games", f"/v2/groups/{creator_id}/games?accessFilter=Public&limit=10")
        async with session.get(other_games_url, headers=HEADERS) as resp:
            if resp.status == 200:
                og_data = await resp.json()
                for og in og_data.get("data", []):
                    if og["id"] != universe_id:
                        invite = await get_game_social_discord(session, og["id"]) or extract_discord_invite(og.get("description"))
                        if invite:
                            return invite

    elif creator_type == "User":
        user_games_url = _rbx_url("games", f"/v2/users/{creator_id}/games?accessFilter=Public&limit=10")
        async with session.get(user_games_url, headers=HEADERS) as resp:
            if resp.status == 200:
                ug_data = await resp.json()
                for ug in ug_data.get("data", []):
                    if ug["id"] != universe_id:
                        invite = await get_game_social_discord(session, ug["id"]) or extract_discord_invite(ug.get("description"))
                        if invite:
                            return invite

    return None

async def fetch_romonitor_universes(session: aiohttp.ClientSession) -> list[int]:
    """Scrapes trending/rising Place IDs from RoMonitor Stats and converts them to Universe IDs."""
    place_ids = set()
    pages = [
        "https://romonitorstats.com",
        "https://romonitorstats.com",
        "https://romonitorstats.com"
    ]
    for page in pages:
        try:
            async with session.get(page, headers=HEADERS) as resp:
                if resp.status == 200:
                    html = await resp.text()
                    for m in ROMONITOR_PLACE_REGEX.finditer(html):
                        place_ids.add(int(m.group(1)))
        except Exception:
            continue

    universe_ids = []
    for pid in list(place_ids)[:25]:
        url = _rbx_url("apis", f"/universes/v1/places/{pid}/universe")
        try:
            async with session.get(url, headers=HEADERS) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("universeId"):
                        universe_ids.append(data["universeId"])
        except Exception:
            continue
    return list(set(universe_ids))

async def search_games_by_keyword(session: aiohttp.ClientSession, keyword: str) -> list[int]:
    encoded_kw = urllib.parse.quote(keyword)
    session_id = str(uuid.uuid4())
    universe_ids = []

    # 1. RoMonitor Stats rising/chart experiences
    rm_ids = await fetch_romonitor_universes(session)
    universe_ids.extend(rm_ids)

    # 2. Roblox Omni-search API
    url = _rbx_url("apis", f"/search-api/omni-search?searchQuery={encoded_kw}&pageType=all&sessionId={session_id}")
    async with session.get(url, headers=HEADERS) as resp:
        if resp.status == 200:
            data = await resp.json()
            for group in data.get("searchResults", []):
                if group.get("contentGroupType") == "Game":
                    for item in group.get("contents", []):
                        uid = item.get("universeId")
                        if uid:
                            universe_ids.append(uid)

    # 3. Roblox Explore API sorts
    explore_url = _rbx_url("apis", f"/explore-api/v1/get-sorts?sessionId={session_id}")
    async with session.get(explore_url, headers=HEADERS) as resp:
        if resp.status == 200:
            edata = await resp.json()
            for sort in edata.get("sorts", []):
                for game in sort.get("games", []):
                    uid = game.get("universeId")
                    if uid:
                        universe_ids.append(uid)

    return list(set(universe_ids))

async def resolve_universe_id(session: aiohttp.ClientSession, query: str) -> int | None:
    match = re.search(r"/(?:games|experience)/(\d+)", query)
    if match:
        place_id = int(match.group(1))
        url = _rbx_url("apis", f"/universes/v1/places/{place_id}/universe")
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                return data.get("universeId")

    digits = re.search(r"\b(\d+)\b", query)
    if not digits:
        return None

    num = int(digits.group(1))
    url = _rbx_url("apis", f"/universes/v1/places/{num}/universe")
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
        url = _rbx_url("games", f"/v1/games?universeIds={chunk}")
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                results.extend(data.get("data", []))
    return results

async def fetch_batch_votes(session: aiohttp.ClientSession, universe_ids: list[int]) -> dict[int, dict]:
    votes_map = {}
    if not universe_ids:
        return votes_map
    for i in range(0, len(universe_ids), 50):
        chunk = ",".join(map(str, universe_ids[i:i+50]))
        url = _rbx_url("games", f"/v1/games/votes?universeIds={chunk}")
        async with session.get(url, headers=HEADERS) as resp:
            if resp.status == 200:
                data = await resp.json()
                for item in data.get("data", []):
                    up = item.get("upVotes", 0)
                    down = item.get("downVotes", 0)
                    total = up + down
                    ratio = round((up / total) * 100, 2) if total > 0 else 0.0
                    votes_map[item["id"]] = {"up": up, "down": down, "ratio": ratio}
    return votes_map

async def fetch_game_icon(session: aiohttp.ClientSession, universe_id: int) -> str | None:
    url = _rbx_url("thumbnails", f"/v1/games/icons?universeIds={universe_id}&returnPolicy=PlaceHolder&size=256x256&format=Png&isCircular=false")
    async with session.get(url, headers=HEADERS) as resp:
        if resp.status == 200:
            data = await resp.json()
            items = data.get("data", [])
            if items and items[0].get("imageUrl"):
                return items[0]["imageUrl"]
    return None
