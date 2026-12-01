"""Report definitions, report building and CSV export.

Every report is computed from live database rows. The same function feeds the
on-screen table and the CSV export, so the two always match.
"""
import csv
import io
import re

REPORTS = {
    "inventory": {
        "title": "Book inventory",
        "description": "Every book in the catalogue with its stock levels.",
        "date_label": "date added",
        "from": "books",
        "where": [],
        "date_column": "date_added",
        "order": "title COLLATE NOCASE",
        "columns": [
            ("book_id", "Book ID"), ("isbn", "ISBN"), ("title", "Title"), ("author", "Author"),
            ("category", "Category"), ("publisher", "Publisher"),
            ("publication_year", "Year"), ("total_quantity", "Total"),
            ("available_quantity", "Available"), ("issued_quantity", "Issued"),
            ("availability", "Availability"), ("shelf_location", "Shelf"),
            ("date_added", "Date added"),
        ],
    },
    "available": {
        "title": "Available books",
        "description": "Books with at least one copy on the shelf.",
        "date_label": "date added",
        "from": "books",
        "where": ["available_quantity > 0"],
        "date_column": "date_added",
        "order": "title COLLATE NOCASE",
        "columns": [
            ("book_id", "Book ID"), ("isbn", "ISBN"), ("title", "Title"), ("author", "Author"),
            ("category", "Category"), ("available_quantity", "Available"),
            ("total_quantity", "Total"), ("shelf_location", "Shelf"),
            ("date_added", "Date added"),
        ],
    },
    "issued": {
        "title": "Currently issued books",
        "description": "Loans that have not been returned yet, including overdue ones.",
        "date_label": "issue date",
        "from": "transaction_details",
        "where": ["status = 'Issued'"],
        "date_column": "issue_date",
        "order": "due_date, id",
        "columns": [
            ("transaction_id", "Transaction ID"), ("book_code", "Book ID"),
            ("book_title", "Book title"), ("member_code", "Member ID"),
            ("member_name", "Member"), ("issue_date", "Issue date"), ("due_date", "Due date"),
            ("display_status", "Status"), ("days_overdue", "Days overdue"),
        ],
    },
    "returned": {
        "title": "Returned books",
        "description": "Loans that have been closed with a return date.",
        "date_label": "return date",
        "from": "transaction_details",
        "where": ["status = 'Returned'"],
        "date_column": "return_date",
        "order": "return_date DESC, id DESC",
        "columns": [
            ("transaction_id", "Transaction ID"), ("book_code", "Book ID"),
            ("book_title", "Book title"), ("member_code", "Member ID"),
            ("member_name", "Member"), ("issue_date", "Issue date"), ("due_date", "Due date"),
            ("return_date", "Return date"), ("returned_on", "Returned"),
        ],
    },
    "overdue": {
        "title": "Overdue books",
        "description": "Loans past their due date and still not returned.",
        "date_label": "due date",
        "from": "transaction_details",
        "where": ["display_status = 'Overdue'"],
        "date_column": "due_date",
        "order": "days_overdue DESC, id",
        "columns": [
            ("transaction_id", "Transaction ID"), ("book_code", "Book ID"),
            ("book_title", "Book title"), ("member_code", "Member ID"),
            ("member_name", "Member"), ("issue_date", "Issue date"), ("due_date", "Due date"),
            ("days_overdue", "Days overdue"),
        ],
    },
    "members": {
        "title": "Member registrations",
        "description": "Registered library members and their borrowing activity.",
        "date_label": "registration date",
        "from": "members m",
        "where": [],
        "date_column": "m.registration_date",
        "order": "m.id",
        "columns": [
            ("member_id", "Member ID"), ("full_name", "Name"), ("email", "Email"),
            ("phone", "Phone"), ("address", "Address"),
            ("registration_date", "Registered"), ("active_loans", "Active loans"),
            ("total_loans", "Total loans"),
        ],
    },
    "transactions": {
        "title": "Transaction history",
        "description": "Every issue and return recorded by the library.",
        "date_label": "issue date",
        "from": "transaction_details",
        "where": [],
        "date_column": "issue_date",
        "order": "id DESC",
        "columns": [
            ("transaction_id", "Transaction ID"), ("book_code", "Book ID"),
            ("book_title", "Book title"), ("member_code", "Member ID"),
            ("member_name", "Member"), ("issue_date", "Issue date"), ("due_date", "Due date"),
            ("return_date", "Return date"), ("display_status", "Status"),
        ],
    },
}

_SELECTS = {
    "inventory": "book_id, isbn, title, author, category, publisher, publication_year, "
                 "total_quantity, available_quantity, "
                 "(total_quantity - available_quantity) AS issued_quantity, "
                 "CASE WHEN available_quantity > 0 THEN 'Available' ELSE 'Out of stock' END "
                 "AS availability, shelf_location, date_added",
    "available": "book_id, isbn, title, author, category, available_quantity, total_quantity, "
                 "shelf_location, date_added",
    "issued": "*", "returned": "*, CASE WHEN return_date > due_date THEN 'Late' "
                               "ELSE 'On time' END AS returned_on",
    "overdue": "*", "transactions": "*",
    "members": "m.member_id, m.full_name, m.email, m.phone, m.address, m.registration_date, "
               "(SELECT COUNT(*) FROM transactions t WHERE t.member_id = m.id "
               "AND t.status = 'Issued') AS active_loans, "
               "(SELECT COUNT(*) FROM transactions t WHERE t.member_id = m.id) AS total_loans",
}


def _summary(key, rows):
    count = len(rows)
    if key == "inventory":
        total = sum(r["total_quantity"] for r in rows)
        available = sum(r["available_quantity"] for r in rows)
        return [("Titles", count), ("Total copies", total), ("Available copies", available),
                ("Issued copies", total - available)]
    if key == "available":
        return [("Titles available", count),
                ("Copies on shelf", sum(r["available_quantity"] for r in rows))]
    if key == "issued":
        return [("Active loans", count),
                ("Overdue", sum(1 for r in rows if r["display_status"] == "Overdue")),
                ("Members with loans", len({r["member_code"] for r in rows}))]
    if key == "returned":
        late = sum(1 for r in rows if r["returned_on"] == "Late")
        return [("Books returned", count), ("On time", count - late), ("Late", late)]
    if key == "overdue":
        return [("Overdue loans", count),
                ("Members affected", len({r["member_code"] for r in rows})),
                ("Longest overdue (days)", max((r["days_overdue"] for r in rows), default=0))]
    if key == "members":
        return [("Members", count),
                ("With active loans", sum(1 for r in rows if r["active_loans"] > 0))]
    return [("Transactions", count),
            ("Issued", sum(1 for r in rows if r["display_status"] == "Issued")),
            ("Overdue", sum(1 for r in rows if r["display_status"] == "Overdue")),
            ("Returned", sum(1 for r in rows if r["display_status"] == "Returned"))]


def build_report(conn, key, start="", end=""):
    """Run a report. ``start``/``end`` are validated ISO dates or empty strings."""
    spec = REPORTS[key]
    clauses, params = list(spec["where"]), []
    if start:
        clauses.append(f"{spec['date_column']} >= ?")
        params.append(start)
    if end:
        clauses.append(f"{spec['date_column']} <= ?")
        params.append(end)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    rows = conn.execute(
        f"SELECT {_SELECTS[key]} FROM {spec['from']} {where} ORDER BY {spec['order']}", params
    ).fetchall()
    keys = [k for k, _ in spec["columns"]]
    return {
        "key": key, "title": spec["title"], "description": spec["description"],
        "date_label": spec["date_label"], "start": start, "end": end,
        "headers": [label for _, label in spec["columns"]],
        "rows": [["" if r[k] is None else r[k] for k in keys] for r in rows],
        "summary": _summary(key, rows),
    }


_SAFE_NUMBERISH = re.compile(r"^\+?[0-9][0-9\s\-()]*$")


def _csv_safe(value):
    """Neutralise spreadsheet formulas (CSV injection) without altering phone numbers."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        if not _SAFE_NUMBERISH.match(value):
            return "'" + value
    return value


def report_to_csv(report):
    """Return the report as CSV text (UTF-8 with BOM so Excel reads it correctly)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(report["headers"])
    for row in report["rows"]:
        writer.writerow([_csv_safe(cell) for cell in row])
    return "\ufeff" + buffer.getvalue()
