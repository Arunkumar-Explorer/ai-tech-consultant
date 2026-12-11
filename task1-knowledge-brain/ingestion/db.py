import sqlite3
from contextlib import contextmanager
from typing import Iterator
from app.config import DB_PATH


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            '''
            CREATE TABLE IF NOT EXISTS articles (
                url TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL DEFAULT 'brilliant-directories',
                title TEXT NOT NULL,
                category TEXT DEFAULT '',
                folder TEXT DEFAULT '',
                body_text TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                lastmod TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS article_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_url TEXT NOT NULL,
                image_url TEXT NOT NULL,
                context_heading TEXT DEFAULT '',
                caption TEXT DEFAULT '',
                is_uncertain INTEGER DEFAULT 0,
                UNIQUE(article_url, image_url)
            );

            CREATE TABLE IF NOT EXISTS escalations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id TEXT NOT NULL DEFAULT 'brilliant-directories',
                question TEXT NOT NULL,
                reason TEXT NOT NULL,
                expert_answer TEXT DEFAULT '',
                scope TEXT NOT NULL DEFAULT 'global_policy',
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingestion_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                workspace_id TEXT NOT NULL,
                sitemap_url TEXT NOT NULL,
                added_count INTEGER DEFAULT 0,
                updated_count INTEGER DEFAULT 0,
                removed_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'running',
                started_at TEXT NOT NULL,
                finished_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS llm_cache (
                cache_key TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                response_text TEXT NOT NULL,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );
            '''
        )
