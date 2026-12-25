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
                last_visits INTEGER DEFAULT 0,
                channel_id INTEGER,
                message_id INTEGER,
                thread_id INTEGER
            )
        """)
        async with db.execute("PRAGMA table_info(games)") as cursor:
            existing_columns = {row[1] for row in await cursor.fetchall()}
        for column, declaration in (
            ("channel_id", "INTEGER"),
            ("message_id", "INTEGER"),
            ("thread_id", "INTEGER"),
        ):
            if column not in existing_columns:
                await db.execute(f"ALTER TABLE games ADD COLUMN {column} {declaration}")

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

async def init_gc_table():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS gc_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scout_id INTEGER,
                game_link TEXT,
                owner_discord_id TEXT,
                asking_price TEXT,
                notes TEXT,
                status TEXT DEFAULT 'pending',
                reviewed_by INTEGER,
                created_at INTEGER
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
        cursor = await db.execute("""
            INSERT OR IGNORE INTO games
            (universe_id, place_id, name, creator_id, creator_type, creator_name, discord_invite, sp_value, first_seen, last_ccu, last_visits, channel_id, message_id, thread_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            data["universe_id"], data["place_id"], data["name"],
            data["creator_id"], data["creator_type"], data["creator_name"],
            data["discord_invite"], sp_value, now, data["playing"], data["visits"],
            data.get("channel_id"), data.get("message_id"), data.get("thread_id")
        ))
        if cursor.rowcount:
            await db.execute(
                "INSERT INTO ccu_history (universe_id, ccu, visits, timestamp) VALUES (?, ?, ?, ?)",
                (data["universe_id"], data["playing"], data["visits"], now)
            )
        await db.commit()

async def get_game(universe_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM games WHERE universe_id = ?", (universe_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

async def claim_game(universe_id: int, scout_id: int, duration_seconds: int = 7200) -> int:
    now = int(time.time())
    expires_at = now + duration_seconds
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            UPDATE games
            SET status = 'claimed', claimed_by = ?, claim_expires_at = ?
            WHERE universe_id = ?
              AND status != 'verified'
              AND (status != 'claimed' OR claim_expires_at IS NULL OR claim_expires_at <= ?)
        """, (scout_id, expires_at, universe_id, now))
        await db.commit()
    return expires_at if cursor.rowcount else 0

async def get_active_claim_for_user(scout_id: int) -> dict | None:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM games WHERE status = 'claimed' AND claimed_by = ? AND claim_expires_at > ? ORDER BY claim_expires_at ASC LIMIT 1",
            (scout_id, now)
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

async def get_expired_claims() -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM games WHERE status = 'claimed' AND claim_expires_at <= ?",
            (now,)
        ) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

async def reset_expired_claim(universe_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE games SET status = 'unclaimed', claimed_by = NULL, claim_expires_at = NULL WHERE universe_id = ?",
            (universe_id,)
        )
        await db.commit()

async def verify_claim(universe_id: int, scout_id: int, sp_reward: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            UPDATE games
            SET status = 'verified', claim_expires_at = NULL
            WHERE universe_id = ? AND status = 'claimed' AND claimed_by = ?
        """, (universe_id, scout_id))
        if not cursor.rowcount:
            await db.commit()
            return False
        target_id = scout_id
        seen = set()
        while target_id not in seen:
            seen.add(target_id)
            async with db.execute("SELECT main_account_id FROM scouts WHERE discord_id = ?", (target_id,)) as cursor:
                row = await cursor.fetchone()
            if not row or not row[0]:
                break
            target_id = row[0]

        await db.execute("""
            INSERT INTO scouts (discord_id, points, verified_claims)
            VALUES (?, ?, 1)
            ON CONFLICT(discord_id) DO UPDATE SET
                points = points + ?,
                verified_claims = verified_claims + 1
        """, (target_id, sp_reward, sp_reward))
        await db.commit()
    return True

async def set_main_account(alt_id: int, main_id: int) -> bool:
    if alt_id == main_id:
        return False
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        current_id = main_id
        seen = set()
        while current_id not in seen:
            seen.add(current_id)
            async with db.execute("SELECT main_account_id FROM scouts WHERE discord_id = ?", (current_id,)) as cursor:
                row = await cursor.fetchone()
            if not row or not row[0]:
                break
            current_id = row[0]
            if current_id == alt_id:
                return False
        await db.execute("""
            INSERT INTO scouts (discord_id, main_account_id)
            VALUES (?, ?)
            ON CONFLICT(discord_id) DO UPDATE SET main_account_id = ?
        """, (alt_id, main_id, main_id))
        await db.commit()
    return True

async def get_scout_profile(discord_id: int) -> dict:
    seen = set()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        while discord_id not in seen:
            seen.add(discord_id)
            async with db.execute("SELECT * FROM scouts WHERE discord_id = ?", (discord_id,)) as cursor:
                row = await cursor.fetchone()
            if not row:
                break
            data = dict(row)
            main_id = data.get("main_account_id")
            if not main_id:
                return data
            discord_id = main_id
        return {"discord_id": discord_id, "main_account_id": None, "points": 0, "verified_claims": 0, "approved_gcs": 0}

async def create_gc_request(scout_id: int, game_link: str, owner_discord_id: str, asking_price: str, notes: str) -> int:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("""
            INSERT INTO gc_requests (scout_id, game_link, owner_discord_id, asking_price, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (scout_id, game_link, owner_discord_id, asking_price, notes, now))
        await db.commit()
        return cursor.lastrowid

async def get_gc_request(req_id: int) -> dict | None:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM gc_requests WHERE id = ?", (req_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

async def resolve_gc_request(req_id: int, status: str, reviewer_id: int, bonus_sp: int = 100):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT scout_id FROM gc_requests WHERE id = ? AND status = 'pending'", (req_id,)) as cursor:
            row = await cursor.fetchone()
            if not row:
                return
            scout_id = row[0]

        await db.execute(
            "UPDATE gc_requests SET status = ?, reviewed_by = ? WHERE id = ? AND status = 'pending'",
            (status, reviewer_id, req_id)
        )

        if status == "approved":
            target_id = scout_id
            seen = set()
            while target_id not in seen:
                seen.add(target_id)
                async with db.execute("SELECT main_account_id FROM scouts WHERE discord_id = ?", (target_id,)) as cursor:
                    m_row = await cursor.fetchone()
                if not m_row or not m_row[0]:
                    break
                target_id = m_row[0]

            await db.execute("""
                INSERT INTO scouts (discord_id, points, approved_gcs)
                VALUES (?, ?, 1)
                ON CONFLICT(discord_id) DO UPDATE SET
                    points = points + ?,
                    approved_gcs = approved_gcs + 1
            """, (target_id, bonus_sp, bonus_sp))
        await db.commit()

async def get_leaderboard(limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT discord_id, points, verified_claims, approved_gcs
            FROM scouts
            WHERE main_account_id IS NULL
            ORDER BY points DESC, approved_gcs DESC
            LIMIT ?
        """, (limit,)) as cursor:
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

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
