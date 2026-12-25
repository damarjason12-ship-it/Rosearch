import time
import aiosqlite
from config import DB_PATH

GAME_COLUMNS = {
    "place_id": "INTEGER",
    "name": "TEXT",
    "creator_id": "INTEGER",
    "creator_type": "TEXT",
    "creator_name": "TEXT",
    "discord_invite": "TEXT",
    "status": "TEXT DEFAULT 'unclaimed'",
    "claimed_by": "INTEGER",
    "claim_expires_at": "INTEGER",
    "sp_value": "INTEGER DEFAULT 10",
    "first_seen": "INTEGER",
    "last_ccu": "INTEGER DEFAULT 0",
    "last_visits": "INTEGER DEFAULT 0",
    "channel_id": "INTEGER",
    "message_id": "INTEGER",
    "thread_id": "INTEGER",
}

async def _columns(db, table: str) -> set[str]:
    async with db.execute(f"PRAGMA table_info({table})") as cur:
        return {row[1] for row in await cur.fetchall()}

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
                last_visits INTEGER DEFAULT 0,
                channel_id INTEGER,
                message_id INTEGER,
                thread_id INTEGER
            )
        """)
        existing = await _columns(db, "games")
        for column, definition in GAME_COLUMNS.items():
            if column not in existing:
                await db.execute(f"ALTER TABLE games ADD COLUMN {column} {definition}")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS ccu_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                universe_id INTEGER NOT NULL,
                ccu INTEGER NOT NULL,
                visits INTEGER NOT NULL,
                timestamp INTEGER NOT NULL
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_ccu_history_game_time
            ON ccu_history(universe_id, timestamp)
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS scouts (
                discord_id INTEGER PRIMARY KEY,
                main_account_id INTEGER,
                points INTEGER NOT NULL DEFAULT 0,
                verified_claims INTEGER NOT NULL DEFAULT 0,
                approved_gcs INTEGER NOT NULL DEFAULT 0
            )
        """)
                await db.execute("""
            CREATE TABLE IF NOT EXISTS gc_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scout_id INTEGER NOT NULL,
                game_link TEXT NOT NULL,
                owner_discord_id TEXT NOT NULL,
                asking_price TEXT NOT NULL,
                notes TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by INTEGER,
                created_at INTEGER NOT NULL,
                review_message_id INTEGER
            )
        """)

        # Migrate existing databases that don't have this column yet.
        gc_columns = await _columns(db, "gc_requests")
        if "review_message_id" not in gc_columns:
            await db.execute(
                "ALTER TABLE gc_requests ADD COLUMN review_message_id INTEGER"
            )

        await db.commit()

async def init_gc_table():
    await init_db()

async def game_exists(universe_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM games WHERE universe_id=?", (universe_id,)) as cur:
            return await cur.fetchone() is not None

async def save_new_game(data: dict, sp_value: int = 10):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO games
            (universe_id, place_id, name, creator_id, creator_type, creator_name,
             discord_invite, sp_value, first_seen, last_ccu, last_visits,
             channel_id, message_id, thread_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data["universe_id"], data.get("place_id"), data.get("name", "Unknown"),
            data.get("creator_id"), data.get("creator_type"), data.get("creator_name"),
            data.get("discord_invite"), sp_value, now, data.get("playing", 0),
            data.get("visits", 0), data.get("channel_id"), data.get("message_id"),
            data.get("thread_id")
        ))
        await db.execute("""
            INSERT INTO ccu_history(universe_id, ccu, visits, timestamp)
            VALUES (?, ?, ?, ?)
        """, (data["universe_id"], data.get("playing", 0), data.get("visits", 0), now))
        await db.commit()

async def get_game(universe_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM games WHERE universe_id=?", (universe_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

async def claim_game(universe_id: int, scout_id: int, duration_seconds: int = 7200) -> int | None:
    now = int(time.time())
    expires = now + duration_seconds
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            UPDATE games SET status='claimed', claimed_by=?, claim_expires_at=?
            WHERE universe_id=? AND status='unclaimed'
        """, (scout_id, expires, universe_id))
        await db.commit()
        return expires if cur.rowcount else None

async def get_active_claim_for_user(scout_id: int) -> dict | None:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT * FROM games
            WHERE status='claimed' AND claimed_by=? AND claim_expires_at>?
            ORDER BY claim_expires_at LIMIT 1
        """, (scout_id, now)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

async def get_expired_claims() -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT * FROM games WHERE status='claimed' AND claim_expires_at<=?
        """, (now,)) as cur:
            return [dict(r) for r in await cur.fetchall()]

async def reset_expired_claim(universe_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE games SET status='unclaimed', claimed_by=NULL, claim_expires_at=NULL
            WHERE universe_id=? AND status='claimed'
        """, (universe_id,))
        await db.commit()

async def verify_claim(universe_id: int, scout_id: int, sp_reward: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("""
            SELECT claimed_by, status FROM games WHERE universe_id=?
        """, (universe_id,)) as cur:
            row = await cur.fetchone()
        if not row or row[0] != scout_id or row[1] != "claimed":
            await db.rollback()
            return False
        async with db.execute("SELECT main_account_id FROM scouts WHERE discord_id=?", (scout_id,)) as cur:
            main = await cur.fetchone()
        target = main[0] if main and main[0] else scout_id
        await db.execute("""
            UPDATE games SET status='verified' WHERE universe_id=? AND claimed_by=?
        """, (universe_id, scout_id))
        await db.execute("""
            INSERT INTO scouts(discord_id, points, verified_claims) VALUES (?, ?, 1)
            ON CONFLICT(discord_id) DO UPDATE SET
              points=points+excluded.points,
              verified_claims=verified_claims+1
        """, (target, sp_reward))
        await db.commit()
        return True

async def set_main_account(alt_id: int, main_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO scouts(discord_id, main_account_id) VALUES (?, ?)
            ON CONFLICT(discord_id) DO UPDATE SET main_account_id=excluded.main_account_id
        """, (alt_id, main_id))
        await db.commit()

async def get_scout_profile(discord_id: int) -> dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM scouts WHERE discord_id=?", (discord_id,)) as cur:
            row = await cur.fetchone()
            if row:
                data = dict(row)
                if data.get("main_account_id") and data["main_account_id"] != discord_id:
                    async with db.execute("SELECT * FROM scouts WHERE discord_id=?", (data["main_account_id"],)) as main_cur:
                        main = await main_cur.fetchone()
                    if main:
                        return dict(main)
                return data
    return {"discord_id": discord_id, "main_account_id": None, "points": 0, "verified_claims": 0, "approved_gcs": 0}

async def create_gc_request(scout_id: int, game_link: str, owner_discord_id: str, asking_price: str, notes: str) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO gc_requests(scout_id, game_link, owner_discord_id, asking_price, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (scout_id, game_link, owner_discord_id, asking_price, notes, int(time.time())))
        await db.commit()
        return cur.lastrowid

async def set_gc_review_message(req_id: int, message_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE gc_requests SET review_message_id=? WHERE id=?", (message_id, req_id))
        await db.commit()

async def get_gc_request(req_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM gc_requests WHERE id=?", (req_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None

async def pending_gc_requests() -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM gc_requests WHERE status='pending' AND review_message_id IS NOT NULL") as cur:
            return [dict(r) for r in await cur.fetchall()]

async def resolve_gc_request(req_id: int, status: str, reviewer_id: int, bonus_sp: int = 100) -> bool:
    if status not in {"approved", "denied"}:
        raise ValueError("Invalid GC request status")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT scout_id, status FROM gc_requests WHERE id=?", (req_id,)) as cur:
            row = await cur.fetchone()
        if not row or row[1] != "pending":
            await db.rollback()
            return False
        scout_id = row[0]
        await db.execute("UPDATE gc_requests SET status=?, reviewed_by=? WHERE id=?", (status, reviewer_id, req_id))
        if status == "approved":
            async with db.execute("SELECT main_account_id FROM scouts WHERE discord_id=?", (scout_id,)) as cur:
                main = await cur.fetchone()
            target = main[0] if main and main[0] else scout_id
            await db.execute("""
                INSERT INTO scouts(discord_id, points, approved_gcs) VALUES (?, ?, 1)
                ON CONFLICT(discord_id) DO UPDATE SET
                  points=points+excluded.points, approved_gcs=approved_gcs+1
            """, (target, bonus_sp))
        await db.commit()
        return True

async def get_leaderboard(limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT discord_id, points, verified_claims, approved_gcs
            FROM scouts WHERE main_account_id IS NULL
            ORDER BY points DESC, approved_gcs DESC LIMIT ?
        """, (limit,)) as cur:
            return [dict(r) for r in await cur.fetchall()]

async def log_ccu_snapshot(universe_id: int, ccu: int, visits: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO ccu_history(universe_id, ccu, visits, timestamp) VALUES (?, ?, ?, ?)
        """, (universe_id, ccu, visits, now))
        await db.execute("UPDATE games SET last_ccu=?, last_visits=? WHERE universe_id=?", (ccu, visits, universe_id))
        await db.commit()

async def get_tracked_universes() -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT universe_id FROM games") as cur:
            rows = await cur.fetchall()
            return [r[0] for r in rows]

async def get_ccu_history(universe_id: int, limit: int = 48) -> list[tuple]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("""
            SELECT timestamp, ccu FROM ccu_history
            WHERE universe_id=? ORDER BY timestamp DESC LIMIT ?
        """, (universe_id, limit)) as cur:
            rows = await cur.fetchall()
            return list(reversed(rows))
