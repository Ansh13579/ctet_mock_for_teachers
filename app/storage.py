import contextlib
import json
import sqlite3
from . import config


@contextlib.contextmanager
def connection():
    # Student data uses DynamoDB on Lambda; this file is only the retrieval index.
    db = sqlite3.connect(config.DB.as_uri() + '?mode=ro', uri=True, timeout=30) if config.is_cloud() else sqlite3.connect(config.DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize():
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, path TEXT NOT NULL,
            subjects TEXT NOT NULL, kind TEXT NOT NULL, url TEXT,
            pages INTEGER DEFAULT 0, indexed_pages INTEGER DEFAULT 0,
            chunks INTEGER DEFAULT 0, status TEXT DEFAULT 'pending', note TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS chunks (
            id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
            page INTEGER NOT NULL, text TEXT NOT NULL, subjects TEXT NOT NULL
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(id UNINDEXED,text, tokenize='unicode61');
        CREATE TABLE IF NOT EXISTS attempts (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, mode TEXT NOT NULL, engine TEXT NOT NULL,
            started REAL NOT NULL, deadline REAL NOT NULL, submitted REAL,
            questions TEXT NOT NULL, answers TEXT NOT NULL DEFAULT '{}', result TEXT
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, status TEXT NOT NULL, progress INTEGER DEFAULT 0,
            message TEXT NOT NULL, created REAL NOT NULL, attempt_id TEXT, error TEXT
        );
        ''')
        from .question_dataset import SCHEMA
        db.executescript(SCHEMA)
        from .learning_knowledge import SCHEMA as LEARNING_KNOWLEDGE_SCHEMA
        from .learning import SCHEMA as LEARNING_SCHEMA
        db.executescript(LEARNING_KNOWLEDGE_SCHEMA)
        db.executescript(LEARNING_SCHEMA)
        from .reading import SCHEMA as READING_SCHEMA
        db.executescript(READING_SCHEMA)


def json_text(value):
    return json.dumps(value, ensure_ascii=False)
