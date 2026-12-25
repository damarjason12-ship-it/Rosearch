import aiosqlite
import time

DB_PATH = "rosearch.db"

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS games (
                universe_id INTEGER PRIMARY KEY,
                place_id INTEGER,
                name TEXT,
                creator_id INTEGER,
                creator_type TEXT,
                creator_name TEXT,
                discord_invite TEXT,
                status TEXT DEFAULT 'unclaimed',
                claimed_by INTEGER,
                claim_expires_at INTEGER,
                sp_value INTEGER DEFAULT 10,
                first_seen INTEGER,
                last_ccu INTEGER DEFAULT 0,
                last_visits INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS ccu_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                universe_id INTEGER,
                ccu INTEGER,
                visits INTEGER,
                timestamp INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS scouts (
                discord_id INTEGER PRIMARY KEY,
                main_account_id INTEGER,
                points INTEGER DEFAULT 0,
                verified_claims INTEGER DEFAULT 0,
                approved_gcs INTEGER DEFAULT 0
            )
        """)
        await db.commit()

async def game_exists(universe_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM games WHERE universe_id = ?", (universe_id,)) as cursor:
            return await cursor.fetchone() is not None

async def save_new_game(data: dict, sp_value: int = 10):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO games 
            (universe_id, place_id, name, creator_id, creator_type, creator_name, discord_invite, sp_value, first_seen, last_ccu, last_visits)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data["universe_id"], data["place_id"], data["name"],
            data["creator_id"], data["creator_type"], data["creator_name"],
            data["discord_invite"], sp_value, now, data["playing"], data["visits"]
        ))
        await db.execute(
            "INSERT INTO ccu_history (universe_id, ccu, visits, timestamp) VALUES (?, ?, ?, ?)",
            (data["universe_id"], data["playing"], data["visits"], now)
        )
        await db.commit()

async def log_ccu_snapshot(universe_id: int, ccu: int, visits: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO ccu_history (universe_id, ccu, visits, timestamp) VALUES (?, ?, ?, ?)",
            (universe_id, ccu, visits, now)
        )
        await db.execute(
            "UPDATE games SET last_ccu = ?, last_visits = ? WHERE universe_id = ?",
            (ccu, visits, universe_id)
        )
        await db.commit()

async def get_tracked_universes() -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT universe_id FROM games") as cursor:
            rows = await cursor.fetchall()
            return [r[0] for r in rows]

async def get_ccu_history(universe_id: int, limit: int = 48) -> list[tuple]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT timestamp, ccu FROM ccu_history WHERE universe_id = ? ORDER BY timestamp DESC LIMIT ?",
            (universe_id, limit)
        ) as cursor:
            rows = await cursor.fetchall()
            return list(reversed(rows))
