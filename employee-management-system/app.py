"""Flask application: routes, security and view helpers for the Employee Management System."""
import hmac
import os
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Blueprint, Flask, Response, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash

import database as store
import reports as report_service
import validators
from validators import EMPLOYMENT_STATUSES, EMPLOYMENT_TYPES, GENDERS

BASE_DIR = Path(__file__).resolve().parent
TABLE_PAGE_SIZE = 10
DIRECTORY_PAGE_SIZE = 12
HISTORY_PAGE_SIZE = 15

bp = Blueprint("main", __name__)


# --------------------------------------------------------------------------- security
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_hex(16)
    return session["_csrf"]


def verify_csrf():
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRFToken", "")
    expected = session.get("_csrf", "")
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400, description="Your security token is missing or has expired. Reload the page and try again.")


def safe_next(target):
    if target and target.startswith("/") and not target.startswith(("//", "/\\")):
        return target
    return url_for("main.dashboard")


@bp.before_app_request
def authenticate_and_protect():
    g.user = None
    if session.get("user_id"):
        g.user = store.get_user_by_id(store.get_db(), session["user_id"])
    if request.method == "POST":
        verify_csrf()
    if request.endpoint in (None, "main.login", "static"):
        return None
    if g.user is None:
        return redirect(url_for("main.login", next=request.full_path.rstrip("?") if request.method == "GET" else None))
    return None


@bp.after_app_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
        "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; font-src 'self' https://cdn.jsdelivr.net; "
        "img-src 'self' data:; frame-ancestors 'none'; form-action 'self'",
    )
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    return response


# --------------------------------------------------------------------------- template helpers
def page_url(page):
    args = request.args.to_dict()
    args["page"] = page
    return url_for(request.endpoint, **{**(request.view_args or {}), **args})


def _sort_state(default="name"):
    return request.args.get("sort", default), "desc" if request.args.get("dir") == "desc" else "asc"


def sort_url(column):
    current, direction = _sort_state()
    args = request.args.to_dict()
    args.update(sort=column, dir="desc" if current == column and direction == "asc" else "asc")
    args.pop("page", None)
    return url_for(request.endpoint, **args)


def sort_icon(column):
    current, direction = _sort_state()
    if current != column:
        return "bi-chevron-expand sort-idle"
    return "bi-arrow-up-short" if direction == "asc" else "bi-arrow-down-short"


def date_display(value):
    parsed = validators.parse_date(value or "")
    return parsed.strftime("%d %b %Y") if parsed else "-"


def datetime_display(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").strftime("%d %b %Y, %H:%M")
    except (TypeError, ValueError):
        return "-"


def money(value):
    return "-" if value is None else f"{float(value):,.2f}"


def form_context(db, employee_pk=None):
    today = date.today()
    return {
        "departments": store.all_departments(db),
        "managers": store.list_employee_options(db, exclude_pk=employee_pk),
        "employment_types": EMPLOYMENT_TYPES,
        "employment_statuses": EMPLOYMENT_STATUSES,
        "genders": GENDERS,
        "today": today.isoformat(),
        "joining_max": (today + timedelta(days=365)).isoformat(),
    }


def get_employee_or_404(pk):
    employee = store.get_employee(store.get_db(), pk)
    if employee is None:
        abort(404, description="That employee record does not exist.")
    return employee


def get_department_or_404(pk):
    department = store.get_department(store.get_db(), pk)
    if department is None:
        abort(404, description="That department does not exist.")
    return department


# --------------------------------------------------------------------------- authentication
@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        user = store.get_user_by_username(store.get_db(), request.form.get("username", "").strip())
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            flash(f"Signed in as {user['username']}.", "success")
            return redirect(safe_next(request.args.get("next")))
        flash("The username or password is incorrect.", "danger")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.login"))


# --------------------------------------------------------------------------- dashboard
@bp.route("/")
def dashboard():
    db = store.get_db()
    stats = store.dashboard_stats(db)
    distribution = store.department_distribution(db)
    chart_data = {
        "departments": {"labels": [r["department_name"] for r in distribution],
                        "counts": [r["employee_count"] for r in distribution]},
        "statuses": {"labels": list(EMPLOYMENT_STATUSES),
                     "counts": [stats["by_status"][s] for s in EMPLOYMENT_STATUSES]},
    }
    return render_template("dashboard.html", stats=stats, chart_data=chart_data,
                           registrations=store.recent_registrations(db), updates=store.recent_updates(db))


# --------------------------------------------------------------------------- employees
@bp.route("/employees")
def employees():
    db = store.get_db()
    rows, pagination = store.search_employees(db, request.args, request.args.get("page", 1, type=int),
                                              TABLE_PAGE_SIZE)
    return render_template("employees.html", employees=rows, pagination=pagination, args=request.args,
                           departments=store.all_departments(db), employment_types=EMPLOYMENT_TYPES,
                           employment_statuses=EMPLOYMENT_STATUSES)


@bp.route("/directory")
def directory():
    db = store.get_db()
    args = {key: value for key, value in request.args.items() if key != "archived"}
    rows, pagination = store.search_employees(db, args, request.args.get("page", 1, type=int),
                                              DIRECTORY_PAGE_SIZE)
    return render_template("employee_directory.html", employees=rows, pagination=pagination, args=args,
                           view=request.args.get("view", "cards"), departments=store.all_departments(db),
                           employment_types=EMPLOYMENT_TYPES, employment_statuses=EMPLOYMENT_STATUSES)


@bp.route("/employees/add", methods=["GET", "POST"])
def add_employee():
    db = store.get_db()
    errors = {}
    values = {"joining_date": date.today().isoformat(), "employment_type": "Full-Time",
              "employment_status": "Active"}
    if request.method == "POST":
        values = request.form
        clean, errors = validators.validate_employee(request.form, db)
        if not errors:
            try:
                pk = store.create_employee(db, clean)
            except sqlite3.IntegrityError:
                errors["email"] = "Another employee is already registered with this email address."
            else:
                employee = store.get_employee(db, pk)
                flash(f"{employee['full_name']} was registered with Employee ID {employee['employee_id']}.", "success")
                return redirect(url_for("main.employee_details", pk=pk))
        flash("The employee was not saved. Correct the highlighted fields and try again.", "danger")
    return render_template("add_employee.html", values=values, errors=errors, **form_context(db))


@bp.route("/employees/<int:pk>")
def employee_details(pk):
    employee = get_employee_or_404(pk)
    db = store.get_db()
    history, _ = store.employee_history(db, pk, 1, 4)
    return render_template("employee_details.html", employee=employee, reports=store.direct_reports(db, pk),
                           history=history)


@bp.route("/employees/<int:pk>/edit", methods=["GET", "POST"])
def edit_employee(pk):
    employee = get_employee_or_404(pk)
    if employee["is_archived"]:
        flash("Archived employees cannot be edited. Restore the record first.", "warning")
        return redirect(url_for("main.employee_details", pk=pk))
    db = store.get_db()
    errors = {}
    values = {f: ("" if employee[f] is None else employee[f]) for f in store.EMPLOYEE_FIELDS}
    if employee["basic_salary"] is not None:
        values["basic_salary"] = f"{employee['basic_salary']:.2f}"
    if request.method == "POST":
        values = request.form
        clean, errors = validators.validate_employee(request.form, db, editing_pk=pk)
        if not errors:
            try:
                changed = store.update_employee(db, pk, clean)
            except sqlite3.IntegrityError:
                errors["email"] = "Another employee is already registered with this email address."
            else:
                if changed:
                    flash(f"Changes to {employee['full_name']} were saved.", "success")
                else:
                    flash("No changes were made.", "info")
                return redirect(url_for("main.employee_details", pk=pk))
        flash("The changes were not saved. Correct the highlighted fields and try again.", "danger")
    return render_template("edit_employee.html", employee=employee, values=values, errors=errors,
                           **form_context(db, employee_pk=pk))


@bp.route("/employees/<int:pk>/delete", methods=["POST"])
def delete_employee(pk):
    employee = get_employee_or_404(pk)
    if store.archive_employee(store.get_db(), pk):
        flash(f"{employee['full_name']} was deleted and archived. The history is kept and the record can be restored.",
              "success")
    else:
        flash("That employee is already archived.", "info")
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/employees")
                    else url_for("main.employees"))


@bp.route("/employees/<int:pk>/restore", methods=["POST"])
def restore_employee(pk):
    employee = get_employee_or_404(pk)
    if store.restore_employee(store.get_db(), pk):
        flash(f"{employee['full_name']} was restored.", "success")
    else:
        flash("That employee is not archived.", "info")
    return redirect(url_for("main.employee_details", pk=pk))


@bp.route("/employees/<int:pk>/history")
def employee_history(pk):
    employee = get_employee_or_404(pk)
    rows, pagination = store.employee_history(store.get_db(), pk, request.args.get("page", 1, type=int),
                                              HISTORY_PAGE_SIZE)
    return render_template("employee_history.html", employee=employee, history=rows, pagination=pagination)


# --------------------------------------------------------------------------- departments
@bp.route("/departments")
def departments():
    term = request.args.get("q", "")
    return render_template("departments.html", departments=store.list_departments(store.get_db(), term), q=term)


@bp.route("/departments/add", methods=["GET", "POST"])
def add_department():
    db = store.get_db()
    errors, values = {}, {}
    if request.method == "POST":
        values = request.form
        clean, errors = validators.validate_department(request.form, db)
        if not errors:
            try:
                pk = store.create_department(db, clean)
            except sqlite3.IntegrityError:
                errors["department_name"] = "A department with this name already exists."
            else:
                flash(f"Department {clean['department_name']} was created.", "success")
                return redirect(url_for("main.department_details", pk=pk))
        flash("The department was not saved. Correct the highlighted fields and try again.", "danger")
    return render_template("add_department.html", values=values, errors=errors,
                           managers=store.list_employee_options(db))


@bp.route("/departments/<int:pk>")
def department_details(pk):
    department = get_department_or_404(pk)
    db = store.get_db()
    others = [d for d in store.all_departments(db) if d["id"] != pk]
    return render_template("department_details.html", department=department,
                           members=store.department_employees(db, pk), other_departments=others)


@bp.route("/departments/<int:pk>/edit", methods=["GET", "POST"])
def edit_department(pk):
    department = get_department_or_404(pk)
    db = store.get_db()
    errors = {}
    values = {"department_name": department["department_name"], "description": department["description"] or "",
              "department_head_id": department["department_head_id"] or ""}
    if request.method == "POST":
        values = request.form
        clean, errors = validators.validate_department(request.form, db, editing_pk=pk)
        if not errors:
            try:
                store.update_department(db, pk, clean)
            except sqlite3.IntegrityError:
                errors["department_name"] = "A department with this name already exists."
            else:
                flash(f"Department {clean['department_name']} was updated.", "success")
                return redirect(url_for("main.department_details", pk=pk))
        flash("The changes were not saved. Correct the highlighted fields and try again.", "danger")
    return render_template("edit_department.html", department=department, values=values, errors=errors,
                           managers=store.list_employee_options(db))


@bp.route("/departments/<int:pk>/delete", methods=["POST"])
def delete_department(pk):
    department = get_department_or_404(pk)
    deleted, assigned = store.delete_department(store.get_db(), pk)
    if deleted:
        flash(f"Department {department['department_name']} was deleted.", "success")
        return redirect(url_for("main.departments"))
    flash(f"{department['department_name']} cannot be deleted while {assigned} employee record(s), including "
          "archived ones, are assigned to it. Reassign them to another department first.", "danger")
    return redirect(url_for("main.department_details", pk=pk))


@bp.route("/departments/<int:pk>/reassign", methods=["POST"])
def reassign_department(pk):
    department = get_department_or_404(pk)
    target = request.form.get("target_department", "")
    target_row = store.get_department(store.get_db(), int(target)) if target.isdigit() else None
    if target_row is None or target_row["id"] == pk:
        flash("Select a different department to move the employees to.", "danger")
    else:
        moved = store.reassign_department_employees(store.get_db(), pk, target_row["id"])
        flash(f"{moved} employee record(s) moved from {department['department_name']} to "
              f"{target_row['department_name']}.", "success")
    return redirect(url_for("main.department_details", pk=pk))


# --------------------------------------------------------------------------- reports
@bp.route("/reports")
def reports_view():
    db = store.get_db()
    report = report_service.build_report(db, request.args.get("type"), request.args)
    export_args = {k: v for k, v in request.args.items() if k != "type"}
    return render_template("reports.html", report=report, report_types=report_service.REPORTS,
                           args=request.args, departments=store.all_departments(db),
                           employment_statuses=EMPLOYMENT_STATUSES,
                           export_url=url_for("main.export_report", type=report["key"], **export_args))


@bp.route("/reports/export")
def export_report():
    report = report_service.build_report(store.get_db(), request.args.get("type"), request.args)
    filename = f"{report['key']}_report_{date.today().isoformat()}.csv"
    return Response("\ufeff" + report_service.report_to_csv(report), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# --------------------------------------------------------------------------- settings
@bp.route("/settings")
def settings():
    return render_template("settings.html", overview=store.system_overview(store.get_db()),
                           employment_types=EMPLOYMENT_TYPES, employment_statuses=EMPLOYMENT_STATUSES)


@bp.route("/settings/password", methods=["POST"])
def change_password():
    db = store.get_db()
    user = store.get_user_by_username(db, g.user["username"])
    new_password = request.form.get("new_password", "")
    problems = validators.validate_new_password(
        check_password_hash(user["password_hash"], request.form.get("current_password", "")),
        new_password, request.form.get("confirm_password", ""))
    if problems:
        for problem in problems:
            flash(problem, "danger")
    else:
        store.set_password(db, user["id"], new_password)
        flash("Your password was changed.", "success")
    return redirect(url_for("main.settings"))


# --------------------------------------------------------------------------- errors and factory
ERROR_TITLES = {400: "Request could not be completed", 403: "Access denied", 404: "Page not found",
                405: "Action not allowed", 413: "Upload too large", 500: "Something went wrong"}


def render_error(error):
    code = getattr(error, "code", 500) or 500
    message = getattr(error, "description", None) if code != 500 else None
    return render_template("error.html", code=code, title=ERROR_TITLES.get(code, "Error"),
                           message=message or "An unexpected error occurred. The problem has been logged."), code


def load_secret_key(database_path):
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_file = Path(database_path).parent / "secret.key"
    if not key_file.exists():
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(secrets.token_hex(32))
    return key_file.read_text().strip()


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=str(BASE_DIR / "database" / "employee.db"),
        ADMIN_PASSWORD=os.environ.get("EMS_ADMIN_PASSWORD", store.DEFAULT_ADMIN_PASSWORD),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_secret_key(app.config["DATABASE"])

    store.init_db(app.config["DATABASE"], app.config["ADMIN_PASSWORD"])
    app.teardown_appcontext(store.close_db)
    app.register_blueprint(bp)
    app.jinja_env.globals.update(csrf_token=csrf_token, page_url=page_url, sort_url=sort_url, sort_icon=sort_icon)
    app.jinja_env.filters.update(date_display=date_display, datetime_display=datetime_display, money=money,
                                 zip=lambda first, second: list(zip(first, second)))
    for code in ERROR_TITLES:
        app.register_error_handler(code, render_error)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=os.environ.get("FLASK_DEBUG") == "1")
