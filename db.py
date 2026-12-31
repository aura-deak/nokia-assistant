"""SQLite 数据库访问层（保持简单，无 ORM）。"""

import os
import sqlite3
from flask import g

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
NOVEL_DIR = os.path.join(DATA_DIR, "novels")
DB_PATH = os.path.join(DATA_DIR, "nokia.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT DEFAULT '',
    passwd_a TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS ai_settings (
    user_id INTEGER PRIMARY KEY,
    base_url TEXT DEFAULT '',
    api_key TEXT DEFAULT '',
    model TEXT DEFAULT '',
    system_prompt TEXT DEFAULT '',
    temperature TEXT DEFAULT '0.7',
    pref_model TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    guest_key TEXT DEFAULT '',
    title TEXT DEFAULT '新会话',
    last_model TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT DEFAULT '',
    model TEXT DEFAULT '',
    status TEXT DEFAULT '',
    started_at REAL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS novels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    code TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    size INTEGER DEFAULT 0,
    char_count INTEGER DEFAULT 0,
    chapters TEXT DEFAULT '[]',
    views INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reading_progress (
    user_id INTEGER NOT NULL,
    novel_id INTEGER NOT NULL,
    ci INTEGER NOT NULL DEFAULT 0,
    page INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(user_id, novel_id)
);
CREATE TABLE IF NOT EXISTS quick_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rss_feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author TEXT NOT NULL,
    title TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    category TEXT DEFAULT 'normal'
);
CREATE TABLE IF NOT EXISTS announcement_reads (
    announcement_id INTEGER NOT NULL,
    reader_key TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY(announcement_id, reader_key)
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS weather_places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    lat TEXT NOT NULL,
    lon TEXT NOT NULL,
    region TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nav_prefs (
    user_id INTEGER PRIMARY KEY,
    hidden TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    username TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS size_test_runs (
    user_id INTEGER PRIMARY KEY,
    day TEXT NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    last_ts REAL NOT NULL DEFAULT 0,
    ended INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS server_applications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'new',
    target_url TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    browse_policy TEXT NOT NULL DEFAULT '',
    config_note TEXT NOT NULL DEFAULT '',
    desc TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sync_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS countdowns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    target TEXT NOT NULL,
    repeat TEXT DEFAULT 'none',
    created_at TEXT NOT NULL
);
"""


def get_db():
    """每个请求一个连接。"""
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA busy_timeout=5000")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(NOVEL_DIR, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    _migrate(con)
    con.commit()
    con.close()


def _migrate(con):
    """为旧库补充新增列（游客会话、按消息记录模型、用户活跃时间）。"""
    con.execute("""CREATE TABLE IF NOT EXISTS quick_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        url TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    cols = [r[1] for r in con.execute("PRAGMA table_info(conversations)")]
    if "guest_key" not in cols:
        con.execute("ALTER TABLE conversations ADD COLUMN guest_key TEXT DEFAULT ''")
    if "last_model" not in cols:
        con.execute("ALTER TABLE conversations ADD COLUMN last_model TEXT DEFAULT ''")
    con.execute("""CREATE TABLE IF NOT EXISTS rss_feeds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        url TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        author TEXT NOT NULL,
        title TEXT DEFAULT '',
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    acols = [r[1] for r in con.execute("PRAGMA table_info(announcements)")]
    if "title" not in acols:
        con.execute("ALTER TABLE announcements ADD COLUMN title TEXT DEFAULT ''")
    if "category" not in acols:
        con.execute(
            "ALTER TABLE announcements ADD COLUMN category TEXT DEFAULT 'normal'")
    con.execute("""CREATE TABLE IF NOT EXISTS announcement_reads (
        announcement_id INTEGER NOT NULL,
        reader_key TEXT NOT NULL,
        read_at TEXT NOT NULL,
        PRIMARY KEY(announcement_id, reader_key)
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS feedback (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT DEFAULT '',
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS weather_places (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        lat TEXT NOT NULL,
        lon TEXT NOT NULL,
        region TEXT DEFAULT '',
        created_at TEXT NOT NULL
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS nav_prefs (
        user_id INTEGER PRIMARY KEY,
        hidden TEXT NOT NULL DEFAULT ''
    )""")
    cols = [r[1] for r in con.execute("PRAGMA table_info(messages)")]
    if "model" not in cols:
        con.execute("ALTER TABLE messages ADD COLUMN model TEXT DEFAULT ''")
    if "started_at" not in cols:
        con.execute("ALTER TABLE messages ADD COLUMN started_at REAL DEFAULT 0")
    ucols = [r[1] for r in con.execute("PRAGMA table_info(users)")]
    if "last_seen_at" not in ucols:
        con.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT DEFAULT ''")
    if "passwd_a" not in ucols:
        con.execute("ALTER TABLE users ADD COLUMN passwd_a TEXT DEFAULT ''")
    acols = [r[1] for r in con.execute("PRAGMA table_info(ai_settings)")]
    if "pref_model" not in acols:
        con.execute("ALTER TABLE ai_settings ADD COLUMN pref_model TEXT DEFAULT ''")
    con.execute("""CREATE TABLE IF NOT EXISTS countdowns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        target TEXT NOT NULL,
        repeat TEXT DEFAULT 'none',
        created_at TEXT NOT NULL
    )""")
