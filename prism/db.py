"""SQLite database with WAL mode and FTS5 for full-text search."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import aiosqlite

from .models import Article, ChatMessage, InterestEntry, ProcessedResult, TopicCluster


def _sqlite_timestamp(dt: datetime) -> str:
    """Format timestamps to match SQLite CURRENT_TIMESTAMP."""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _build_fts_query(query: str) -> str:
    """Convert free-form user text into a safe FTS5 query."""
    terms = [term.strip() for term in query.split() if term.strip()]
    if not terms:
        return ""
    return " AND ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in terms)

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    title_hash TEXT UNIQUE NOT NULL,
    link TEXT,
    source_url TEXT,
    source_type TEXT DEFAULT 'rss',
    published_at TEXT,
    fetched_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    content_raw TEXT,
    content_clean TEXT,
    image_url TEXT,
    status TEXT DEFAULT 'new'
);

CREATE TABLE IF NOT EXISTS processed_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER REFERENCES articles(id) ON DELETE CASCADE,
    processor_name TEXT NOT NULL,
    result_text TEXT NOT NULL,
    language TEXT,
    model TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(article_id, processor_name)
);

CREATE TABLE IF NOT EXISTS topic_clusters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS article_clusters (
    article_id INTEGER REFERENCES articles(id) ON DELETE CASCADE,
    cluster_id INTEGER REFERENCES topic_clusters(id),
    PRIMARY KEY (article_id, cluster_id)
);

CREATE TABLE IF NOT EXISTS agent_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    action TEXT NOT NULL,
    details TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS email_sends (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    recipients TEXT,
    article_count INTEGER,
    status TEXT
);

CREATE TABLE IF NOT EXISTS llm_cache (
    cache_key TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    model TEXT NOT NULL,
    result_text TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_accessed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    hit_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS interest_profile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    weight REAL DEFAULT 1.0,
    source TEXT DEFAULT 'seed',
    reason TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(topic, source)
);

CREATE TABLE IF NOT EXISTS chat_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    session_id TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
CREATE INDEX IF NOT EXISTS idx_articles_fetched_at ON articles(fetched_at);
CREATE INDEX IF NOT EXISTS idx_processed_results_article_id ON processed_results(article_id);
CREATE INDEX IF NOT EXISTS idx_processed_results_processor ON processed_results(processor_name);
CREATE INDEX IF NOT EXISTS idx_chat_history_session ON chat_history(session_id);
CREATE INDEX IF NOT EXISTS idx_chat_history_created ON chat_history(created_at);
CREATE INDEX IF NOT EXISTS idx_interest_profile_weight ON interest_profile(weight);
"""

FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
    title, content_clean, content='articles', content_rowid='id'
);

-- Triggers to keep FTS in sync
CREATE TRIGGER IF NOT EXISTS articles_ai AFTER INSERT ON articles BEGIN
    INSERT INTO articles_fts(rowid, title, content_clean)
    VALUES (new.id, new.title, new.content_clean);
END;

CREATE TRIGGER IF NOT EXISTS articles_ad AFTER DELETE ON articles BEGIN
    INSERT INTO articles_fts(articles_fts, rowid, title, content_clean)
    VALUES ('delete', old.id, old.title, old.content_clean);
END;

CREATE TRIGGER IF NOT EXISTS articles_au AFTER UPDATE ON articles BEGIN
    INSERT INTO articles_fts(articles_fts, rowid, title, content_clean)
    VALUES ('delete', old.id, old.title, old.content_clean);
    INSERT INTO articles_fts(rowid, title, content_clean)
    VALUES (new.id, new.title, new.content_clean);
END;
"""


class Database:
    """Async SQLite database wrapper."""

    def __init__(self, db_path: str = "prism.db"):
        self.db_path = db_path
        self._db: Optional[aiosqlite.Connection] = None

    async def connect(self) -> None:
        self._db = await aiosqlite.connect(self.db_path)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA foreign_keys=ON")
        await self._db.executescript(SCHEMA)
        await self._db.executescript(FTS_SCHEMA)
        await self._db.commit()

    async def close(self) -> None:
        if self._db:
            await self._db.close()

    @property
    def db(self) -> aiosqlite.Connection:
        assert self._db is not None, "Database not connected. Call connect() first."
        return self._db

    # --- Articles ---

    async def insert_article(self, article: Article) -> Optional[int]:
        """Insert an article. Returns id or None if duplicate."""
        try:
            cursor = await self.db.execute(
                """INSERT INTO articles
                   (title, title_hash, link, source_url, source_type,
                    published_at, content_raw, content_clean, image_url, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    article.title,
                    article.title_hash,
                    article.link,
                    article.source_url,
                    article.source_type,
                    article.published_at,
                    article.content_raw,
                    article.content_clean,
                    article.image_url,
                    article.status,
                ),
            )
            await self.db.commit()
            return cursor.lastrowid
        except aiosqlite.IntegrityError:
            return None

    async def insert_articles(self, articles: list[Article]) -> list[int]:
        """Insert multiple articles, returning ids of newly inserted ones."""
        inserted_ids = []
        for article in articles:
            aid = await self.insert_article(article)
            if aid is not None:
                inserted_ids.append(aid)
        return inserted_ids

    async def get_articles_by_status(self, status: str, limit: int = 500) -> list[Article]:
        cursor = await self.db.execute(
            "SELECT * FROM articles WHERE status = ? ORDER BY fetched_at DESC LIMIT ?",
            (status, limit),
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    async def get_articles_by_statuses(
        self, statuses: list[str], limit: int = 500
    ) -> list[Article]:
        if not statuses:
            return []
        placeholders = ",".join("?" for _ in statuses)
        cursor = await self.db.execute(
            f"SELECT * FROM articles WHERE status IN ({placeholders}) ORDER BY fetched_at DESC LIMIT ?",
            [*statuses, limit],
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    async def get_articles_by_ids(self, ids: list[int]) -> list[Article]:
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        cursor = await self.db.execute(
            f"SELECT * FROM articles WHERE id IN ({placeholders})", ids
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    async def update_article_status(self, article_id: int, status: str) -> None:
        await self.db.execute(
            "UPDATE articles SET status = ? WHERE id = ?", (status, article_id)
        )
        await self.db.commit()

    async def update_articles_status(self, article_ids: list[int], status: str) -> None:
        if not article_ids:
            return
        placeholders = ",".join("?" for _ in article_ids)
        await self.db.execute(
            f"UPDATE articles SET status = ? WHERE id IN ({placeholders})",
            [status] + article_ids,
        )
        await self.db.commit()

    async def get_recent_articles(self, days: int = 1) -> list[Article]:
        since = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        cursor = await self.db.execute(
            "SELECT * FROM articles WHERE fetched_at >= ? ORDER BY fetched_at DESC",
            (since,),
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    # --- Processed Results ---

    async def insert_processed_result(self, result: ProcessedResult) -> Optional[int]:
        try:
            cursor = await self.db.execute(
                """INSERT INTO processed_results
                   (article_id, processor_name, result_text, language, model)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    result.article_id,
                    result.processor_name,
                    result.result_text,
                    result.language,
                    result.model,
                ),
            )
            await self.db.commit()
            return cursor.lastrowid
        except aiosqlite.IntegrityError:
            return None

    async def get_articles_with_results(
        self, article_ids: list[int] | None = None, days: int | None = None
    ) -> list[tuple[Article, dict[str, str]]]:
        """Fetch articles with all their processed results in one query (avoids N+1)."""
        if article_ids:
            placeholders = ",".join("?" for _ in article_ids)
            where = f"a.id IN ({placeholders})"
            params: list = list(article_ids)
        elif days is not None:
            since = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
            where = "a.fetched_at >= ?"
            params = [since]
        else:
            where = "1=1"
            params = []

        cursor = await self.db.execute(
            f"""SELECT a.*, pr.processor_name, pr.result_text
                FROM articles a
                LEFT JOIN processed_results pr ON a.id = pr.article_id
                WHERE {where}
                ORDER BY a.fetched_at DESC""",
            params,
        )
        rows = await cursor.fetchall()

        # Group by article
        articles_map: dict[int, tuple[Article, dict[str, str]]] = {}
        for row in rows:
            row_dict = dict(row)
            aid = row_dict["id"]
            if aid not in articles_map:
                # Strip join columns before building Article
                proc_name = row_dict.pop("processor_name", None)
                proc_text = row_dict.pop("result_text", None)
                article = Article(**row_dict)
                results: dict[str, str] = {}
                if proc_name and proc_text:
                    results[proc_name] = proc_text
                articles_map[aid] = (article, results)
            else:
                proc_name = row_dict.get("processor_name")
                proc_text = row_dict.get("result_text")
                if proc_name and proc_text:
                    articles_map[aid][1][proc_name] = proc_text

        return list(articles_map.values())

    async def get_results_for_article(self, article_id: int) -> list[ProcessedResult]:
        cursor = await self.db.execute(
            "SELECT * FROM processed_results WHERE article_id = ?", (article_id,)
        )
        rows = await cursor.fetchall()
        return [ProcessedResult(**dict(row)) for row in rows]

    async def get_results_by_processor(
        self, processor_name: str, limit: int = 100
    ) -> list[ProcessedResult]:
        cursor = await self.db.execute(
            "SELECT * FROM processed_results WHERE processor_name = ? ORDER BY created_at DESC LIMIT ?",
            (processor_name, limit),
        )
        rows = await cursor.fetchall()
        return [ProcessedResult(**dict(row)) for row in rows]

    async def count_results_by_processor(self, processor_name: str) -> int:
        cursor = await self.db.execute(
            "SELECT COUNT(*) as cnt FROM processed_results WHERE processor_name = ?",
            (processor_name,),
        )
        row = await cursor.fetchone()
        return row["cnt"]

    async def get_processed_article_ids(self, processor_name: str) -> set[int]:
        cursor = await self.db.execute(
            "SELECT article_id FROM processed_results WHERE processor_name = ?",
            (processor_name,),
        )
        rows = await cursor.fetchall()
        return {row["article_id"] for row in rows}

    # --- FTS5 Search ---

    async def search_articles(self, query: str, limit: int = 20) -> list[Article]:
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []
        cursor = await self.db.execute(
            """SELECT a.* FROM articles a
               JOIN articles_fts fts ON a.id = fts.rowid
               WHERE articles_fts MATCH ?
               ORDER BY rank LIMIT ?""",
            (fts_query, limit),
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    async def search_articles_since(
        self, query: str, days: int = 30, limit: int = 20
    ) -> list[Article]:
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []
        since = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        cursor = await self.db.execute(
            """SELECT a.* FROM articles a
               JOIN articles_fts fts ON a.id = fts.rowid
               WHERE articles_fts MATCH ? AND a.fetched_at >= ?
               ORDER BY rank LIMIT ?""",
            (fts_query, since, limit),
        )
        rows = await cursor.fetchall()
        return [Article(**dict(row)) for row in rows]

    # --- Topic Clusters ---

    async def insert_cluster(self, cluster: TopicCluster) -> int:
        cursor = await self.db.execute(
            "INSERT INTO topic_clusters (name, description) VALUES (?, ?)",
            (cluster.name, cluster.description),
        )
        await self.db.commit()
        cluster_id = cursor.lastrowid
        if cluster.article_ids:
            await self.db.executemany(
                "INSERT OR IGNORE INTO article_clusters (article_id, cluster_id) VALUES (?, ?)",
                [(aid, cluster_id) for aid in cluster.article_ids],
            )
            await self.db.commit()
        return cluster_id

    async def get_clusters(self) -> list[TopicCluster]:
        cursor = await self.db.execute(
            "SELECT * FROM topic_clusters ORDER BY updated_at DESC"
        )
        rows = await cursor.fetchall()
        clusters = []
        for row in rows:
            ac_cursor = await self.db.execute(
                "SELECT article_id FROM article_clusters WHERE cluster_id = ?",
                (row["id"],),
            )
            ac_rows = await ac_cursor.fetchall()
            clusters.append(
                TopicCluster(
                    **dict(row), article_ids=[r["article_id"] for r in ac_rows]
                )
            )
        return clusters

    # --- Agent Log ---

    async def log_agent_action(self, agent: str, action: str, details: str = "") -> None:
        await self.db.execute(
            "INSERT INTO agent_log (agent, action, details) VALUES (?, ?, ?)",
            (agent, action, details),
        )
        await self.db.commit()

    # --- Email Sends ---

    async def log_email_send(
        self, recipients: str, article_count: int, status: str
    ) -> None:
        await self.db.execute(
            "INSERT INTO email_sends (recipients, article_count, status) VALUES (?, ?, ?)",
            (recipients, article_count, status),
        )
        await self.db.commit()

    # --- LLM Cache ---

    async def get_llm_cache(self, cache_key: str) -> Optional[str]:
        cursor = await self.db.execute(
            "SELECT result_text FROM llm_cache WHERE cache_key = ?",
            (cache_key,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None

        await self.db.execute(
            """UPDATE llm_cache
               SET hit_count = hit_count + 1, last_accessed_at = CURRENT_TIMESTAMP
               WHERE cache_key = ?""",
            (cache_key,),
        )
        await self.db.commit()
        return row["result_text"]

    async def put_llm_cache(
        self, cache_key: str, operation: str, model: str, result_text: str
    ) -> None:
        await self.db.execute(
            """INSERT INTO llm_cache (cache_key, operation, model, result_text)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(cache_key) DO UPDATE SET
                   operation = excluded.operation,
                   model = excluded.model,
                   result_text = excluded.result_text,
                   last_accessed_at = CURRENT_TIMESTAMP""",
            (cache_key, operation, model, result_text),
        )
        await self.db.commit()

    # --- Maintenance ---

    async def _delete_article_dependencies(self, article_ids: list[int]) -> None:
        """Delete rows that reference the given articles.

        This keeps pruning compatible with older databases created before
        `ON DELETE CASCADE` was added to the schema.
        """
        if not article_ids:
            return

        placeholders = ",".join("?" for _ in article_ids)
        await self.db.execute(
            f"DELETE FROM processed_results WHERE article_id IN ({placeholders})",
            article_ids,
        )
        await self.db.execute(
            f"DELETE FROM article_clusters WHERE article_id IN ({placeholders})",
            article_ids,
        )

    async def _delete_empty_clusters(self) -> None:
        """Remove topic clusters that no longer contain any articles."""
        await self.db.execute(
            """DELETE FROM topic_clusters
               WHERE id NOT IN (
                   SELECT DISTINCT cluster_id
                   FROM article_clusters
                   WHERE cluster_id IS NOT NULL
               )"""
        )

    async def _prune_articles_where(self, where_sql: str, params: list) -> int:
        """Delete articles matching a WHERE clause and clean dependent rows."""
        cursor = await self.db.execute(
            f"SELECT id FROM articles WHERE {where_sql}",
            params,
        )
        rows = await cursor.fetchall()
        article_ids = [row["id"] for row in rows]
        if not article_ids:
            return 0

        try:
            await self.db.execute("BEGIN")
            await self._delete_article_dependencies(article_ids)

            placeholders = ",".join("?" for _ in article_ids)
            delete_cursor = await self.db.execute(
                f"DELETE FROM articles WHERE id IN ({placeholders})",
                article_ids,
            )
            await self._delete_empty_clusters()
            await self.db.commit()
            return delete_cursor.rowcount
        except Exception:
            await self.db.rollback()
            raise

    async def prune_articles_by_statuses(self, statuses: list[str], days: int) -> int:
        """Delete articles older than `days` for the specified statuses only."""
        if not statuses:
            return 0

        cutoff = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        placeholders = ",".join("?" for _ in statuses)
        return await self._prune_articles_where(
            f"fetched_at < ? AND status IN ({placeholders})",
            [cutoff, *statuses],
        )

    async def prune_old_articles(self, days: int = 90) -> int:
        cutoff = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        return await self._prune_articles_where(
            "fetched_at < ? AND status != 'archived'",
            [cutoff],
        )

    # --- Interest Profile ---

    async def get_interest_profile(self, min_weight: float = 0.0) -> list[InterestEntry]:
        """Get all interest entries above the weight threshold."""
        cursor = await self.db.execute(
            "SELECT * FROM interest_profile WHERE weight >= ? ORDER BY weight DESC",
            (min_weight,),
        )
        rows = await cursor.fetchall()
        return [InterestEntry(**dict(row)) for row in rows]

    async def upsert_interest(self, entry: InterestEntry) -> None:
        """Insert or update an interest entry."""
        await self.db.execute(
            """INSERT INTO interest_profile (topic, weight, source, reason, updated_at)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(topic, source) DO UPDATE SET
                   weight = excluded.weight,
                   reason = excluded.reason,
                   updated_at = CURRENT_TIMESTAMP""",
            (entry.topic, entry.weight, entry.source, entry.reason),
        )
        await self.db.commit()

    async def upsert_interests(self, entries: list[InterestEntry]) -> None:
        for entry in entries:
            await self.upsert_interest(entry)

    async def remove_interest(self, topic: str, source: str = "learned") -> None:
        await self.db.execute(
            "DELETE FROM interest_profile WHERE topic = ? AND source = ?",
            (topic, source),
        )
        await self.db.commit()

    async def seed_interests_from_config(
        self, interest_tags: list[str], noise_tags: list[str]
    ) -> None:
        """Sync seed interests from config. Idempotent."""
        for tag in interest_tags:
            await self.upsert_interest(
                InterestEntry(topic=tag, weight=1.0, source="seed", reason="from config")
            )
        for tag in noise_tags:
            await self.upsert_interest(
                InterestEntry(topic=tag, weight=-1.0, source="seed", reason="noise from config")
            )

    # --- Chat History ---

    async def log_chat_message(
        self, role: str, content: str, session_id: str = ""
    ) -> int:
        cursor = await self.db.execute(
            "INSERT INTO chat_history (role, content, session_id) VALUES (?, ?, ?)",
            (role, content, session_id),
        )
        await self.db.commit()
        return cursor.lastrowid

    async def get_recent_chat_history(
        self, days: int = 7, limit: int = 200
    ) -> list[ChatMessage]:
        since = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        cursor = await self.db.execute(
            "SELECT * FROM chat_history WHERE created_at >= ? ORDER BY created_at DESC LIMIT ?",
            (since, limit),
        )
        rows = await cursor.fetchall()
        return [ChatMessage(**dict(row)) for row in rows]

    async def get_chat_sessions(self, days: int = 7) -> list[str]:
        """Get distinct session IDs from recent chat history."""
        since = _sqlite_timestamp(datetime.utcnow() - timedelta(days=days))
        cursor = await self.db.execute(
            "SELECT DISTINCT session_id FROM chat_history WHERE created_at >= ? AND session_id != ''",
            (since,),
        )
        rows = await cursor.fetchall()
        return [row["session_id"] for row in rows]

    # --- Stats ---

    async def get_stats(self) -> dict:
        stats = {}
        for table in ["articles", "processed_results", "topic_clusters", "agent_log", "email_sends", "llm_cache", "interest_profile", "chat_history"]:
            cursor = await self.db.execute(f"SELECT COUNT(*) as cnt FROM {table}")
            row = await cursor.fetchone()
            stats[table] = row["cnt"]
        # Status breakdown
        cursor = await self.db.execute(
            "SELECT status, COUNT(*) as cnt FROM articles GROUP BY status"
        )
        rows = await cursor.fetchall()
        stats["articles_by_status"] = {row["status"]: row["cnt"] for row in rows}
        return stats
