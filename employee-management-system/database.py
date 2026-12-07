"""SQLite data-access layer for the Employee Management System.

Every query is parameterised. The only text interpolated into SQL is column
names and sort directions chosen from the fixed whitelists defined here.
Multi-step changes run inside ``with db:`` so they commit or roll back together.
"""
import math
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from flask import current_app, g
from werkzeug.security import generate_password_hash

from validators import EMPLOYMENT_STATUSES, EMPLOYMENT_TYPES, GENDERS, parse_date

DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "Admin@123"


def _sql_list(values):
    return ", ".join(f"'{value}'" for value in values)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS departments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    department_id      TEXT NOT NULL UNIQUE,
    department_name    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description        TEXT,
    department_head_id INTEGER REFERENCES employees (id) ON DELETE SET NULL,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS employees (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id       TEXT NOT NULL UNIQUE,
    first_name        TEXT NOT NULL,
    last_name         TEXT NOT NULL,
    email             TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone             TEXT NOT NULL,
    gender            TEXT CHECK (gender IS NULL OR gender IN ({_sql_list(GENDERS)})),
    date_of_birth     TEXT,
    address           TEXT NOT NULL,
    department_id     INTEGER NOT NULL REFERENCES departments (id) ON DELETE RESTRICT,
    designation       TEXT NOT NULL,
    joining_date      TEXT NOT NULL,
    employment_type   TEXT NOT NULL CHECK (employment_type IN ({_sql_list(EMPLOYMENT_TYPES)})),
    employment_status TEXT NOT NULL CHECK (employment_status IN ({_sql_list(EMPLOYMENT_STATUSES)})),
    manager_id        INTEGER REFERENCES employees (id) ON DELETE SET NULL,
    basic_salary      REAL CHECK (basic_salary IS NULL OR basic_salary >= 0),
    is_archived       INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS employee_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id   INTEGER NOT NULL REFERENCES employees (id) ON DELETE RESTRICT,
    action_type   TEXT NOT NULL,
    field_changed TEXT,
    old_value     TEXT,
    new_value     TEXT,
    changed_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_employees_department ON employees (department_id);
CREATE INDEX IF NOT EXISTS idx_employees_status     ON employees (employment_status);
CREATE INDEX IF NOT EXISTS idx_employees_type       ON employees (employment_type);
CREATE INDEX IF NOT EXISTS idx_employees_joining    ON employees (joining_date);
CREATE INDEX IF NOT EXISTS idx_employees_archived   ON employees (is_archived);
CREATE INDEX IF NOT EXISTS idx_employees_manager    ON employees (manager_id);
CREATE INDEX IF NOT EXISTS idx_employees_name       ON employees (last_name, first_name);
CREATE INDEX IF NOT EXISTS idx_history_employee     ON employee_history (employee_id, id);

CREATE TRIGGER IF NOT EXISTS employee_history_no_update
BEFORE UPDATE ON employee_history
BEGIN
    SELECT RAISE(ABORT, 'Employee history is read-only');
END;

CREATE TRIGGER IF NOT EXISTS employee_history_no_delete
BEFORE DELETE ON employee_history
BEGIN
    SELECT RAISE(ABORT, 'Employee history is read-only');
END;
"""

EMPLOYEE_FIELDS = (
    "first_name", "last_name", "email", "phone", "gender", "date_of_birth", "address",
    "department_id", "designation", "joining_date", "employment_type", "employment_status",
    "manager_id", "basic_salary",
)
FIELD_LABELS = {
    "first_name": "First name", "last_name": "Last name", "email": "Email", "phone": "Phone",
    "gender": "Gender", "date_of_birth": "Date of birth", "address": "Address",
    "department_id": "Department", "designation": "Designation", "joining_date": "Date of joining",
    "employment_type": "Employment type", "employment_status": "Employment status",
    "manager_id": "Reporting manager", "basic_salary": "Basic salary",
}

EMPLOYEE_SELECT = """
SELECT e.*, e.first_name || ' ' || e.last_name AS full_name,
       d.department_name, d.department_id AS department_code,
       m.employee_id AS manager_code, m.first_name || ' ' || m.last_name AS manager_name
FROM employees e
JOIN departments d ON d.id = e.department_id
LEFT JOIN employees m ON m.id = e.manager_id
"""

DEPARTMENT_SELECT = """
SELECT d.*, h.employee_id AS head_code, h.first_name || ' ' || h.last_name AS head_name,
       (SELECT COUNT(*) FROM employees e WHERE e.department_id = d.id AND e.is_archived = 0) AS employee_count,
       (SELECT COUNT(*) FROM employees e WHERE e.department_id = d.id AND e.is_archived = 1) AS archived_count
FROM departments d
LEFT JOIN employees h ON h.id = d.department_head_id
"""

SEARCH_COLUMNS = ("e.first_name || ' ' || e.last_name", "e.employee_id", "e.email", "e.phone", "e.designation")
SORT_COLUMNS = {
    "name": "e.first_name COLLATE NOCASE {d}, e.last_name COLLATE NOCASE {d}",
    "employee_id": "e.id {d}",
    "joining_date": "e.joining_date {d}, e.id {d}",
    "department": "d.department_name COLLATE NOCASE {d}, e.first_name COLLATE NOCASE ASC",
    "designation": "e.designation COLLATE NOCASE {d}, e.first_name COLLATE NOCASE ASC",
    "status": "e.employment_status {d}, e.first_name COLLATE NOCASE ASC",
}


# --------------------------------------------------------------------------- connection
def timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def get_db():
    """Return the request-scoped connection, opening it on first use."""
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exception=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_db(path, admin_password=DEFAULT_ADMIN_PASSWORD):
    """Create the schema if needed and make sure an administrator account exists."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = connect(path)
    try:
        connection.executescript(SCHEMA)
        with connection:
            if connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
                connection.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (DEFAULT_ADMIN_USERNAME, generate_password_hash(admin_password), timestamp()),
                )
    finally:
        connection.close()


# --------------------------------------------------------------------------- pagination
@dataclass(frozen=True)
class Page:
    page: int
    pages: int
    total: int
    per_page: int

    @property
    def has_prev(self):
        return self.page > 1

    @property
    def has_next(self):
        return self.page < self.pages

    @property
    def first_item(self):
        return 0 if self.total == 0 else (self.page - 1) * self.per_page + 1

    @property
    def last_item(self):
        return min(self.total, self.page * self.per_page)

    @property
    def window(self):
        """Page numbers to display, with ``None`` marking a gap."""
        numbers = sorted({1, self.pages} | set(range(max(1, self.page - 2), min(self.pages, self.page + 2) + 1)))
        result, previous = [], 0
        for number in numbers:
            if number - previous > 1:
                result.append(None)
            result.append(number)
            previous = number
        return result


def make_page(total, page, per_page):
    pages = max(1, math.ceil(total / per_page))
    return Page(min(max(page or 1, 1), pages), pages, total, per_page)


# --------------------------------------------------------------------------- employees: reading
def _like(term):
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def build_employee_filter(args):
    """Translate search/filter arguments into a WHERE clause and its parameters."""
    clauses = ["e.is_archived = ?"]
    params = [1 if args.get("archived") == "1" else 0]

    term = (args.get("q") or "").strip()
    if term:
        clauses.append("(" + " OR ".join(f"{column} LIKE ? ESCAPE '\\'" for column in SEARCH_COLUMNS) + ")")
        params.extend([_like(term)] * len(SEARCH_COLUMNS))

    department = (args.get("department") or "").strip()
    if department.isdigit():
        clauses.append("e.department_id = ?")
        params.append(int(department))
    if args.get("status") in EMPLOYMENT_STATUSES:
        clauses.append("e.employment_status = ?")
        params.append(args["status"])
    if args.get("employment_type") in EMPLOYMENT_TYPES:
        clauses.append("e.employment_type = ?")
        params.append(args["employment_type"])
    for key, operator in (("joined_from", ">="), ("joined_to", "<=")):
        parsed = parse_date(args.get(key) or "")
        if parsed:
            clauses.append(f"e.joining_date {operator} ?")
            params.append(parsed.isoformat())
    return " AND ".join(clauses), params


def order_clause(sort, direction):
    template = SORT_COLUMNS.get(sort, SORT_COLUMNS["name"])
    return template.format(d="DESC" if direction == "desc" else "ASC")


def search_employees(db, args, page=1, per_page=10):
    """Return one page of employees matching ``args`` plus pagination details."""
    where, params = build_employee_filter(args)
    total = db.execute(f"SELECT COUNT(*) FROM employees e WHERE {where}", params).fetchone()[0]
    pagination = make_page(total, page, per_page)
    rows = db.execute(
        f"{EMPLOYEE_SELECT} WHERE {where} ORDER BY {order_clause(args.get('sort'), args.get('dir'))} "
        "LIMIT ? OFFSET ?",
        params + [per_page, (pagination.page - 1) * per_page],
    ).fetchall()
    return rows, pagination


def fetch_employees(db, args, sort="name", direction="asc"):
    """Return every employee matching ``args`` (used by reports)."""
    where, params = build_employee_filter(args)
    return db.execute(
        f"{EMPLOYEE_SELECT} WHERE {where} ORDER BY {order_clause(sort, direction)}", params
    ).fetchall()


def get_employee(db, pk):
    return db.execute(f"{EMPLOYEE_SELECT} WHERE e.id = ?", (pk,)).fetchone()


def list_employee_options(db, exclude_pk=None):
    """Active (non-archived) employees for manager and department-head drop-downs."""
    sql = ("SELECT id, employee_id, first_name || ' ' || last_name AS full_name "
           "FROM employees WHERE is_archived = 0")
    params = []
    if exclude_pk is not None:
        sql, params = sql + " AND id != ?", [exclude_pk]
    return db.execute(sql + " ORDER BY first_name COLLATE NOCASE, last_name COLLATE NOCASE", params).fetchall()


def direct_reports(db, pk):
    return db.execute(
        f"{EMPLOYEE_SELECT} WHERE e.manager_id = ? AND e.is_archived = 0 "
        "ORDER BY e.first_name COLLATE NOCASE", (pk,)
    ).fetchall()


# --------------------------------------------------------------------------- employees: writing
def record_history(db, employee_pk, action, field=None, old=None, new=None):
    db.execute(
        "INSERT INTO employee_history (employee_id, action_type, field_changed, old_value, new_value, changed_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (employee_pk, action, field, old, new, timestamp()),
    )


def _history_value(db, field, value):
    if value is None or value == "":
        return None
    if field == "department_id":
        row = db.execute("SELECT department_name FROM departments WHERE id = ?", (value,)).fetchone()
        return row["department_name"] if row else str(value)
    if field == "manager_id":
        row = db.execute(
            "SELECT employee_id, first_name || ' ' || last_name AS full_name FROM employees WHERE id = ?", (value,)
        ).fetchone()
        return f"{row['employee_id']} - {row['full_name']}" if row else str(value)
    if field == "basic_salary":
        return f"{float(value):,.2f}"
    return str(value)


def create_employee(db, data):
    """Insert an employee, generate its Employee ID and log the creation atomically."""
    columns = ", ".join(EMPLOYEE_FIELDS)
    placeholders = ", ".join("?" for _ in EMPLOYEE_FIELDS)
    now = timestamp()
    with db:
        cursor = db.execute(
            f"INSERT INTO employees (employee_id, {columns}, created_at, updated_at) "
            f"VALUES (?, {placeholders}, ?, ?)",
            (f"PENDING-{uuid.uuid4().hex}", *(data[f] for f in EMPLOYEE_FIELDS), now, now),
        )
        pk = cursor.lastrowid
        db.execute("UPDATE employees SET employee_id = ? WHERE id = ?", (f"EMP{pk:04d}", pk))
        record_history(db, pk, "CREATED")
    return pk


def update_employee(db, pk, data):
    """Apply changes and log one history row per changed field. Returns the changed field names."""
    with db:
        old = db.execute("SELECT * FROM employees WHERE id = ?", (pk,)).fetchone()
        if old is None:
            raise LookupError("Employee not found")
        changes = [f for f in EMPLOYEE_FIELDS if old[f] != data[f]]
        if not changes:
            return []
        assignments = ", ".join(f"{field} = ?" for field in changes)
        db.execute(
            f"UPDATE employees SET {assignments}, updated_at = ? WHERE id = ?",
            (*(data[f] for f in changes), timestamp(), pk),
        )
        for field in changes:
            record_history(db, pk, "UPDATED", FIELD_LABELS[field],
                           _history_value(db, field, old[field]), _history_value(db, field, data[field]))
    return changes


def archive_employee(db, pk):
    """Soft-delete an employee: hide the record, keep history and detach dependants."""
    with db:
        employee = db.execute("SELECT id, is_archived FROM employees WHERE id = ?", (pk,)).fetchone()
        if employee is None:
            raise LookupError("Employee not found")
        if employee["is_archived"]:
            return False
        now = timestamp()
        db.execute("UPDATE employees SET is_archived = 1, updated_at = ? WHERE id = ?", (now, pk))
        record_history(db, pk, "ARCHIVED", "Record", "Active record", "Archived")
        label = _history_value(db, "manager_id", pk)
        for report in db.execute("SELECT id FROM employees WHERE manager_id = ?", (pk,)).fetchall():
            db.execute("UPDATE employees SET manager_id = NULL, updated_at = ? WHERE id = ?", (now, report["id"]))
            record_history(db, report["id"], "UPDATED", FIELD_LABELS["manager_id"], label, None)
        db.execute("UPDATE departments SET department_head_id = NULL, updated_at = ? WHERE department_head_id = ?",
                   (now, pk))
    return True


def restore_employee(db, pk):
    with db:
        employee = db.execute("SELECT id, is_archived FROM employees WHERE id = ?", (pk,)).fetchone()
        if employee is None:
            raise LookupError("Employee not found")
        if not employee["is_archived"]:
            return False
        db.execute("UPDATE employees SET is_archived = 0, updated_at = ? WHERE id = ?", (timestamp(), pk))
        record_history(db, pk, "RESTORED", "Record", "Archived", "Active record")
    return True


def employee_history(db, pk, page=1, per_page=15):
    total = db.execute("SELECT COUNT(*) FROM employee_history WHERE employee_id = ?", (pk,)).fetchone()[0]
    pagination = make_page(total, page, per_page)
    rows = db.execute(
        "SELECT * FROM employee_history WHERE employee_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (pk, per_page, (pagination.page - 1) * per_page),
    ).fetchall()
    return rows, pagination


# --------------------------------------------------------------------------- departments
def all_departments(db):
    return db.execute(
        "SELECT id, department_id, department_name FROM departments ORDER BY department_name COLLATE NOCASE"
    ).fetchall()


def list_departments(db, term=""):
    sql, params = DEPARTMENT_SELECT, []
    term = (term or "").strip()
    if term:
        sql += (" WHERE d.department_id LIKE ? ESCAPE '\\' OR d.department_name LIKE ? ESCAPE '\\' "
                "OR (h.first_name || ' ' || h.last_name) LIKE ? ESCAPE '\\' OR h.employee_id LIKE ? ESCAPE '\\'")
        params = [_like(term)] * 4
    return db.execute(sql + " ORDER BY d.department_name COLLATE NOCASE", params).fetchall()


def get_department(db, pk):
    return db.execute(f"{DEPARTMENT_SELECT} WHERE d.id = ?", (pk,)).fetchone()


def department_employees(db, pk):
    return db.execute(
        f"{EMPLOYEE_SELECT} WHERE e.department_id = ? AND e.is_archived = 0 ORDER BY e.first_name COLLATE NOCASE",
        (pk,),
    ).fetchall()


def create_department(db, data):
    now = timestamp()
    with db:
        cursor = db.execute(
            "INSERT INTO departments (department_id, department_name, description, department_head_id, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (f"PENDING-{uuid.uuid4().hex}", data["department_name"], data["description"],
             data["department_head_id"], now, now),
        )
        pk = cursor.lastrowid
        db.execute("UPDATE departments SET department_id = ? WHERE id = ?", (f"DEP{pk:03d}", pk))
    return pk


def update_department(db, pk, data):
    with db:
        db.execute(
            "UPDATE departments SET department_name = ?, description = ?, department_head_id = ?, "
            "updated_at = ? WHERE id = ?",
            (data["department_name"], data["description"], data["department_head_id"], timestamp(), pk),
        )


def delete_department(db, pk):
    """Delete a department only when no employee (including archived) is assigned to it."""
    with db:
        assigned = db.execute("SELECT COUNT(*) FROM employees WHERE department_id = ?", (pk,)).fetchone()[0]
        if assigned:
            return False, assigned
        db.execute("DELETE FROM departments WHERE id = ?", (pk,))
    return True, 0


def reassign_department_employees(db, source_pk, target_pk):
    """Move every employee (including archived) from one department to another."""
    with db:
        source = db.execute("SELECT department_name FROM departments WHERE id = ?", (source_pk,)).fetchone()
        target = db.execute("SELECT department_name FROM departments WHERE id = ?", (target_pk,)).fetchone()
        employees = db.execute("SELECT id FROM employees WHERE department_id = ?", (source_pk,)).fetchall()
        now = timestamp()
        for employee in employees:
            db.execute("UPDATE employees SET department_id = ?, updated_at = ? WHERE id = ?",
                       (target_pk, now, employee["id"]))
            record_history(db, employee["id"], "UPDATED", FIELD_LABELS["department_id"],
                           source["department_name"], target["department_name"])
    return len(employees)


# --------------------------------------------------------------------------- dashboard and settings
def dashboard_stats(db):
    by_status = {status: 0 for status in EMPLOYMENT_STATUSES}
    for row in db.execute(
        "SELECT employment_status, COUNT(*) AS n FROM employees WHERE is_archived = 0 GROUP BY employment_status"
    ):
        by_status[row["employment_status"]] = row["n"]
    cutoff = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    recent = db.execute(
        "SELECT COUNT(*) FROM employees WHERE is_archived = 0 AND created_at >= ?", (cutoff,)
    ).fetchone()[0]
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "departments": db.execute("SELECT COUNT(*) FROM departments").fetchone()[0],
        "recent": recent,
    }


def department_distribution(db):
    return db.execute(
        "SELECT d.department_name, COUNT(e.id) AS employee_count FROM departments d "
        "LEFT JOIN employees e ON e.department_id = d.id AND e.is_archived = 0 "
        "GROUP BY d.id ORDER BY employee_count DESC, d.department_name COLLATE NOCASE"
    ).fetchall()


def recent_registrations(db, limit=5):
    return db.execute(
        f"{EMPLOYEE_SELECT} WHERE e.is_archived = 0 ORDER BY e.created_at DESC, e.id DESC LIMIT ?", (limit,)
    ).fetchall()


def recent_updates(db, limit=6):
    return db.execute(
        "SELECT e.id, e.employee_id AS employee_code, e.first_name || ' ' || e.last_name AS full_name, "
        "h.action_type, h.changed_at, GROUP_CONCAT(h.field_changed, ', ') AS fields "
        "FROM employee_history h JOIN employees e ON e.id = h.employee_id "
        "WHERE h.action_type <> 'CREATED' "
        "GROUP BY h.employee_id, h.changed_at, h.action_type "
        "ORDER BY h.changed_at DESC, MAX(h.id) DESC LIMIT ?", (limit,)
    ).fetchall()


def system_overview(db):
    count = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "employees": count("SELECT COUNT(*) FROM employees WHERE is_archived = 0"),
        "archived": count("SELECT COUNT(*) FROM employees WHERE is_archived = 1"),
        "departments": count("SELECT COUNT(*) FROM departments"),
        "history": count("SELECT COUNT(*) FROM employee_history"),
    }


# --------------------------------------------------------------------------- users
def get_user_by_id(db, pk):
    return db.execute("SELECT id, username FROM users WHERE id = ?", (pk,)).fetchone()


def get_user_by_username(db, username):
    return db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def set_password(db, pk, password):
    with db:
        db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(password), pk))
