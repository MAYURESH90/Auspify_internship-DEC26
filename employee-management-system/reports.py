"""Report definitions, report queries and CSV export."""
import csv
import io
import re
from collections import Counter
from datetime import date, timedelta

import database as store
from validators import EMPLOYMENT_STATUSES, EMPLOYMENT_TYPES, parse_date

REPORTS = [
    {"key": "complete", "title": "Complete Employee Report", "icon": "bi-people",
     "description": "Every current employee record.", "status": None},
    {"key": "active", "title": "Active Employees Report", "icon": "bi-person-check",
     "description": "Employees with Active status.", "status": "Active"},
    {"key": "inactive", "title": "Inactive Employees Report", "icon": "bi-person-dash",
     "description": "Employees with Inactive status.", "status": "Inactive"},
    {"key": "on_leave", "title": "Employees on Leave Report", "icon": "bi-calendar-x",
     "description": "Employees currently on leave.", "status": "On Leave"},
    {"key": "resigned", "title": "Resigned Employees Report", "icon": "bi-box-arrow-right",
     "description": "Employees who have resigned.", "status": "Resigned"},
    {"key": "department", "title": "Department-wise Employee Report", "icon": "bi-diagram-3",
     "description": "Headcount by department and status.", "status": None},
    {"key": "employment_type", "title": "Employment Type Report", "icon": "bi-briefcase",
     "description": "Headcount by employment type and status.", "status": None},
    {"key": "new_joiners", "title": "New Joiners Report", "icon": "bi-person-plus",
     "description": "Employees who joined in a period (last 30 days by default).", "status": None},
    {"key": "joining_date", "title": "Employee Joining Date Report", "icon": "bi-calendar-event",
     "description": "Employees ordered by joining date, with tenure.", "status": None},
]
REPORT_LOOKUP = {report["key"]: report for report in REPORTS}

EMPLOYEE_COLUMNS = ["Employee ID", "Name", "Email", "Phone", "Department", "Designation",
                    "Employment Type", "Status", "Joining Date"]


def tenure_text(joining_iso, today=None):
    today = today or date.today()
    start = parse_date(joining_iso)
    if start is None or start > today:
        return "Not started"
    months = (today.year - start.year) * 12 + today.month - start.month - (1 if today.day < start.day else 0)
    years, months = divmod(months, 12)
    if years == 0 and months == 0:
        return "Less than a month"
    parts = []
    if years:
        parts.append(f"{years} yr" + ("s" if years != 1 else ""))
    if months:
        parts.append(f"{months} mo" + ("s" if months != 1 else ""))
    return " ".join(parts)


def _employee_row(e):
    return [e["employee_id"], e["full_name"], e["email"], e["phone"], e["department_name"], e["designation"],
            e["employment_type"], e["employment_status"], e["joining_date"]]


def _status_counts(rows):
    counts = Counter(r["employment_status"] for r in rows)
    return [(status, counts.get(status, 0)) for status in EMPLOYMENT_STATUSES]


def build_report(db, key, args):
    """Build the selected report using the department, status and date filters in ``args``."""
    definition = REPORT_LOOKUP.get(key) or REPORTS[0]
    key = definition["key"]
    filters = {"department": args.get("department"), "joined_from": args.get("joined_from"),
               "joined_to": args.get("joined_to"), "status": definition["status"] or args.get("status")}
    notes = []
    if key == "new_joiners" and not (parse_date(filters["joined_from"] or "") or parse_date(filters["joined_to"] or "")):
        today = date.today()
        filters["joined_from"] = (today - timedelta(days=30)).isoformat()
        filters["joined_to"] = today.isoformat()
        notes.append("Showing joiners from the last 30 days. Choose a date range to change this.")

    rows = store.fetch_employees(db, filters, sort="joining_date" if key in ("joining_date", "new_joiners") else "name",
                                 direction="desc" if key == "new_joiners" else "asc")
    report = {**definition, "status_locked": definition["status"] is not None, "notes": notes,
              "status_column": None, "filters": filters}

    if key == "department":
        departments = store.list_departments(db)
        if (filters["department"] or "").isdigit():
            departments = [d for d in departments if d["id"] == int(filters["department"])]
        counts = Counter((r["department_id"], r["employment_status"]) for r in rows)
        table = []
        for d in departments:
            by_status = [counts.get((d["id"], s), 0) for s in EMPLOYMENT_STATUSES]
            table.append([d["department_id"], d["department_name"], d["head_name"] or "-", sum(by_status), *by_status])
        report["columns"] = ["Department ID", "Department", "Department Head", "Total", *EMPLOYMENT_STATUSES]
        report["rows"] = table
        largest = max(table, key=lambda r: r[3], default=None)
        report["summary"] = [("Departments", len(table)), ("Total employees", sum(r[3] for r in table)),
                             ("Largest department", f"{largest[1]} ({largest[3]})" if largest and largest[3] else "-"),
                             ("Departments with no employees", sum(1 for r in table if r[3] == 0))]
    elif key == "employment_type":
        counts = Counter((r["employment_type"], r["employment_status"]) for r in rows)
        total = len(rows)
        table = []
        for kind in EMPLOYMENT_TYPES:
            by_status = [counts.get((kind, s), 0) for s in EMPLOYMENT_STATUSES]
            subtotal = sum(by_status)
            table.append([kind, subtotal, *by_status, f"{subtotal * 100 / total:.1f}%" if total else "0.0%"])
        report["columns"] = ["Employment Type", "Total", *EMPLOYMENT_STATUSES, "Share of Workforce"]
        report["rows"] = table
        common = max(table, key=lambda r: r[1])
        report["summary"] = [("Total employees", total), ("Most common type", f"{common[0]} ({common[1]})" if total else "-"),
                             *[(s, n) for s, n in _status_counts(rows)]]
    elif key == "joining_date":
        report["columns"] = ["Employee ID", "Name", "Department", "Designation", "Joining Date", "Tenure (to date)", "Status"]
        report["rows"] = [[r["employee_id"], r["full_name"], r["department_name"], r["designation"],
                           r["joining_date"], tenure_text(r["joining_date"]), r["employment_status"]] for r in rows]
        report["status_column"] = 6
        report["summary"] = [("Total employees", len(rows)),
                             ("Earliest joining date", rows[0]["joining_date"] if rows else "-"),
                             ("Latest joining date", rows[-1]["joining_date"] if rows else "-"),
                             ("Departments represented", len({r["department_id"] for r in rows}))]
    else:
        report["columns"] = EMPLOYEE_COLUMNS
        report["rows"] = [_employee_row(r) for r in rows]
        report["status_column"] = 7
        departments_represented = len({r["department_id"] for r in rows})
        if not definition["status"]:
            summary = [("Total employees", len(rows)), *_status_counts(rows)]
            if key == "new_joiners":
                summary = [("New joiners", len(rows)), ("Departments represented", departments_represented),
                           ("Period", f"{filters['joined_from'] or 'start'} to {filters['joined_to'] or 'today'}")]
        else:
            summary = [("Total employees", len(rows)), ("Departments represented", departments_represented)]
        report["summary"] = summary
    return report


_FORMULA_START = re.compile(r"^[=@\t\r]|^[+\-](?![\d\s().+\-]*$)")


def _safe_cell(value):
    """Neutralise spreadsheet formulas in exported text."""
    text = str(value)
    return "'" + text if _FORMULA_START.match(text) else text


def report_to_csv(report):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(report["columns"])
    for row in report["rows"]:
        writer.writerow([_safe_cell(cell) if isinstance(cell, str) else cell for cell in row])
    return buffer.getvalue()
