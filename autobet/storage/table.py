"""The base class of every table class."""

from asyncpg import Pool
from asyncpg.pool import PoolConnectionProxy

type Database = Pool | PoolConnectionProxy
"""The pool, or a transaction's connection."""


class Table:
    """Queries for one table."""

    def __init__(self, db: Database) -> None:
        """Run on the pool, or inside a transaction."""
        self._db = db
