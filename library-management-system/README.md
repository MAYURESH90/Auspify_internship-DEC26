# Shelfmark – Library Management System

A web-based library administration system for managing books, members and loans. It is built with **Flask**, **SQLite** and **Bootstrap 5**, and was developed for *Task 2 (Easy) – Library Management System*.

## Overview

Shelfmark lets a library administrator keep the catalogue up to date, register members, lend books, record returns and produce reports. Every figure on screen comes from the SQLite database, and issuing or returning a book updates stock and the transaction record in a single atomic operation, so the two can never disagree.

## Objectives

- Add, edit, delete and search books while keeping an accurate inventory.
- Issue books to registered members and record returns.
- Track currently issued and overdue books.
- Maintain a permanent, accurate transaction history.
- Generate reports from live data and export them as CSV.

## Features

| Area | What it does |
|---|---|
| **Dashboard** | Total, available and issued books, member count and overdue count; recent transactions; recently added books; quick Issue / Return / Add actions. |
| **Books** | Add, view, edit and delete with auto-generated Book IDs (`BK-0001`). Validates ISBN, blocks duplicate ISBNs, keeps quantities valid, paginated table. Delete is blocked while any copy is issued. |
| **Issue Book** | Pick a member and an available book (type-to-filter), details auto-fill, set the due date (with +7/+14/+21/+30 shortcuts). Stock decreases by one. Refuses unavailable books and duplicate loans of the same title to the same member. |
| **Return Book** | Lists open loans, searchable by Member ID, Book ID or Transaction ID. Shows issue and due date, records today as the return date, restores stock, and prevents duplicate returns. |
| **Members** | Register, edit, search (name, Member ID, email, phone) and delete members (`MEM-0001`). Duplicate emails are rejected; members with issued books cannot be deleted. |
| **Transactions** | Full history (`TXN-00001`) with search by transaction, book or member, and a status filter: Issued, Overdue, Returned. |
| **Reports** | Seven reports with date filters, summary figures and CSV export (see below). |

**Status meanings.** *Issued* = on loan and within its due date. *Overdue* = on loan and past its due date (calculated from today's date, never stored). *Returned* = closed with a return date.

## Technologies used

- **Backend:** Python 3, Flask
- **Database:** SQLite (via Python's built-in `sqlite3`)
- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5.3, Bootstrap Icons
- **Testing:** Python's built-in `unittest` (nothing extra to install)

The only Python dependency is Flask.

## Database design overview

Three tables plus one view (`database.py` creates them automatically on first run):

- **books** – `id` (PK), `book_id` (unique, e.g. BK-0001), `isbn` (unique), `title`, `author`, `publisher`, `category`, `publication_year`, `total_quantity`, `available_quantity`, `shelf_location`, `date_added`. A `CHECK` guarantees `0 <= available_quantity <= total_quantity`.
- **members** – `id` (PK), `member_id` (unique, e.g. MEM-0001), `full_name`, `email` (unique, case-insensitive), `phone`, `address`, `registration_date`.
- **transactions** – `id` (PK), `transaction_id` (unique, e.g. TXN-00001), `book_id` → books(id), `member_id` → members(id), `issue_date`, `due_date`, `return_date`, `status` (`Issued`/`Returned`). Checks enforce `due_date >= issue_date` and that a return date exists exactly when the status is *Returned*. A partial unique index prevents the same member holding two active loans of one book.
- **transaction_details** (view) – transactions joined with book and member names, plus the calculated *Overdue* status and days overdue.

Design notes:

- Foreign keys are switched on for every connection.
- If a book or member is deleted later, the transaction's foreign key becomes `NULL` and the record keeps a copy of the book code/title and member code/name (extra columns `book_code`, `book_title_snapshot`, `member_code`, `member_name_snapshot`). History is never lost.
- **Issue and return are atomic.** Each runs inside `BEGIN IMMEDIATE … COMMIT`, with guarded updates (`available_quantity > 0` when issuing, `available_quantity < total_quantity` when returning). Any failure rolls the whole operation back.
- All SQL uses bound parameters.

## Security measures

- Parameterised SQL everywhere (no string-built queries from user input).
- CSRF token required on every POST form.
- Jinja2 auto-escaping for all output.
- Security headers: `Content-Security-Policy`, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`.
- Server-side validation of every field (the browser checks are only a convenience).
- CSV exports neutralise spreadsheet-formula injection (cells starting with `=`, `+`, `-`, `@`).
- The session secret is generated once and stored in `database/.secret_key`, or taken from the `LIBRARY_SECRET_KEY` environment variable.

> There is no login screen: the task describes a single administrator. Run the app on a trusted machine (it listens on `127.0.0.1` only). Add authentication before exposing it to a network.

## Project folder structure

```
library-management-system/
├── app.py                 Flask application: routes, CSRF, error handling
├── database.py            Schema, connection management, all SQL and business rules
├── validators.py          Server-side input validation
├── reports.py             Report definitions, summaries and CSV export
├── seed.py                Optional: loads demo data for a presentation
├── requirements.txt
├── README.md
├── database/
│   └── library.db         Created automatically on first run
├── templates/             base, dashboard, books, add/edit book, book details,
│                          members, add/edit member, issue, return,
│                          transactions, reports, error (+ shared partials)
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   └── images/favicon.svg
└── tests/
    ├── __init__.py
    └── test_app.py        47 automated tests
```

## Installation (Windows + VS Code)

**Requirements:** Python 3.9 or newer (developed and tested on Python 3.12; from python.org – tick *“Add python.exe to PATH”* during setup) and an internet connection when you open the app (Bootstrap, icons and fonts load from a CDN).

1. Unzip the project and open the `library-management-system` folder in VS Code (*File → Open Folder*).
2. Open a terminal in VS Code (*Terminal → New Terminal*). Use **Command Prompt** or PowerShell.
3. Create and activate a virtual environment:

   ```
   python -m venv venv
   venv\Scripts\activate
   ```

   If PowerShell refuses to run the activation script, run this once in that terminal and activate again:
   `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass`

4. Install the dependency:

   ```
   pip install -r requirements.txt
   ```

## Running the application

```
python app.py
```

Then open **http://127.0.0.1:5000** in your browser. The database file `database/library.db` is created automatically the first time the app starts, and your data is kept between runs. Stop the server with `Ctrl+C`.

### Optional: load demo data

For a quick demonstration, load sample books, members and loans (including two overdue loans) into an empty database:

```
python seed.py
```

The script refuses to run if the database already contains data. To start over, stop the app and delete `database/library.db`.

## Running the tests

From the project folder (with the virtual environment active):

```
python -m unittest discover -s tests -t . -v
```

The tests use a temporary database, so your real data is never touched. They cover ID generation, validation, duplicate prevention, issue/return stock changes, atomic rollback, duplicate returns, deletion rules, search and filters, overdue logic, every report, CSV export and security behaviour (CSRF, HTML escaping, SQL-injection input), plus an HTTP-level run through the full issue/return workflow.

## Generating reports

1. Click **Reports** in the sidebar.
2. Choose a report tab:
   1. **Book inventory** – all books with total, available and issued copies
   2. **Available books** – books with at least one copy on the shelf
   3. **Currently issued books** – open loans, including overdue ones
   4. **Returned books** – closed loans, marked on-time or late
   5. **Overdue books** – open loans past their due date, with days overdue
   6. **Member registrations** – members with active and total loan counts
   7. **Transaction history** – every issue and return
3. Optionally set **From** / **To** dates and click **Apply dates**. The date applies to: date added (inventory, available), issue date (issued, transaction history), return date (returned), due date (overdue) and registration date (members).
4. Summary figures appear above the table.
5. Click **Export CSV**. The file contains exactly the report and date range on screen and opens directly in Excel.

## Troubleshooting

- **Page looks unstyled or icons are missing:** the browser could not reach the CDN. Check your internet connection.
- **“Address already in use”:** another program is using port 5000. Close it, or change `port=5000` at the bottom of `app.py`.
- **`python` is not recognised:** reinstall Python and tick *Add python.exe to PATH*, or try `py` instead of `python`.
