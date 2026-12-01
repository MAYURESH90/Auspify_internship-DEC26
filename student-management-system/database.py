"""SQLite access layer. Every query is parameterised."""
import os
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id      TEXT    NOT NULL UNIQUE,
    full_name       TEXT    NOT NULL,
    email           TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    phone           TEXT    NOT NULL,
    gender          TEXT    NOT NULL CHECK (gender IN ('Male', 'Female', 'Other')),
    date_of_birth   TEXT    NOT NULL,
    department      TEXT    NOT NULL,
    semester        INTEGER NOT NULL CHECK (semester BETWEEN 1 AND 8),
    address         TEXT    NOT NULL,
    enrollment_date TEXT    NOT NULL,
    created_at      TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_students_department ON students (department);
CREATE INDEX IF NOT EXISTS idx_students_full_name  ON students (full_name);
"""

FIELDS = ("full_name", "email", "phone", "gender", "date_of_birth",
          "department", "semester", "address", "enrollment_date")


class DuplicateEmailError(Exception):
    """Raised when an email address is already registered."""


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db(app):
    """Create the database folder, file and tables if they do not exist."""
    os.makedirs(os.path.dirname(app.config["DATABASE"]), exist_ok=True)
    connection = sqlite3.connect(app.config["DATABASE"])
    try:
        connection.executescript(SCHEMA)
        connection.commit()
    finally:
        connection.close()


def init_app(app):
    app.teardown_appcontext(close_db)
    init_db(app)


def _like(term):
    """Escape LIKE wildcards so user input is matched literally."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def next_student_id(db, year):
    prefix = f"STU-{year}-"
    row = db.execute(
        "SELECT student_id FROM students WHERE student_id LIKE ? "
        "ORDER BY student_id DESC LIMIT 1", (prefix + "%",)).fetchone()
    number = int(row["student_id"].rsplit("-", 1)[1]) + 1 if row else 1
    return f"{prefix}{number:04d}"


def create_student(data, year):
    """Insert a student with an auto-generated ID and return the new row."""
    db = get_db()
    for _attempt in range(3):
        student_id = next_student_id(db, year)
        try:
            with db:
                cursor = db.execute(
                    "INSERT INTO students (student_id, full_name, email, phone, gender, "
                    "date_of_birth, department, semester, address, enrollment_date) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (student_id, *(data[f] for f in FIELDS)))
            return get_student(cursor.lastrowid)
        except sqlite3.IntegrityError as error:
            if "email" in str(error):
                raise DuplicateEmailError(data["email"]) from error
            # student_id collision (concurrent insert): retry with a fresh ID
    raise RuntimeError("Could not generate a unique student ID.")


def get_student(pk):
    return get_db().execute("SELECT * FROM students WHERE id = ?", (pk,)).fetchone()


def email_exists(email, exclude_pk=None):
    row = get_db().execute(
        "SELECT 1 FROM students WHERE email = ? AND id IS NOT ?",
        (email, exclude_pk)).fetchone()
    return row is not None


def update_student(pk, data):
    db = get_db()
    try:
        with db:
            cursor = db.execute(
                "UPDATE students SET full_name = ?, email = ?, phone = ?, gender = ?, "
                "date_of_birth = ?, department = ?, semester = ?, address = ?, "
                "enrollment_date = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (*(data[f] for f in FIELDS), pk))
    except sqlite3.IntegrityError as error:
        raise DuplicateEmailError(data["email"]) from error
    return cursor.rowcount > 0


def delete_student(pk):
    db = get_db()
    with db:
        cursor = db.execute("DELETE FROM students WHERE id = ?", (pk,))
    return cursor.rowcount > 0


def list_students(query="", department=""):
    sql, params = "SELECT * FROM students WHERE 1 = 1", []
    if query:
        sql += (" AND (full_name LIKE ? ESCAPE '\\' OR student_id LIKE ? ESCAPE '\\'"
                " OR email LIKE ? ESCAPE '\\')")
        params += [_like(query)] * 3
    if department:
        sql += " AND department = ?"
        params.append(department)
    sql += " ORDER BY created_at DESC, id DESC"
    return get_db().execute(sql, params).fetchall()


def recent_students(limit=5):
    return get_db().execute(
        "SELECT * FROM students ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)).fetchall()


def dashboard_stats():
    db = get_db()
    total = db.execute("SELECT COUNT(*) FROM students").fetchone()[0]
    this_month = db.execute(
        "SELECT COUNT(*) FROM students WHERE created_at >= date('now', 'start of month')"
    ).fetchone()[0]
    by_department = db.execute(
        "SELECT department, COUNT(*) AS total FROM students "
        "GROUP BY department ORDER BY total DESC, department").fetchall()
    return {"total": total, "this_month": this_month, "by_department": by_department}
