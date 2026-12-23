import sqlite3
import time
from pathlib import Path

DB_PATH = Path("gains.db")


def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                access_token TEXT NOT NULL,
                refresh_token TEXT,
                expires_at REAL NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ignored_exercises (
                username TEXT NOT NULL,
                exercise_title TEXT NOT NULL,
                PRIMARY KEY (username, exercise_title)
            )
        """)


def save_session(
    session_id: str,
    username: str,
    access_token: str,
    refresh_token: str | None,
    expires_in: int = 3600,
):
    expires_at = time.time() + expires_in - 60
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO sessions (session_id, username, access_token, refresh_token, expires_at)
            VALUES (?, ?, ?, ?, ?)
        """, (session_id, username, access_token, refresh_token, expires_at))


def get_session(session_id: str) -> dict | None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    return dict(row) if row else None


def delete_session(session_id: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))


def add_ignored_exercise(username: str, exercise_title: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT OR IGNORE INTO ignored_exercises (username, exercise_title)
            VALUES (?, ?)
        """, (username, exercise_title))


def remove_ignored_exercise(username: str, exercise_title: str):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            DELETE FROM ignored_exercises
            WHERE username = ? AND exercise_title = ?
        """, (username, exercise_title))


def get_ignored_exercises(username: str) -> list[str]:
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("""
            SELECT exercise_title FROM ignored_exercises
            WHERE username = ?
            ORDER BY exercise_title
        """, (username,)).fetchall()
    return [r[0] for r in rows]
