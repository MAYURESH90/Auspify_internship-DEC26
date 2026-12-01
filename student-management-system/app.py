"""Student Management System - Flask application."""
import os
import re
import secrets
from datetime import date, datetime

from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)

import database as db

DEPARTMENTS = ["Computer Science", "Information Technology", "Electronics Engineering",
               "Mechanical Engineering", "Civil Engineering", "Business Administration",
               "Mathematics", "Physics"]
GENDERS = ["Male", "Female", "Other"]
SEMESTERS = list(range(1, 9))

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 \-]*[0-9]$")


def parse_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def validate_student(form, exclude_pk=None):
    """Return (cleaned_data, errors) for a submitted student form."""
    data = {field: form.get(field, "").strip() for field in db.FIELDS}
    data["email"] = data["email"].lower()
    errors = {}
    today = date.today()

    if not 2 <= len(data["full_name"]) <= 100:
        errors["full_name"] = "Enter the full name (2 to 100 characters)."

    if not EMAIL_RE.match(data["email"]) or len(data["email"]) > 120:
        errors["email"] = "Enter a valid email address, for example name@college.edu."
    elif db.email_exists(data["email"], exclude_pk):
        errors["email"] = "This email address is already registered to another student."

    digits = re.sub(r"\D", "", data["phone"])
    if not (PHONE_RE.match(data["phone"]) and 7 <= len(digits) <= 15):
        errors["phone"] = "Enter a phone number with 7 to 15 digits."

    if data["gender"] not in GENDERS:
        errors["gender"] = "Select a gender."
    if data["department"] not in DEPARTMENTS:
        errors["department"] = "Select a course or department."
    if data["semester"] not in [str(s) for s in SEMESTERS]:
        errors["semester"] = "Select a year or semester from 1 to 8."

    dob = parse_date(data["date_of_birth"])
    if dob is None:
        errors["date_of_birth"] = "Enter a valid date of birth."
    elif dob >= today:
        errors["date_of_birth"] = "Date of birth must be in the past."

    enrolled = parse_date(data["enrollment_date"])
    if enrolled is None:
        errors["enrollment_date"] = "Enter a valid enrollment date."
    elif enrolled > today:
        errors["enrollment_date"] = "Enrollment date cannot be in the future."
    elif dob and enrolled <= dob:
        errors["enrollment_date"] = "Enrollment date must be after the date of birth."

    if not 5 <= len(data["address"]) <= 255:
        errors["address"] = "Enter the address (5 to 255 characters)."
    return data, errors


def load_secret_key(database_path):
    """Use SECRET_KEY from the environment, else a random key stored beside the database."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_path = os.path.join(os.path.dirname(database_path), "secret.key")
    if os.path.exists(key_path):
        with open(key_path, encoding="utf-8") as handle:
            return handle.read().strip()
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    key = secrets.token_hex(32)
    with open(key_path, "w", encoding="utf-8") as handle:
        handle.write(key)
    return key


def create_app(test_config=None):
    app = Flask(__name__)
    base_dir = os.path.dirname(os.path.abspath(__file__))
    app.config.update(DATABASE=os.path.join(base_dir, "database", "students.db"),
                      CSRF_ENABLED=True)
    if test_config:
        app.config.update(test_config)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = load_secret_key(app.config["DATABASE"])
    db.init_app(app)

    @app.before_request
    def check_csrf_token():
        if request.method == "POST" and app.config["CSRF_ENABLED"]:
            sent = request.form.get("csrf_token", "")
            expected = session.get("csrf_token", "")
            if not expected or not secrets.compare_digest(sent, expected):
                abort(400)

    @app.context_processor
    def template_helpers():
        def csrf_token():
            session.setdefault("csrf_token", secrets.token_hex(16))
            return session["csrf_token"]
        return {"csrf_token": csrf_token, "DEPARTMENTS": DEPARTMENTS, "GENDERS": GENDERS,
                "SEMESTERS": SEMESTERS, "today": date.today().isoformat()}

    @app.template_filter("fmt_date")
    def fmt_date(value):
        parsed = parse_date(str(value)[:10])
        return parsed.strftime("%d %b %Y") if parsed else value

    @app.template_filter("initials")
    def initials(name):
        return "".join(part[0] for part in name.split()[:2]).upper()

    @app.route("/")
    def dashboard():
        return render_template("dashboard.html", stats=db.dashboard_stats(),
                               recent=db.recent_students(5))

    @app.route("/students")
    def students():
        query = request.args.get("q", "").strip()
        department = request.args.get("department", "").strip()
        if department not in DEPARTMENTS:
            department = ""
        return render_template("students.html", students=db.list_students(query, department),
                               query=query, department=department,
                               total=db.dashboard_stats()["total"])

    @app.route("/students/add", methods=["GET", "POST"])
    def add_student():
        form, errors = {}, {}
        if request.method == "POST":
            form, errors = validate_student(request.form)
            if not errors:
                try:
                    student = db.create_student(form, date.today().year)
                except db.DuplicateEmailError:
                    errors["email"] = "This email address is already registered to another student."
                else:
                    flash(f"{student['full_name']} was added with ID {student['student_id']}.",
                          "success")
                    return redirect(url_for("student_details", pk=student["id"]))
            flash("The student was not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("add_student.html", form=form, errors=errors)

    @app.route("/students/<int:pk>")
    def student_details(pk):
        student = db.get_student(pk)
        if student is None:
            abort(404)
        return render_template("student_details.html", student=student)

    @app.route("/students/<int:pk>/edit", methods=["GET", "POST"])
    def edit_student(pk):
        student = db.get_student(pk)
        if student is None:
            abort(404)
        form, errors = dict(student), {}
        if request.method == "POST":
            form, errors = validate_student(request.form, exclude_pk=pk)
            if not errors:
                try:
                    db.update_student(pk, form)
                except db.DuplicateEmailError:
                    errors["email"] = "This email address is already registered to another student."
                else:
                    flash(f"Changes to {form['full_name']} were saved.", "success")
                    return redirect(url_for("student_details", pk=pk))
            flash("The changes were not saved. Fix the highlighted fields and try again.", "danger")
        return render_template("edit_student.html", student=student, form=form, errors=errors)

    @app.route("/students/<int:pk>/delete", methods=["POST"])
    def delete_student(pk):
        student = db.get_student(pk)
        if student is None:
            abort(404)
        db.delete_student(pk)
        flash(f"{student['full_name']} ({student['student_id']}) was deleted.", "success")
        return redirect(url_for("students"))

    @app.errorhandler(400)
    @app.errorhandler(404)
    def handle_error(error):
        message = ("This page or student record does not exist." if error.code == 404
                   else "Your session expired or the request was invalid. Go back and try again.")
        return render_template("error.html", code=error.code, message=message), error.code

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
