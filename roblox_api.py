import re
import uuid
import aiohttp
from urllib.parse import quote

ROBLOX_SEARCH = "https://catalog.roblox.com/v1/search/items/details"
GAME_DETAILS = "https://games.roblox.com/v1/games"
VOTES_URL = "https://games.roblox.com/v1/games/votes"
ICON_URL = "https://thumbnails.roblox.com/v1/games/icons"

def _headers():
    return {"User-Agent": "Mozilla/5.0 RoSearchBot/1.0", "Accept": "application/json"}

def _rbx_url(host: str, path: str) -> str:
    return f"https://{host}.roblox.com{path}"

async def _json(session: aiohttp.ClientSession, url: str, **kwargs):
    try:
        async with session.get(url, headers=_headers(), timeout=aiohttp.ClientTimeout(total=20), **kwargs) as resp:
            if resp.status != 200:
                return {}
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return {}

async def search_games_by_keyword(session: aiohttp.ClientSession, keyword: str, limit: int = 50) -> list[int]:
    # Roblox public catalog search returns game asset IDs; resolve those to universe IDs below.
    url = "https://games.roblox.com/v1/games/list"
    params = {"model.keyword": keyword, "model.maxRows": min(limit, 50), "model.startRows": 0}
    data = await _json(session, url, params=params)
    ids = set()
    for item in data.get("games", data.get("data", [])):
        uid = item.get("universeId") or item.get("id")
        if uid:
            ids.add(int(uid))
    if ids:
        return list(ids)

    # Fallback to Roblox search API.
    data = await _json(session, "https://games.roblox.com/v1/games/search", params={"keyword": keyword, "limit": min(limit, 50)})
    for item in data.get("data", []):
        uid = item.get("universeId")
        if uid:
            ids.add(int(uid))
    return list(ids)

async def fetch_batch_game_details(session: aiohttp.ClientSession, universe_ids: list[int]) -> list[dict]:
    results = []
    clean = list(dict.fromkeys(int(x) for x in universe_ids if x))
    for start in range(0, len(clean), 50):
        chunk = clean[start:start + 50]
        if not chunk:
            continue
        data = await _json(session, f"{GAME_DETAILS}", params={"universeIds": ",".join(map(str, chunk))})
        results.extend(data.get("data", []))
    return results

async def fetch_batch_votes(session: aiohttp.ClientSession, universe_ids: list[int]) -> dict[int, dict]:
    result = {}
    clean = list(dict.fromkeys(int(x) for x in universe_ids if x))
    for start in range(0, len(clean), 100):
        chunk = clean[start:start + 100]
        data = await _json(session, VOTES_URL, params={"universeIds": ",".join(map(str, chunk))})
        for item in data.get("data", []):
            up = int(item.get("upVotes", 0) or 0)
            down = int(item.get("downVotes", 0) or 0)
            total = up + down
            result[int(item["id"])] = {"up": up, "down": down, "ratio": round(up * 100 / total, 1) if total else 0.0}
    return result

async def fetch_game_icon(session: aiohttp.ClientSession, universe_id: int) -> str | None:
    data = await _json(session, ICON_URL, params={"universeIds": universe_id, "size": "512x512", "format": "Png", "isCircular": "false"})
    items = data.get("data", [])
    return items[0].get("imageUrl") if items else None

async def deep_find_discord(session: aiohttp.ClientSession, game: dict) -> str | None:
    candidates = []
    root_place = game.get("rootPlaceId")
    universe_id = game.get("id")
    if root_place:
        details = await _json(session, f"https://games.roblox.com/v1/games/{root_place}/servers/Public", params={"sortOrder": "Asc", "limit": 1})
        # Intentionally no server-derived links; this endpoint is only a harmless fallback request.
    if universe_id:
        social = await _json(session, f"https://games.roblox.com/v1/games/{universe_id}/social-links")
        for item in social.get("data", []):
            url = item.get("url", "")
            if "discord.gg/" in url or "discord.com/invite/" in url:
                candidates.append(url)
    description = game.get("description") or ""
    candidates.extend(re.findall(r"https?://(?:www\.)?(?:discord\.gg|discord\.com/invite)/[A-Za-z0-9-]+", description, re.I))
    return candidates[0] if candidates else None
