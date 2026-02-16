"""PostgreSQL database module for product storage."""
import os
import logging
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

_pool = None

def _get_db_url() -> Optional[str]:
    """Get database URL from environment (Railway sets this automatically)."""
    return os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_PUBLIC_URL")


async def init_db() -> bool:
    """Initialize database connection pool and create table. Returns True if DB is available."""
    global _pool
    url = _get_db_url()
    if not url:
        logger.info("DATABASE_URL not set, using JSON file storage")
        return False

    try:
        import asyncpg
        _pool = await asyncpg.create_pool(url, min_size=1, max_size=5, command_timeout=60)
        async with _pool.acquire() as conn:
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS products (
                    message_id VARCHAR(64) PRIMARY KEY,
                    channel_id VARCHAR(64) NOT NULL,
                    weight REAL NOT NULL,
                    ajrat REAL NOT NULL,
                    ajrat_type VARCHAR(2) NOT NULL,
                    profit REAL NOT NULL,
                    profit_type VARCHAR(2) NOT NULL,
                    accessories REAL NOT NULL DEFAULT 0,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
            """)
        logger.info("PostgreSQL connected successfully")
        return True
    except Exception as e:
        logger.error(f"Failed to connect to PostgreSQL: {e}")
        return False


async def close_db():
    """Close database pool."""
    global _pool
    if _pool:
        await _pool.close()
        _pool = None
        logger.info("Database pool closed")


def use_db() -> bool:
    """Return True if PostgreSQL is connected."""
    return _pool is not None


async def get_product(message_id: str) -> Optional[Dict[str, Any]]:
    """Get product by message_id. Returns None if not found."""
    if not use_db():
        return None

    try:
        async with _pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT weight, ajrat, ajrat_type, profit, profit_type, accessories, created_at, channel_id FROM products WHERE message_id = $1",
                message_id
            )
            if not row:
                return None
            return {
                'w': row['weight'],
                'a': row['ajrat'],
                'at': row['ajrat_type'],
                'p': row['profit'],
                'pt': row['profit_type'],
                'accessories': row['accessories'],
                'timestamp': row['created_at'].isoformat(),
                'channel_id': row['channel_id']
            }
    except Exception as e:
        logger.error(f"Error getting product {message_id}: {e}")
        return None


async def save_product(message_id: str, channel_id: str, product_info: Dict[str, Any]) -> bool:
    """Save or update a product."""
    if not use_db():
        return False

    try:
        async with _pool.acquire() as conn:
            await conn.execute("""
                INSERT INTO products (message_id, channel_id, weight, ajrat, ajrat_type, profit, profit_type, accessories, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, NOW())
                ON CONFLICT (message_id) DO UPDATE SET
                    channel_id = $2, weight = $3, ajrat = $4, ajrat_type = $5, profit = $6, profit_type = $7, accessories = $8, created_at = NOW()
            """,
                message_id, channel_id,
                product_info['w'], product_info['a'], product_info['at'],
                product_info['p'], product_info['pt'], product_info.get('accessories', 0)
            )
        logger.info(f"Saved product {message_id} to database")
        return True
    except Exception as e:
        logger.error(f"Error saving product {message_id}: {e}")
        return False


async def delete_old_products(days: int = 90) -> int:
    """Delete products older than specified days. Returns count of deleted rows."""
    if not use_db():
        return 0

    try:
        async with _pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM products WHERE created_at < $1",
                datetime.now() - timedelta(days=days)
            )
            count = int(result.split()[-1]) if result else 0
            if count > 0:
                logger.info(f"Deleted {count} old product records")
            return count
    except Exception as e:
        logger.error(f"Error deleting old products: {e}")
        return 0


async def get_db_stats() -> tuple:
    """Returns (total_count, recent_count) - recent = last 7 days."""
    if not use_db():
        return 0, 0

    try:
        async with _pool.acquire() as conn:
            total = await conn.fetchval("SELECT COUNT(*) FROM products")
            recent = await conn.fetchval(
                "SELECT COUNT(*) FROM products WHERE created_at > $1",
                datetime.now() - timedelta(days=7)
            )
            return total or 0, recent or 0
    except Exception as e:
        logger.error(f"Error getting stats: {e}")
        return 0, 0


async def get_all_products() -> list:
    """Export all products for backup. Returns list of dicts."""
    if not use_db():
        return []

    try:
        async with _pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT message_id, channel_id, weight, ajrat, ajrat_type, profit, profit_type, accessories FROM products"
            )
            return [
                {
                    'message_id': r['message_id'],
                    'channel_id': r['channel_id'],
                    'w': r['weight'],
                    'a': r['ajrat'],
                    'at': r['ajrat_type'],
                    'p': r['profit'],
                    'pt': r['profit_type'],
                    'accessories': r['accessories']
                }
                for r in rows
            ]
    except Exception as e:
        logger.error(f"Error getting all products: {e}")
        return []


async def restore_products(products: list) -> tuple:
    """Restore products from backup. Returns (success_count, error_count)."""
    if not use_db():
        return 0, len(products)

    success, errors = 0, 0
    for p in products:
        try:
            msg_id = str(p.get('message_id', ''))
            ch_id = str(p.get('channel_id', ''))
            product_info = {
                'w': float(p.get('w', 0)),
                'a': float(p.get('a', 0)),
                'at': str(p.get('at', 'p')),
                'p': float(p.get('p', 0)),
                'pt': str(p.get('pt', 'p')),
                'accessories': float(p.get('accessories', 0))
            }
            if msg_id and ch_id:
                await save_product(msg_id, ch_id, product_info)
                success += 1
            else:
                errors += 1
        except Exception as e:
            logger.error(f"Error restoring product: {e}")
            errors += 1
    return success, errors
