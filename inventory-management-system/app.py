"""Flask application: configuration, security hooks, template filters and routes."""
import os
import secrets
from datetime import date, datetime

from flask import (Flask, Response, abort, current_app, flash, g, redirect, render_template, request,
                   session, url_for)
from markupsafe import Markup, escape
from werkzeug.exceptions import HTTPException

import database
import reports
import services
from services import BusinessRuleError, ValidationError

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_CLASSES = {"In Stock": "ok", "Low Stock": "warn", "Out of Stock": "bad"}
TYPE_CLASSES = {"IN": "in", "OUT": "out", "ADJUSTMENT": "adj"}


def _load_secret_key(directory):
    """Use a persistent random key so sessions stay valid between restarts."""
    key_file = os.path.join(directory, "secret.key")
    if os.path.exists(key_file):
        with open(key_file, encoding="ascii") as handle:
            return handle.read().strip()
    key = secrets.token_hex(32)
    with open(key_file, "w", encoding="ascii") as handle:
        handle.write(key)
    return key


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(
        DATABASE=os.path.join(BASE_DIR, "database", "inventory.db"),
        CURRENCY="₹",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    database.init_db(app.config["DATABASE"])
    app.secret_key = app.config.get("SECRET_KEY") or _load_secret_key(
        os.path.dirname(os.path.abspath(app.config["DATABASE"])))

    register_hooks(app)
    register_filters(app)
    register_routes(app)
    return app


# --------------------------------------------------------------------------
# Hooks, filters, helpers
# --------------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = database.connect(current_app.config["DATABASE"])
    return g.db


def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


def register_hooks(app):
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.teardown_appcontext
    def close_db(_error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.before_request
    def protect_against_csrf():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = (request.form.get("csrf_token") or request.headers.get("X-CSRFToken") or "")
            expected = session.get("csrf_token", "")
            if not expected or not secrets.compare_digest(sent.encode(), expected.encode()):
                abort(400, "Your session expired or the form could not be verified. "
                           "Reload the page and try again.")

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    @app.context_processor
    def inject_globals():
        return {"today": date.today().isoformat(), "currency": app.config["CURRENCY"],
                "units": services.UNITS, "type_labels": services.TYPE_LABELS}

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return render_template("error.html", code=error.code, title=error.name,
                               message=error.description), error.code


def register_filters(app):
    currency = app.config["CURRENCY"]

    app.jinja_env.filters["zip"] = lambda first, second: zip(first, second)

    @app.template_filter("money")
    def money(value):
        return f"{currency}{float(value or 0):,.2f}"

    @app.template_filter("num")
    def num(value):
        return f"{int(value or 0):,}"

    @app.template_filter("dmy")
    def dmy(value):
        if not value:
            return "—"
        try:
            return datetime.strptime(str(value)[:10], "%Y-%m-%d").strftime("%d %b %Y")
        except ValueError:
            return str(value)

    @app.template_filter("catid")
    def catid(value):
        return f"CAT-{int(value):03d}"

    @app.template_filter("signed")
    def signed(value):
        value = int(value)
        if value > 0:
            return Markup(f'<span class="delta up">+{value:,}</span>')
        if value < 0:
            return Markup(f'<span class="delta down">&minus;{abs(value):,}</span>')
        return Markup('<span class="delta">0</span>')

    @app.template_filter("status_badge")
    def status_badge(status):
        return Markup('<span class="badge-status {}"><span class="dot"></span>{}</span>').format(
            STATUS_CLASSES.get(status, "ok"), status)

    @app.template_filter("type_badge")
    def type_badge(kind):
        return Markup('<span class="badge-type {}">{}</span>').format(
            TYPE_CLASSES.get(kind, "adj"), services.TYPE_LABELS.get(kind, kind))

    @app.template_filter("cell")
    def cell(value, kind):
        if value is None or value == "":
            return "—"
        if kind == "int":
            return f"{int(value):,}"
        if kind == "money":
            return money(value)
        if kind == "percent":
            return f"{float(value):.1f}%"
        if kind == "date":
            return dmy(value)
        if kind == "signed":
            return signed(value)
        if kind == "status":
            return status_badge(value)
        if kind == "type":
            return type_badge(value)
        return escape(value)


def _flash_errors(error):
    for message in error.errors.values():
        flash(message, "danger")


def _int_arg(name):
    return request.args.get(name, type=int)


def _date_arg(name):
    raw = request.args.get(name, "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date().isoformat()
    except ValueError:
        flash(f"Ignored an invalid {name.replace('_', ' ')}.", "warning")
        return None


def _date_range():
    start, end = _date_arg("date_from"), _date_arg("date_to")
    if start and end and start > end:
        start, end = end, start
        flash("The start date was after the end date, so the dates were swapped.", "warning")
    return start, end


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
def register_routes(app):
    def lookups():
        db = get_db()
        return {"categories": services.all_categories(db), "suppliers": services.all_suppliers(db)}

    def product_or_404(row_id):
        product = services.get_product(get_db(), row_id)
        if product is None:
            abort(404, "That product does not exist.")
        return product

    # ----- Dashboard -----
    @app.route("/")
    def dashboard():
        return render_template("dashboard.html", **services.dashboard_data(get_db()))

    # ----- Inventory -----
    @app.route("/inventory")
    def inventory():
        db = get_db()
        filters = {"q": request.args.get("q", "").strip(), "category": _int_arg("category"),
                   "supplier": _int_arg("supplier"), "status": request.args.get("status", "")}
        result = services.search_products(db, page=request.args.get("page", 1, type=int), **filters)
        return render_template("inventory.html", result=result, filters=filters, **lookups())

    @app.route("/inventory/add", methods=["GET", "POST"])
    def add_product():
        db, errors = get_db(), {}
        form = request.form if request.method == "POST" else {
            "current_stock": "0", "minimum_stock": "0", "purchase_price": "", "selling_price": ""}
        if request.method == "POST":
            try:
                data = services.validate_product(db, request.form, creating=True)
                row_id = services.create_product(db, data)
                flash(f"Product “{data['product_name']}” added.", "success")
                return redirect(url_for("product_details", row_id=row_id))
            except ValidationError as error:
                errors = error.errors
                flash("The product was not saved. Check the highlighted fields.", "danger")
        return render_template("add_product.html", form=form, errors=errors, **lookups())

    @app.route("/inventory/<int:row_id>")
    def product_details(row_id):
        db = get_db()
        product = product_or_404(row_id)
        history = services.search_transactions(db, product_row_id=row_id, per_page=100)
        return render_template("product_details.html", product=product, history=history)

    @app.route("/inventory/<int:row_id>/edit", methods=["GET", "POST"])
    def edit_product(row_id):
        db, errors = get_db(), {}
        product = product_or_404(row_id)
        form = request.form if request.method == "POST" else dict(product)
        if request.method == "POST":
            try:
                data = services.validate_product(db, request.form, creating=False, row_id=row_id)
                services.update_product(db, row_id, data)
                flash(f"Changes to “{data['product_name']}” saved.", "success")
                return redirect(url_for("product_details", row_id=row_id))
            except ValidationError as error:
                errors = error.errors
                flash("The changes were not saved. Check the highlighted fields.", "danger")
        return render_template("edit_product.html", product=product, form=form, errors=errors,
                               **lookups())

    @app.post("/inventory/<int:row_id>/delete")
    def delete_product(row_id):
        try:
            name = services.delete_product(get_db(), row_id)
        except BusinessRuleError as error:
            flash(str(error), "danger")
            if services.get_product(get_db(), row_id):
                return redirect(url_for("product_details", row_id=row_id))
            return redirect(url_for("inventory"))
        flash(f"Product “{name}” deleted.", "success")
        return redirect(url_for("inventory"))

    # ----- Categories -----
    @app.route("/categories")
    def categories():
        q = request.args.get("q", "").strip()
        return render_template("categories.html", categories=services.list_categories(get_db(), q), q=q)

    @app.post("/categories/add")
    def add_category():
        db = get_db()
        try:
            data = services.validate_category(db, request.form)
            services.create_category(db, data)
            flash(f"Category “{data['category_name']}” added.", "success")
        except ValidationError as error:
            _flash_errors(error)
        return redirect(url_for("categories"))

    @app.post("/categories/<int:row_id>/edit")
    def edit_category(row_id):
        db = get_db()
        try:
            data = services.validate_category(db, request.form, row_id=row_id)
            services.update_category(db, row_id, data)
            flash(f"Category “{data['category_name']}” updated.", "success")
        except ValidationError as error:
            _flash_errors(error)
        except BusinessRuleError as error:
            flash(str(error), "danger")
        return redirect(url_for("categories"))

    @app.post("/categories/<int:row_id>/delete")
    def delete_category(row_id):
        try:
            name = services.delete_category(get_db(), row_id)
            flash(f"Category “{name}” deleted.", "success")
        except BusinessRuleError as error:
            flash(str(error), "danger")
        return redirect(url_for("categories"))

    # ----- Suppliers -----
    @app.route("/suppliers")
    def suppliers():
        q = request.args.get("q", "").strip()
        return render_template("suppliers.html", suppliers=services.list_suppliers(get_db(), q), q=q)

    @app.route("/suppliers/add", methods=["GET", "POST"])
    def add_supplier():
        db, errors = get_db(), {}
        form = request.form if request.method == "POST" else {}
        if request.method == "POST":
            try:
                data = services.validate_supplier(db, request.form)
                services.create_supplier(db, data)
                flash(f"Supplier “{data['supplier_name']}” added.", "success")
                return redirect(url_for("suppliers"))
            except ValidationError as error:
                errors = error.errors
                flash("The supplier was not saved. Check the highlighted fields.", "danger")
        return render_template("add_supplier.html", form=form, errors=errors)

    @app.route("/suppliers/<int:row_id>/edit", methods=["GET", "POST"])
    def edit_supplier(row_id):
        db, errors = get_db(), {}
        supplier = services.get_supplier(db, row_id)
        if supplier is None:
            abort(404, "That supplier does not exist.")
        form = request.form if request.method == "POST" else dict(supplier)
        if request.method == "POST":
            try:
                data = services.validate_supplier(db, request.form, row_id=row_id)
                services.update_supplier(db, row_id, data)
                flash(f"Supplier “{data['supplier_name']}” updated.", "success")
                return redirect(url_for("suppliers"))
            except ValidationError as error:
                errors = error.errors
                flash("The changes were not saved. Check the highlighted fields.", "danger")
        return render_template("edit_supplier.html", supplier=supplier, form=form, errors=errors)

    @app.post("/suppliers/<int:row_id>/delete")
    def delete_supplier(row_id):
        try:
            name = services.delete_supplier(get_db(), row_id)
            flash(f"Supplier “{name}” deleted.", "success")
        except BusinessRuleError as error:
            flash(str(error), "danger")
        return redirect(url_for("suppliers"))

    # ----- Stock movements -----
    def stock_page(template, kinds, parser, applier, form_defaults, on_success):
        db, errors = get_db(), {}
        form = request.form if request.method == "POST" else form_defaults
        if request.method == "POST":
            try:
                result = applier(db, **parser(db, request.form))
                on_success(result)
                return redirect(request.path)
            except ValidationError as error:
                errors = error.errors
                flash("The transaction was not recorded. Check the highlighted fields.", "danger")
            except BusinessRuleError as error:
                flash(str(error), "danger")
        return render_template(template, form=form, errors=errors,
                               products=services.all_products(db), suppliers=services.all_suppliers(db),
                               recent=services.recent_transactions(db, kinds, 6))

    def defaults(**extra):
        return {"product_id": request.args.get("product", ""),
                "transaction_date": date.today().isoformat(), **extra}

    @app.route("/stock/in", methods=["GET", "POST"])
    def stock_in():
        def done(result):
            flash(f"{result['transaction_id']} recorded. {result['product_name']} is now at "
                  f"{result['new_stock']:,} {result['unit']}.", "success")
            if result["exceeds_maximum"]:
                flash("Stock is now above the maximum level set for this product.", "warning")
        return stock_page("stock_in.html", ("IN",), services.parse_stock_in,
                          services.apply_stock_in, defaults(), done)

    @app.route("/stock/out", methods=["GET", "POST"])
    def stock_out():
        def done(result):
            flash(f"{result['transaction_id']} recorded. {result['product_name']} is now at "
                  f"{result['new_stock']:,} {result['unit']}.", "success")
            if result["status"] != "In Stock":
                flash(f"{result['product_name']} is now {result['status'].lower()}.", "warning")
        return stock_page("stock_out.html", ("OUT",), services.parse_stock_out,
                          services.apply_stock_out, defaults(reason="Sale"), done)

    @app.route("/stock/adjust", methods=["GET", "POST"])
    def stock_adjustment():
        def done(result):
            flash(f"{result['transaction_id']} recorded. {result['product_name']} adjusted from "
                  f"{result['previous_stock']:,} to {result['new_stock']:,} "
                  f"({result['difference']:+,}).", "success")
        return stock_page("stock_adjustment.html", ("ADJUSTMENT",), services.parse_adjustment,
                          services.apply_adjustment, defaults(), done)

    @app.route("/stock/history")
    def stock_history():
        start, end = _date_range()
        filters = {"q": request.args.get("q", "").strip(),
                   "tx_type": request.args.get("type", ""), "date_from": start, "date_to": end}
        result = services.search_transactions(get_db(), page=request.args.get("page", 1, type=int),
                                              **filters)
        return render_template("stock_history.html", result=result, filters=filters)

    # ----- Reports -----
    def report_from_request():
        key = request.args.get("report", "complete")
        if key not in reports.REPORTS:
            abort(404, "That report does not exist.")
        start, end = _date_range()
        return reports.build_report(get_db(), key, start, end, _int_arg("category"))

    @app.route("/reports")
    def reports_page():
        report = report_from_request()
        return render_template("reports.html", report=report, catalog=reports.REPORTS,
                               categories=services.all_categories(get_db()))

    @app.route("/reports/export")
    def export_report():
        report = report_from_request()
        filename = f"{report['key']}_{date.today().isoformat()}.csv"
        return Response("\ufeff" + reports.to_csv(report), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
