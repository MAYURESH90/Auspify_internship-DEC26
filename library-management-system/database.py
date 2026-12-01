"""SQLite data layer for the Library Management System.

All SQL lives here. Every value reaches SQLite through bound parameters, and
the only strings interpolated into SQL are internal constants (column lists,
ORDER BY clauses) that never come from user input.

Connections run in autocommit mode (``isolation_level=None``) and multi-step
operations use the :func:`transaction` context manager, which wraps them in an
explicit ``BEGIN IMMEDIATE`` ... ``COMMIT``/``ROLLBACK`` so they are atomic.
"""
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "database", "library.db")
PER_PAGE = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id            TEXT    NOT NULL UNIQUE,
    isbn               TEXT    NOT NULL UNIQUE,
    title              TEXT    NOT NULL,
    author             TEXT    NOT NULL,
    publisher          TEXT    NOT NULL DEFAULT '',
    category           TEXT    NOT NULL,
    publication_year   INTEGER,
    total_quantity     INTEGER NOT NULL CHECK (total_quantity >= 0),
    available_quantity INTEGER NOT NULL,
    shelf_location     TEXT    NOT NULL DEFAULT '',
    date_added         TEXT    NOT NULL,
    CHECK (available_quantity >= 0 AND available_quantity <= total_quantity)
);

CREATE TABLE IF NOT EXISTS members (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id         TEXT NOT NULL UNIQUE,
    full_name         TEXT NOT NULL,
    email             TEXT NOT NULL UNIQUE COLLATE NOCASE,
    phone             TEXT NOT NULL,
    address           TEXT NOT NULL DEFAULT '',
    registration_date TEXT NOT NULL
);

-- book_code / member_code and the title / name snapshots keep the history
-- readable if a book or member is deleted later (the foreign key is then
-- set to NULL instead of destroying the transaction record).
CREATE TABLE IF NOT EXISTS transactions (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id       TEXT NOT NULL UNIQUE,
    book_id              INTEGER REFERENCES books(id)   ON DELETE SET NULL,
    member_id            INTEGER REFERENCES members(id) ON DELETE SET NULL,
    book_code            TEXT NOT NULL,
    book_title_snapshot  TEXT NOT NULL,
    member_code          TEXT NOT NULL,
    member_name_snapshot TEXT NOT NULL,
    issue_date           TEXT NOT NULL,
    due_date             TEXT NOT NULL,
    return_date          TEXT,
    status               TEXT NOT NULL DEFAULT 'Issued'
                         CHECK (status IN ('Issued', 'Returned')),
    CHECK (due_date >= issue_date),
    CHECK ((status = 'Issued'   AND return_date IS NULL) OR
           (status = 'Returned' AND return_date IS NOT NULL))
);

-- A member can hold only one active loan of the same book.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_loan
    ON transactions(book_id, member_id) WHERE status = 'Issued';
CREATE INDEX IF NOT EXISTS idx_transactions_status ON transactions(status, due_date);
CREATE INDEX IF NOT EXISTS idx_books_category ON books(category);

DROP VIEW IF EXISTS transaction_details;
CREATE VIEW transaction_details AS
SELECT t.id,
       t.transaction_id,
       t.book_code,
       COALESCE(b.title, t.book_title_snapshot)    AS book_title,
       t.member_code,
       COALESCE(m.full_name, t.member_name_snapshot) AS member_name,
       t.issue_date,
       t.due_date,
       t.return_date,
       t.status,
       CASE WHEN t.status = 'Issued' AND t.due_date < date('now', 'localtime')
            THEN 'Overdue' ELSE t.status END AS display_status,
       CASE WHEN t.status = 'Issued' AND t.due_date < date('now', 'localtime')
            THEN CAST(julianday(date('now', 'localtime')) - julianday(t.due_date) AS INTEGER)
            ELSE 0 END AS days_overdue
FROM transactions t
LEFT JOIN books   b ON b.id = t.book_id
LEFT JOIN members m ON m.id = t.member_id;
"""


class LibraryError(Exception):
    """A business rule or constraint prevented the requested operation."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


# --------------------------------------------------------------------------
# Connection management
# --------------------------------------------------------------------------
def get_connection(db_path=None):
    conn = sqlite3.connect(db_path or DEFAULT_DB_PATH, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path=None):
    """Create the database file and all tables if they do not exist yet."""
    path = db_path or DEFAULT_DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = get_connection(path)
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def transaction(conn):
    """Run a block atomically: commit on success, roll back on any error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def _integrity_error(exc):
    message = str(exc)
    if "books.isbn" in message:
        return LibraryError("A book with this ISBN already exists.", "isbn")
    if "members.email" in message:
        return LibraryError("A member with this email address is already registered.", "email")
    if "uq_active_loan" in message or "transactions.book_id" in message:
        return LibraryError("This member already has a copy of this book on loan.")
    if "CHECK constraint failed" in message:
        return LibraryError("The values entered break an inventory or date rule. "
                            "Check the quantities and dates.")
    return LibraryError("The change was rejected because it conflicts with existing records.")


def today_iso():
    return date.today().isoformat()


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _like(term):
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _paginate(conn, select_sql, from_sql, where_sql, params, order_sql, page, per_page=PER_PAGE):
    total = conn.execute(f"SELECT COUNT(*) FROM {from_sql} {where_sql}", params).fetchone()[0]
    pages = max(1, -(-total // per_page))
    page = min(max(page, 1), pages)
    rows = conn.execute(
        f"SELECT {select_sql} FROM {from_sql} {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    return {"items": rows, "total": total, "page": page, "pages": pages, "per_page": per_page}


def _where(clauses):
    return "WHERE " + " AND ".join(clauses) if clauses else ""


# --------------------------------------------------------------------------
# Books
# --------------------------------------------------------------------------
def list_books(conn, query="", category="", availability="", page=1, per_page=PER_PAGE):
    clauses, params = [], []
    if query:
        stripped = query.replace("-", "").replace(" ", "")
        clauses.append("(book_id LIKE ? ESCAPE '\\' OR isbn LIKE ? ESCAPE '\\' "
                       "OR title LIKE ? ESCAPE '\\' OR author LIKE ? ESCAPE '\\')")
        params += [_like(query), _like(stripped or query), _like(query), _like(query)]
    if category:
        clauses.append("category = ?")
        params.append(category)
    if availability == "available":
        clauses.append("available_quantity > 0")
    elif availability == "unavailable":
        clauses.append("available_quantity = 0")
    return _paginate(conn, "*", "books", _where(clauses), params, "id DESC", page, per_page)


def get_book(conn, book_code):
    return conn.execute("SELECT * FROM books WHERE book_id = ?", (book_code,)).fetchone()


def get_categories(conn):
    rows = conn.execute("SELECT DISTINCT category FROM books ORDER BY category COLLATE NOCASE")
    return [r["category"] for r in rows]


def recent_books(conn, limit=5):
    return conn.execute("SELECT * FROM books ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def issuable_books(conn):
    return conn.execute(
        "SELECT * FROM books WHERE available_quantity > 0 ORDER BY title COLLATE NOCASE"
    ).fetchall()


def create_book(conn, data):
    """Insert a book and return its generated Book ID (e.g. BK-0007)."""
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO books (book_id, isbn, title, author, publisher, category, "
                "publication_year, total_quantity, available_quantity, shelf_location, date_added) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"tmp-{uuid.uuid4().hex}", data["isbn"], data["title"], data["author"],
                 data["publisher"], data["category"], data["publication_year"],
                 data["total_quantity"], data["total_quantity"], data["shelf_location"],
                 today_iso()),
            )
            code = f"BK-{cur.lastrowid:04d}"
            conn.execute("UPDATE books SET book_id = ? WHERE id = ?", (code, cur.lastrowid))
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc
    return code


def update_book(conn, book_code, data):
    """Update a book. Available quantity is recalculated from active loans."""
    try:
        with transaction(conn):
            book = conn.execute("SELECT id FROM books WHERE book_id = ?", (book_code,)).fetchone()
            if book is None:
                raise LibraryError("Book not found.")
            issued = conn.execute(
                "SELECT COUNT(*) FROM transactions WHERE book_id = ? AND status = 'Issued'",
                (book["id"],),
            ).fetchone()[0]
            if data["total_quantity"] < issued:
                raise LibraryError(
                    f"Total quantity cannot be lower than the {issued} cop"
                    f"{'y' if issued == 1 else 'ies'} currently issued.", "total_quantity")
            conn.execute(
                "UPDATE books SET isbn = ?, title = ?, author = ?, publisher = ?, category = ?, "
                "publication_year = ?, total_quantity = ?, available_quantity = ?, "
                "shelf_location = ? WHERE id = ?",
                (data["isbn"], data["title"], data["author"], data["publisher"],
                 data["category"], data["publication_year"], data["total_quantity"],
                 data["total_quantity"] - issued, data["shelf_location"], book["id"]),
            )
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc


def delete_book(conn, book_code):
    with transaction(conn):
        book = conn.execute("SELECT id, title FROM books WHERE book_id = ?", (book_code,)).fetchone()
        if book is None:
            raise LibraryError("Book not found.")
        active = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE book_id = ? AND status = 'Issued'",
            (book["id"],),
        ).fetchone()[0]
        if active:
            raise LibraryError(
                f"“{book['title']}” cannot be deleted because {active} cop"
                f"{'y is' if active == 1 else 'ies are'} still issued. Return it first.")
        conn.execute("DELETE FROM books WHERE id = ?", (book["id"],))
    return book["title"]


# --------------------------------------------------------------------------
# Members
# --------------------------------------------------------------------------
_MEMBER_SELECT = ("m.*, (SELECT COUNT(*) FROM transactions t "
                  "WHERE t.member_id = m.id AND t.status = 'Issued') AS active_loans")


def list_members(conn, query="", page=1, per_page=PER_PAGE):
    clauses, params = [], []
    if query:
        clauses.append("(m.member_id LIKE ? ESCAPE '\\' OR m.full_name LIKE ? ESCAPE '\\' "
                       "OR m.email LIKE ? ESCAPE '\\' OR m.phone LIKE ? ESCAPE '\\')")
        params += [_like(query)] * 4
    return _paginate(conn, _MEMBER_SELECT, "members m", _where(clauses), params, "m.id DESC",
                     page, per_page)


def get_member(conn, member_code):
    return conn.execute(
        f"SELECT {_MEMBER_SELECT} FROM members m WHERE m.member_id = ?", (member_code,)
    ).fetchone()


def all_members(conn):
    return conn.execute(
        f"SELECT {_MEMBER_SELECT} FROM members m ORDER BY m.full_name COLLATE NOCASE"
    ).fetchall()


def create_member(conn, data):
    try:
        with transaction(conn):
            cur = conn.execute(
                "INSERT INTO members (member_id, full_name, email, phone, address, registration_date) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (f"tmp-{uuid.uuid4().hex}", data["full_name"], data["email"], data["phone"],
                 data["address"], today_iso()),
            )
            code = f"MEM-{cur.lastrowid:04d}"
            conn.execute("UPDATE members SET member_id = ? WHERE id = ?", (code, cur.lastrowid))
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc
    return code


def update_member(conn, member_code, data):
    try:
        with transaction(conn):
            cur = conn.execute(
                "UPDATE members SET full_name = ?, email = ?, phone = ?, address = ? "
                "WHERE member_id = ?",
                (data["full_name"], data["email"], data["phone"], data["address"], member_code),
            )
            if cur.rowcount != 1:
                raise LibraryError("Member not found.")
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc


def delete_member(conn, member_code):
    with transaction(conn):
        member = conn.execute(
            "SELECT id, full_name FROM members WHERE member_id = ?", (member_code,)
        ).fetchone()
        if member is None:
            raise LibraryError("Member not found.")
        active = conn.execute(
            "SELECT COUNT(*) FROM transactions WHERE member_id = ? AND status = 'Issued'",
            (member["id"],),
        ).fetchone()[0]
        if active:
            raise LibraryError(
                f"{member['full_name']} cannot be deleted because they still have {active} "
                f"issued book{'' if active == 1 else 's'}. Record the return first.")
        conn.execute("DELETE FROM members WHERE id = ?", (member["id"],))
    return member["full_name"]


# --------------------------------------------------------------------------
# Issue and return (atomic)
# --------------------------------------------------------------------------
def next_transaction_code(conn):
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'transactions'").fetchone()
    return f"TXN-{(row['seq'] if row else 0) + 1:05d}"


def issue_book(conn, book_code, member_code, issue_date, due_date):
    """Issue one copy of a book to a member. Returns the new Transaction ID.

    The stock decrement and the transaction insert succeed or fail together.
    """
    try:
        with transaction(conn):
            book = conn.execute(
                "SELECT id, book_id, title, available_quantity FROM books WHERE book_id = ?",
                (book_code,)).fetchone()
            if book is None:
                raise LibraryError("The selected book does not exist.", "book_id")
            member = conn.execute(
                "SELECT id, member_id, full_name FROM members WHERE member_id = ?",
                (member_code,)).fetchone()
            if member is None:
                raise LibraryError("The selected member does not exist.", "member_id")
            if book["available_quantity"] < 1:
                raise LibraryError(f"No copies of “{book['title']}” are currently available.",
                                   "book_id")
            already = conn.execute(
                "SELECT 1 FROM transactions WHERE book_id = ? AND member_id = ? "
                "AND status = 'Issued'", (book["id"], member["id"])).fetchone()
            if already:
                raise LibraryError(f"{member['full_name']} already has a copy of "
                                   f"“{book['title']}” on loan.", "book_id")
            updated = conn.execute(
                "UPDATE books SET available_quantity = available_quantity - 1 "
                "WHERE id = ? AND available_quantity > 0", (book["id"],))
            if updated.rowcount != 1:
                raise LibraryError("No copies are currently available.", "book_id")
            cur = conn.execute(
                "INSERT INTO transactions (transaction_id, book_id, member_id, book_code, "
                "book_title_snapshot, member_code, member_name_snapshot, issue_date, due_date, "
                "status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Issued')",
                (f"tmp-{uuid.uuid4().hex}", book["id"], member["id"], book["book_id"],
                 book["title"], member["member_id"], member["full_name"], issue_date, due_date),
            )
            code = f"TXN-{cur.lastrowid:05d}"
            conn.execute("UPDATE transactions SET transaction_id = ? WHERE id = ?",
                         (code, cur.lastrowid))
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc
    return code


def return_book(conn, transaction_code, return_date=None):
    """Record a return and put the copy back in stock, atomically."""
    return_date = return_date or today_iso()
    try:
        with transaction(conn):
            txn = conn.execute(
                "SELECT id, book_id, status, issue_date FROM transactions WHERE transaction_id = ?",
                (transaction_code,)).fetchone()
            if txn is None:
                raise LibraryError("Transaction not found.")
            if txn["status"] == "Returned":
                raise LibraryError("This book has already been returned.")
            if return_date < txn["issue_date"]:
                raise LibraryError("The return date cannot be earlier than the issue date.")
            updated = conn.execute(
                "UPDATE transactions SET status = 'Returned', return_date = ? "
                "WHERE id = ? AND status = 'Issued'", (return_date, txn["id"]))
            if updated.rowcount != 1:
                raise LibraryError("This book has already been returned.")
            restocked = conn.execute(
                "UPDATE books SET available_quantity = available_quantity + 1 "
                "WHERE id = ? AND available_quantity < total_quantity", (txn["book_id"],))
            if restocked.rowcount != 1:
                raise LibraryError("Inventory is out of sync for this book; the return was "
                                   "not recorded.")
    except sqlite3.IntegrityError as exc:
        raise _integrity_error(exc) from exc


# --------------------------------------------------------------------------
# Transactions
# --------------------------------------------------------------------------
def get_transaction(conn, transaction_code):
    return conn.execute("SELECT * FROM transaction_details WHERE transaction_id = ?",
                        (transaction_code,)).fetchone()


def _transaction_search_clause(query, clauses, params):
    clauses.append("(transaction_id LIKE ? ESCAPE '\\' OR book_code LIKE ? ESCAPE '\\' "
                   "OR book_title LIKE ? ESCAPE '\\' OR member_code LIKE ? ESCAPE '\\' "
                   "OR member_name LIKE ? ESCAPE '\\')")
    params += [_like(query)] * 5


def list_transactions(conn, query="", status="", page=1, per_page=PER_PAGE):
    """status is one of Issued (on loan, not yet late), Overdue or Returned."""
    clauses, params = [], []
    if query:
        _transaction_search_clause(query, clauses, params)
    if status in ("Issued", "Overdue", "Returned"):
        clauses.append("display_status = ?")
        params.append(status)
    return _paginate(conn, "*", "transaction_details", _where(clauses), params, "id DESC",
                     page, per_page)


def list_active_issues(conn, query="", page=1, per_page=PER_PAGE):
    clauses, params = ["status = 'Issued'"], []
    if query:
        _transaction_search_clause(query, clauses, params)
    return _paginate(conn, "*", "transaction_details", _where(clauses), params,
                     "due_date ASC, id ASC", page, per_page)


def recent_transactions(conn, limit=8):
    return conn.execute("SELECT * FROM transaction_details ORDER BY id DESC LIMIT ?",
                        (limit,)).fetchall()


def book_history(conn, book_code):
    return conn.execute("SELECT * FROM transaction_details WHERE book_code = ? ORDER BY id DESC",
                        (book_code,)).fetchall()


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
def dashboard_stats(conn):
    books = conn.execute(
        "SELECT COUNT(*) AS titles, COALESCE(SUM(total_quantity), 0) AS total_copies, "
        "COALESCE(SUM(available_quantity), 0) AS available_copies FROM books").fetchone()
    return {
        "titles": books["titles"],
        "total_copies": books["total_copies"],
        "available_copies": books["available_copies"],
        "issued": conn.execute("SELECT COUNT(*) FROM transactions WHERE status = 'Issued'").fetchone()[0],
        "members": conn.execute("SELECT COUNT(*) FROM members").fetchone()[0],
        "overdue": conn.execute(
            "SELECT COUNT(*) FROM transaction_details WHERE display_status = 'Overdue'").fetchone()[0],
    }
