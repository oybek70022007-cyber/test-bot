import sqlite3
from datetime import datetime
from contextlib import contextmanager

DB_PATH = "testbot.db"


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                chat_id INTEGER UNIQUE NOT NULL,
                name TEXT NOT NULL,
                surname TEXT NOT NULL,
                username TEXT DEFAULT '',
                registered_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS tests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                code TEXT UNIQUE NOT NULL,
                answers TEXT NOT NULL,
                question_count INTEGER NOT NULL,
                time_limit INTEGER NOT NULL DEFAULT 60,
                created_by INTEGER,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                test_id INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (test_id) REFERENCES tests(id)
            );

            CREATE TABLE IF NOT EXISTS results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                test_id INTEGER NOT NULL,
                session_id INTEGER,
                user_answers TEXT NOT NULL,
                correct INTEGER NOT NULL,
                wrong INTEGER NOT NULL,
                percent INTEGER NOT NULL,
                submitted_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (user_id) REFERENCES users(chat_id),
                FOREIGN KEY (test_id) REFERENCES tests(id)
            );
        """)


# ─── USERS ──────────────────────────────────────────────────────────────────

def add_user(chat_id: int, name: str, surname: str, username: str):
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users (chat_id, name, surname, username) VALUES (?,?,?,?)",
            (chat_id, name, surname, username)
        )


def get_user(chat_id: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return dict(row) if row else None


def get_all_users():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY registered_at DESC").fetchall()
        return [dict(r) for r in rows]


# ─── TESTS ───────────────────────────────────────────────────────────────────

def add_test(name: str, code: str, answers: str, time_limit: int, created_by: int):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO tests (name, code, answers, question_count, time_limit, created_by) "
            "VALUES (?,?,?,?,?,?)",
            (name, code, answers, len(answers), time_limit, created_by)
        )


def get_test_by_code(code: str):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tests WHERE code = ?", (code.upper(),)
        ).fetchone()
        return dict(row) if row else None


def get_all_tests():
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM tests ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


# ─── SESSIONS ────────────────────────────────────────────────────────────────

def create_session(test_id: int, start_time: datetime, end_time: datetime) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO sessions (test_id, start_time, end_time) VALUES (?,?,?)",
            (test_id, start_time.isoformat(), end_time.isoformat())
        )
        return cur.lastrowid


def get_active_session(test_id: int):
    """Returns the most recent session for this test, regardless of time (for checking)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM sessions WHERE test_id = ? ORDER BY start_time DESC LIMIT 1",
            (test_id,)
        ).fetchone()
        return dict(row) if row else None


# ─── RESULTS ─────────────────────────────────────────────────────────────────

def save_result(user_id: int, test_id: int, session_id, user_answers: str,
                correct: int, wrong: int, percent: int):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO results (user_id, test_id, session_id, user_answers, correct, wrong, percent) "
            "VALUES (?,?,?,?,?,?,?)",
            (user_id, test_id, session_id, user_answers, correct, wrong, percent)
        )


def has_attempted(user_id: int, test_id: int, session_id) -> bool:
    with get_conn() as conn:
        if session_id:
            row = conn.execute(
                "SELECT id FROM results WHERE user_id=? AND test_id=? AND session_id=?",
                (user_id, test_id, session_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM results WHERE user_id=? AND test_id=?",
                (user_id, test_id)
            ).fetchone()
        return row is not None


def get_test_results(test_id: int):
    with get_conn() as conn:
        rows = conn.execute("""
            SELECT r.*, u.name, u.surname, u.username
            FROM results r
            JOIN users u ON r.user_id = u.chat_id
            WHERE r.test_id = ?
            ORDER BY r.percent DESC, r.correct DESC
        """, (test_id,)).fetchall()
        return [dict(r) for r in rows]
