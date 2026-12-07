"""SQLite connection handling, schema definition and the transaction helper."""
import os
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS categories (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    category_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    description   TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS suppliers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id    TEXT NOT NULL UNIQUE,
    supplier_name  TEXT NOT NULL UNIQUE COLLATE NOCASE,
    contact_person TEXT NOT NULL DEFAULT '',
    email          TEXT,
    phone          TEXT NOT NULL DEFAULT '',
    address        TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_suppliers_email
    ON suppliers (email COLLATE NOCASE) WHERE email IS NOT NULL;

CREATE TABLE IF NOT EXISTS products (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id       TEXT NOT NULL UNIQUE,
    sku              TEXT NOT NULL UNIQUE COLLATE NOCASE,
    product_name     TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    category_id      INTEGER NOT NULL REFERENCES categories (id) ON DELETE RESTRICT,
    supplier_id      INTEGER REFERENCES suppliers (id) ON DELETE RESTRICT,
    unit             TEXT NOT NULL,
    purchase_price   REAL NOT NULL CHECK (purchase_price >= 0),
    selling_price    REAL NOT NULL CHECK (selling_price >= 0),
    current_stock    INTEGER NOT NULL DEFAULT 0 CHECK (current_stock >= 0),
    minimum_stock    INTEGER NOT NULL DEFAULT 0 CHECK (minimum_stock >= 0),
    maximum_stock    INTEGER CHECK (maximum_stock IS NULL OR maximum_stock >= minimum_stock),
    storage_location TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_products_category ON products (category_id);
CREATE INDEX IF NOT EXISTS idx_products_supplier ON products (supplier_id);

CREATE TABLE IF NOT EXISTS stock_transactions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id   TEXT NOT NULL UNIQUE,
    product_id       INTEGER NOT NULL REFERENCES products (id) ON DELETE RESTRICT,
    transaction_type TEXT NOT NULL CHECK (transaction_type IN ('IN', 'OUT', 'ADJUSTMENT')),
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    previous_stock   INTEGER NOT NULL CHECK (previous_stock >= 0),
    new_stock        INTEGER NOT NULL CHECK (new_stock >= 0),
    unit_price       REAL NOT NULL DEFAULT 0 CHECK (unit_price >= 0),
    supplier_id      INTEGER REFERENCES suppliers (id) ON DELETE RESTRICT,
    reference_number TEXT NOT NULL DEFAULT '',
    reason           TEXT NOT NULL DEFAULT '',
    notes            TEXT NOT NULL DEFAULT '',
    transaction_date TEXT NOT NULL,
    created_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_transactions_product ON stock_transactions (product_id);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON stock_transactions (transaction_date);
CREATE INDEX IF NOT EXISTS idx_transactions_type ON stock_transactions (transaction_type);
"""


def connect(db_path):
    """Open a connection with foreign keys enforced and manual transaction control."""
    connection = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def init_db(db_path):
    """Create the database file and all tables if they do not exist yet."""
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    connection = connect(db_path)
    try:
        connection.executescript(SCHEMA)
    finally:
        connection.close()


@contextmanager
def transaction(connection):
    """Run a block atomically: commit on success, roll back on any exception.

    BEGIN IMMEDIATE takes the write lock up front, so the stock level that is
    read inside the block cannot change before it is written back.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")
