"""
Database layer for ESL Feedback Tool.

Tables:
  teachers      - teacher accounts
  essays        - student writing submissions
  feedback      - AI-generated feedback per essay (one row per error category)
  corrections   - teacher overrides/edits on specific feedback items
  preferences   - learned teacher preferences (style, strictness, focus areas)
"""
import sqlite3
import json
import os
from datetime import datetime, timezone


def get_db(db_path=None):
    if db_path is None:
        from config import Config
        db_path = Config.DATABASE
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path=None):
    conn = get_db(db_path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS essays (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL REFERENCES teachers(id),
            student_name TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            level TEXT DEFAULT 'intermediate',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            essay_id INTEGER NOT NULL REFERENCES essays(id) ON DELETE CASCADE,
            error_category TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'medium',
            original_text TEXT,
            corrected_text TEXT,
            explanation TEXT NOT NULL,
            suggestion TEXT NOT NULL,
            teacher_edited INTEGER NOT NULL DEFAULT 0,
            teacher_accepted INTEGER NOT NULL DEFAULT 0,
            teacher_deleted INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS corrections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_id INTEGER NOT NULL REFERENCES feedback(id) ON DELETE CASCADE,
            teacher_id INTEGER NOT NULL REFERENCES teachers(id),
            original_explanation TEXT,
            corrected_explanation TEXT,
            original_suggestion TEXT,
            corrected_suggestion TEXT,
            correction_type TEXT NOT NULL DEFAULT 'edit',
            reason TEXT DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS preferences (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL REFERENCES teachers(id),
            pref_key TEXT NOT NULL,
            pref_value TEXT NOT NULL,
            confidence REAL DEFAULT 1.0,
            times_applied INTEGER DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(teacher_id, pref_key)
        );

        CREATE INDEX IF NOT EXISTS idx_feedback_essay ON feedback(essay_id);
        CREATE INDEX IF NOT EXISTS idx_corrections_teacher ON corrections(teacher_id);
        CREATE INDEX IF NOT EXISTS idx_corrections_type ON corrections(correction_type);
        CREATE INDEX IF NOT EXISTS idx_preferences_teacher ON preferences(teacher_id);
    """)
    conn.commit()
    return conn


def create_teacher(conn, name, email, password_hash=''):
    conn.execute(
        "INSERT INTO teachers (name, email, password_hash) VALUES (?, ?, ?)",
        (name, email, password_hash)
    )
    conn.commit()
    return conn.execute("SELECT * FROM teachers WHERE id = last_insert_rowid()").fetchone()


def create_essay(conn, teacher_id, content, student_name='', title='', level='intermediate'):
    conn.execute(
        "INSERT INTO essays (teacher_id, student_name, title, content, level) VALUES (?, ?, ?, ?, ?)",
        (teacher_id, student_name, title, content, level)
    )
    conn.commit()
    return conn.execute("SELECT * FROM essays WHERE id = last_insert_rowid()").fetchone()


def get_essay(conn, essay_id):
    return conn.execute("SELECT * FROM essays WHERE id = ?", (essay_id,)).fetchone()


def get_teacher_essays(conn, teacher_id, limit=50):
    return conn.execute(
        "SELECT * FROM essays WHERE teacher_id = ? ORDER BY created_at DESC LIMIT ?",
        (teacher_id, limit)
    ).fetchall()


def save_feedback(conn, essay_id, items):
    """items is a list of dicts with keys: error_category, severity, original_text, corrected_text, explanation, suggestion"""
    rows = []
    for item in items:
        conn.execute(
            """INSERT INTO feedback (essay_id, error_category, severity, original_text, corrected_text, explanation, suggestion)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (essay_id, item['error_category'], item.get('severity', 'medium'),
             item.get('original_text', ''), item.get('corrected_text', ''),
             item['explanation'], item['suggestion'])
        )
    conn.commit()


def get_feedback_for_essay(conn, essay_id):
    return conn.execute(
        "SELECT * FROM feedback WHERE essay_id = ? AND teacher_deleted = 0 ORDER BY id",
        (essay_id,)
    ).fetchall()


def update_feedback_item(conn, feedback_id, explanation=None, suggestion=None, accepted=None, deleted=None, teacher_edited=None):
    sets = []
    params = []
    if explanation is not None:
        sets.append("explanation = ?")
        params.append(explanation)
    if suggestion is not None:
        sets.append("suggestion = ?")
        params.append(suggestion)
    if accepted is not None:
        sets.append("teacher_accepted = ?")
        params.append(1 if accepted else 0)
    if deleted is not None:
        sets.append("teacher_deleted = ?")
        params.append(1 if deleted else 0)
    if teacher_edited is not None:
        sets.append("teacher_edited = ?")
        params.append(1 if teacher_edited else 0)
    if not sets:
        return
    params.append(feedback_id)
    conn.execute(f"UPDATE feedback SET {', '.join(sets)} WHERE id = ?", params)
    conn.commit()


def save_correction(conn, feedback_id, teacher_id, correction_data):
    """Store a teacher correction. correction_data dict may include:
    original_explanation, corrected_explanation, original_suggestion, corrected_suggestion, correction_type, reason
    """
    conn.execute(
        """INSERT INTO corrections 
           (feedback_id, teacher_id, original_explanation, corrected_explanation, 
            original_suggestion, corrected_suggestion, correction_type, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (feedback_id, teacher_id,
         correction_data.get('original_explanation', ''),
         correction_data.get('corrected_explanation', ''),
         correction_data.get('original_suggestion', ''),
         correction_data.get('corrected_suggestion', ''),
         correction_data.get('correction_type', 'edit'),
         correction_data.get('reason', ''))
    )
    conn.commit()


def get_corrections(conn, teacher_id, limit=200):
    """Get recent corrections for a teacher to build preference profile."""
    return conn.execute(
        """SELECT c.*, f.error_category FROM corrections c
           JOIN feedback f ON c.feedback_id = f.id
           WHERE c.teacher_id = ? ORDER BY c.created_at DESC LIMIT ?""",
        (teacher_id, limit)
    ).fetchall()


def get_preference(conn, teacher_id, pref_key):
    row = conn.execute(
        "SELECT * FROM preferences WHERE teacher_id = ? AND pref_key = ?",
        (teacher_id, pref_key)
    ).fetchone()
    if row:
        return dict(row)
    return None


def set_preference(conn, teacher_id, pref_key, pref_value, confidence=1.0):
    existing = conn.execute(
        "SELECT id, times_applied FROM preferences WHERE teacher_id = ? AND pref_key = ?",
        (teacher_id, pref_key)
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE preferences SET pref_value = ?, confidence = ?, 
               times_applied = times_applied + 1, updated_at = datetime('now')
               WHERE id = ?""",
            (pref_value, confidence, existing['id'])
        )
    else:
        conn.execute(
            """INSERT INTO preferences (teacher_id, pref_key, pref_value, confidence)
               VALUES (?, ?, ?, ?)""",
            (teacher_id, pref_key, pref_value, confidence)
        )
    conn.commit()


def get_all_preferences(conn, teacher_id):
    rows = conn.execute(
        "SELECT pref_key, pref_value, confidence, times_applied FROM preferences WHERE teacher_id = ?",
        (teacher_id,)
    ).fetchall()
    return {row['pref_key']: dict(row) for row in rows}


if __name__ == '__main__':
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else None
    conn = init_db(path)
    print(f"Database initialized at {db_path or 'data/feedback.db'}")
