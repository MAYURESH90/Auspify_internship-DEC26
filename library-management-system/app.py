"""Shelfmark – Library Management System (Flask application)."""
import os
import secrets
from datetime import date, datetime, timedelta

from flask import (Flask, Response, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.exceptions import HTTPException

import database as db
import reports
import validators

DEFAULT_LOAN_DAYS = 14


def _load_secret_key(db_path):
    """Use LIBRARY_SECRET_KEY if set, otherwise create and reuse a key file next to the DB."""
    env_key = os.environ.get("LIBRARY_SECRET_KEY")
    if env_key:
        return env_key
    key_path = os.path.join(os.path.dirname(os.path.abspath(db_path)), ".secret_key")
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    if os.path.exists(key_path):
        with open(key_path, encoding="utf-8") as handle:
            return handle.read().strip()
    key = secrets.token_hex(32)
    with open(key_path, "w", encoding="utf-8") as handle:
        handle.write(key)
    return key


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=db.DEFAULT_DB_PATH,
        SECRET_KEY=None,
        MAX_CONTENT_LENGTH=1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if test_config:
        app.config.update(test_config)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = _load_secret_key(app.config["DATABASE"])
    db.init_db(app.config["DATABASE"])

    # ------------------------------------------------------------------
    # Per-request database connection
    # ------------------------------------------------------------------
    def get_db():
        if "db" not in g:
            g.db = db.get_connection(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    # ------------------------------------------------------------------
    # Security: CSRF token on every POST, hardening headers
    # ------------------------------------------------------------------
    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            expected = session.get("csrf_token", "")
            supplied = request.form.get("csrf_token", "")
            if not expected or not secrets.compare_digest(expected.encode(), supplied.encode()):
                abort(400, "The form has expired or is invalid. Reload the page and try again.")

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://fonts.googleapis.com; "
            "font-src 'self' https://cdn.jsdelivr.net https://fonts.gstatic.com; "
            "img-src 'self' data:; form-action 'self'; frame-ancestors 'none'")
        return response

    # ------------------------------------------------------------------
    # Template helpers
    # ------------------------------------------------------------------
    def page_url(page):
        """URL of the current page with a different ?page= value, keeping filters."""
        args = {**request.view_args, **request.args.to_dict(), "page": page}
        return url_for(request.endpoint, **args)

    @app.context_processor
    def template_globals():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_hex(16)
        return {"csrf_token": session["csrf_token"], "page_url": page_url,
                "today": date.today().isoformat()}

    @app.template_filter("fdate")
    def format_date(value):
        if not value:
            return "—"
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%d %b %Y")
        except ValueError:
            return value

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @app.route("/")
    def dashboard():
        conn = get_db()
        return render_template("dashboard.html", stats=db.dashboard_stats(conn),
                               recent_books=db.recent_books(conn),
                               recent_transactions=db.recent_transactions(conn))

    # ------------------------------------------------------------------
    # Books
    # ------------------------------------------------------------------
    @app.route("/books")
    def books():
        conn = get_db()
        q = request.args.get("q", "").strip()
        category = request.args.get("category", "").strip()
        availability = request.args.get("availability", "").strip()
        result = db.list_books(conn, q, category, availability,
                               request.args.get("page", 1, type=int))
        return render_template("books.html", result=result, q=q, category=category,
                               availability=availability, categories=db.get_categories(conn))

    @app.route("/books/add", methods=["GET", "POST"])
    def add_book():
        conn = get_db()
        errors = {}
        if request.method == "POST":
            clean, errors = validators.validate_book(request.form)
            if not errors:
                try:
                    code = db.create_book(conn, clean)
                except db.LibraryError as exc:
                    errors[exc.field or "form"] = str(exc)
                else:
                    flash(f"Book {code} was added to the catalogue.", "success")
                    return redirect(url_for("book_details", book_code=code))
            flash("The book was not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("add_book.html", values=request.form, errors=errors,
                               categories=db.get_categories(conn)), (400 if errors else 200)

    @app.route("/books/<book_code>")
    def book_details(book_code):
        conn = get_db()
        book = db.get_book(conn, book_code)
        if book is None:
            abort(404, "That book does not exist.")
        return render_template("book_details.html", book=book,
                               history=db.book_history(conn, book_code))

    @app.route("/books/<book_code>/edit", methods=["GET", "POST"])
    def edit_book(book_code):
        conn = get_db()
        book = db.get_book(conn, book_code)
        if book is None:
            abort(404, "That book does not exist.")
        errors, values = {}, dict(book)
        if request.method == "POST":
            values = request.form
            clean, errors = validators.validate_book(request.form)
            if not errors:
                try:
                    db.update_book(conn, book_code, clean)
                except db.LibraryError as exc:
                    errors[exc.field or "form"] = str(exc)
                else:
                    flash(f"Book {book_code} was updated.", "success")
                    return redirect(url_for("book_details", book_code=book_code))
            flash("The changes were not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("edit_book.html", book=book, values=values, errors=errors,
                               categories=db.get_categories(conn)), (400 if errors else 200)

    @app.route("/books/<book_code>/delete", methods=["POST"])
    def delete_book(book_code):
        try:
            title = db.delete_book(get_db(), book_code)
            flash(f"“{title}” was deleted.", "success")
        except db.LibraryError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("books"))

    # ------------------------------------------------------------------
    # Members
    # ------------------------------------------------------------------
    @app.route("/members")
    def members():
        q = request.args.get("q", "").strip()
        result = db.list_members(get_db(), q, request.args.get("page", 1, type=int))
        return render_template("members.html", result=result, q=q)

    @app.route("/members/add", methods=["GET", "POST"])
    def add_member():
        errors = {}
        if request.method == "POST":
            clean, errors = validators.validate_member(request.form)
            if not errors:
                try:
                    code = db.create_member(get_db(), clean)
                except db.LibraryError as exc:
                    errors[exc.field or "form"] = str(exc)
                else:
                    flash(f"{clean['full_name']} was registered as {code}.", "success")
                    return redirect(url_for("members", q=code))
            flash("The member was not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("add_member.html", values=request.form, errors=errors), \
            (400 if errors else 200)

    @app.route("/members/<member_code>/edit", methods=["GET", "POST"])
    def edit_member(member_code):
        conn = get_db()
        member = db.get_member(conn, member_code)
        if member is None:
            abort(404, "That member does not exist.")
        errors, values = {}, dict(member)
        if request.method == "POST":
            values = request.form
            clean, errors = validators.validate_member(request.form)
            if not errors:
                try:
                    db.update_member(conn, member_code, clean)
                except db.LibraryError as exc:
                    errors[exc.field or "form"] = str(exc)
                else:
                    flash(f"Member {member_code} was updated.", "success")
                    return redirect(url_for("members", q=member_code))
            flash("The changes were not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("edit_member.html", member=member, values=values,
                               errors=errors), (400 if errors else 200)

    @app.route("/members/<member_code>/delete", methods=["POST"])
    def delete_member(member_code):
        try:
            name = db.delete_member(get_db(), member_code)
            flash(f"{name} was removed from the member list.", "success")
        except db.LibraryError as exc:
            flash(str(exc), "danger")
        return redirect(url_for("members"))

    # ------------------------------------------------------------------
    # Issue / return
    # ------------------------------------------------------------------
    @app.route("/issue", methods=["GET", "POST"])
    def issue_book():
        conn = get_db()
        errors = {}
        values = {"book_id": request.args.get("book", ""),
                  "member_id": request.args.get("member", ""),
                  "issue_date": date.today().isoformat(),
                  "due_date": (date.today() + timedelta(days=DEFAULT_LOAN_DAYS)).isoformat()}
        if request.method == "POST":
            values = request.form
            clean, errors = validators.validate_issue(request.form)
            if not errors:
                try:
                    code = db.issue_book(conn, clean["book_code"], clean["member_code"],
                                         clean["issue_date"], clean["due_date"])
                except db.LibraryError as exc:
                    errors[exc.field or "form"] = str(exc)
                else:
                    flash(f"Book issued. Transaction {code} is due on "
                          f"{format_date(clean['due_date'])}.", "success")
                    return redirect(url_for("transactions", q=code))
            flash("The book was not issued. Check the details below.", "danger")
        return render_template("issue_book.html", values=values, errors=errors,
                               books=db.issuable_books(conn), members=db.all_members(conn),
                               next_transaction_id=db.next_transaction_code(conn),
                               default_days=DEFAULT_LOAN_DAYS), (400 if errors else 200)

    @app.route("/return", methods=["GET", "POST"])
    def return_book():
        conn = get_db()
        if request.method == "POST":
            code = request.form.get("transaction_id", "").strip()
            try:
                db.return_book(conn, code)
                flash(f"Return recorded for {code}. The copy is back in stock.", "success")
            except db.LibraryError as exc:
                flash(str(exc), "danger")
            return redirect(url_for("return_book"))
        q = request.args.get("q", "").strip()
        selected = None
        selected_code = request.args.get("txn", "").strip()
        if selected_code:
            selected = db.get_transaction(conn, selected_code)
            if selected is None or selected["status"] != "Issued":
                flash("That loan is not open, so there is nothing to return.", "warning")
                selected = None
        result = db.list_active_issues(conn, q, request.args.get("page", 1, type=int))
        return render_template("return_book.html", result=result, q=q, selected=selected)

    @app.route("/transactions")
    def transactions():
        q = request.args.get("q", "").strip()
        status = request.args.get("status", "").strip()
        result = db.list_transactions(get_db(), q, status, request.args.get("page", 1, type=int))
        return render_template("transactions.html", result=result, q=q, status=status)

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def _report_from_request():
        key = request.args.get("type", "inventory")
        if key not in reports.REPORTS:
            abort(404, "That report does not exist.")
        start, end, date_errors = validators.validate_report_dates(
            request.args.get("start"), request.args.get("end"))
        return key, start, end, date_errors

    @app.route("/reports")
    def reports_page():
        key, start, end, date_errors = _report_from_request()
        for message in date_errors:
            flash(message, "warning")
        report = reports.build_report(get_db(), key, start, end)
        return render_template("reports.html", report=report, report_types=reports.REPORTS)

    @app.route("/reports/export")
    def export_report():
        key, start, end, date_errors = _report_from_request()
        if date_errors:
            abort(400, " ".join(date_errors))
        report = reports.build_report(get_db(), key, start, end)
        filename = f"library_{key}_report_{date.today().isoformat()}.csv"
        return Response(reports.report_to_csv(report), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    # ------------------------------------------------------------------
    # Errors
    # ------------------------------------------------------------------
    @app.errorhandler(HTTPException)
    def http_error(error):
        return render_template("error.html", code=error.code, name=error.name,
                               message=error.description), error.code

    @app.errorhandler(500)
    def server_error(_error):
        app.logger.exception("Unhandled error")
        return render_template("error.html", code=500, name="Something went wrong",
                               message="An unexpected error occurred. Nothing was changed "
                                       "if it happened during an issue or return."), 500

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=os.environ.get("FLASK_DEBUG") == "1")
