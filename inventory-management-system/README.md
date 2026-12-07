# Auspify Inventory – Inventory Management System

A web application for managing inventory records and stock levels, built for the Auspify
software development internship (Task 3, Medium).

## Project overview

Administrators can maintain a product catalogue, record every stock movement, monitor low
and out-of-stock items, manage categories and suppliers, and produce inventory reports.
Stock quantities are changed **only** through recorded transactions, so the history always
explains the current quantity.

## Objectives (from the task workflow)

1. Design inventory modules – products, categories, suppliers, stock movements, reports.
2. Implement stock management – Stock In, Stock Out and Stock Adjustments with atomic updates.
3. Create inventory reports – 10 reports with CSV export.
4. Add search and filtering – inventory, categories, suppliers and stock history.
5. Test data accuracy – 51 automated tests covering stock maths, reports and the dashboard.

## Features

- **Dashboard** – total products, stock units, stock in/out today, low stock, out of stock,
  inventory value, recent movements, low-stock alerts, stock in vs out chart (7 days),
  value-by-category chart, quick "Add product" and "Update stock" actions.
- **Inventory** – add, view, edit, delete (with confirmation); auto-generated product IDs
  (`PRD-0001`), unique SKUs, validated prices and levels, status badge and stock-level bar.
- **Stock In / Stock Out / Adjustment** – validated, atomic, never negative; each stores the
  previous and new quantity. Live preview of the result before saving.
- **Categories and Suppliers** – full management with search and delete protection.
- **Stock History** – search by transaction ID, product, SKU or reference; filter by type and date range.
- **Reports** – Complete Inventory, Current Stock, Low Stock, Out of Stock, Stock In, Stock Out,
  Stock Movement History, Category-wise, Supplier-wise and Inventory Valuation, each with summary
  figures, category/date filters and CSV export that matches the on-screen report.
- **Security** – parameterised SQL everywhere, CSRF tokens on every POST, persistent random secret key,
  HttpOnly/SameSite cookies, security headers, CSV formula-injection protection.

## Technology stack

| Layer | Technology |
|-------|------------|
| Frontend | HTML5, CSS3, JavaScript, Bootstrap 5, Bootstrap Icons, Chart.js |
| Backend | Python 3, Flask |
| Database | SQLite (Python standard library `sqlite3`) |
| Tests | Python `unittest` (no extra packages) |

The only Python dependency is Flask. Bootstrap, icons, Chart.js and the IBM Plex Sans font are loaded
from public CDNs, so the browser needs internet access when pages are opened.

## Business rules worth knowing

- **Status:** stock above minimum = *In Stock*; above zero and at or below minimum = *Low Stock*;
  zero = *Out of Stock*. It is calculated from live data, so it updates after every movement.
- **Inventory value** = current stock × purchase price, summed over all products.
- **Purchase price on Stock In** uses the **weighted average cost**:
  `(old stock × old price + received × new price) ÷ new stock`. The product's purchase price is
  updated to this average, so valuation stays correct as prices change.
- **Stock Out and Adjustments** are costed at the product's current purchase price.
- **Opening stock:** when a product is added with stock above zero, an "Opening stock" Stock In
  transaction is recorded. That product therefore has history and can no longer be deleted.
- **Deleting:** products, categories and suppliers that are referenced by other records cannot be
  deleted; the application explains why. This is also enforced by `ON DELETE RESTRICT` in the database.
- **Editing a product** never changes its quantity or past transactions.
- Quantities are whole numbers. There is no login screen, as the task does not require one.

## Database design

Four tables (see `database.py` for the full schema):

| Table | Purpose and key constraints |
|-------|-----------------------------|
| `categories` | `category_name` unique (case-insensitive) |
| `suppliers` | `supplier_id` (`SUP-001`) and `supplier_name` unique; email unique when present |
| `products` | `product_id` (`PRD-0001`), `sku` unique; FK to category and supplier (`RESTRICT`); `CHECK (current_stock >= 0)` |
| `stock_transactions` | `transaction_id` (`STI-00001`, `STO-00001`, `ADJ-00001`); type `IN`/`OUT`/`ADJUSTMENT`; `previous_stock`, `new_stock`, `unit_price`; FK to product (`RESTRICT`) |

Stock operations run inside `BEGIN IMMEDIATE … COMMIT` transactions and roll back completely on failure.
The database file (`database/inventory.db`) is created automatically on first run.

## Project structure

```
inventory-management-system/
├── app.py                  Flask app factory, security hooks, routes
├── database.py             Schema, connection and transaction helper
├── services.py             Validation, CRUD, stock movement logic, queries
├── reports.py              Report builders and CSV export
├── seed_demo_data.py       Optional sample data loader
├── requirements.txt
├── README.md
├── database/               inventory.db is created here automatically
├── templates/              Jinja2 pages and partials
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   └── images/logo.svg
└── tests/
    ├── __init__.py
    └── test_app.py
```

## Installation (Windows + VS Code)

1. Install **Python 3.9 or newer** from python.org (tick *Add python.exe to PATH*).
2. Unzip the project and open the folder in VS Code (*File → Open Folder*).
3. Open a terminal (*Terminal → New Terminal*) and create a virtual environment:
   ```
   python -m venv venv
   venv\Scripts\activate
   ```
   If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process RemoteSigned` first, or use Command Prompt.
4. Install the dependency:
   ```
   pip install -r requirements.txt
   ```

## Running the application

```
python app.py
```

Open **http://127.0.0.1:5000** in your browser. Stop the server with `Ctrl+C`.
The first run creates `database/inventory.db`; data persists between restarts.

### Optional: load demo data

For a populated dashboard and reports, run this once on an empty database:

```
python seed_demo_data.py
```

It creates 6 categories, 5 suppliers, 23 products and about 115 transactions over the last two weeks
(including low-stock and out-of-stock items). It refuses to run if products already exist. To start
fresh, stop the server and delete `database/inventory.db`.

## Running the tests

```
python -m unittest discover -s tests -v
```

The tests use a temporary database and never touch your real data. They cover startup, database
initialisation, product CRUD and duplicate SKUs, category and supplier management, Stock In/Out,
the no-negative-stock rule, adjustments, rollback on failure, previous/new stock history, low and
out-of-stock detection, search and filters, report accuracy, CSV export, persistence across restarts,
dashboard statistics and navigation links.

## Generating reports

1. Click **Reports** in the sidebar and choose a report from the list.
2. Use the filters: *Category* for every report; *From / To* dates for Stock In, Stock Out and Movement History.
3. Click **Apply**. The summary strip and table update from the live database.
4. Click **Export CSV**. The file contains exactly the rows shown for that report and filters
   (UTF-8 with BOM so Excel opens it correctly).

## Troubleshooting

- *Page has no styling or charts:* the CDN files could not load – check your internet connection.
- *Port 5000 already in use:* change the port at the bottom of `app.py`.
- *"Your session expired" message:* reload the page and resubmit the form.
