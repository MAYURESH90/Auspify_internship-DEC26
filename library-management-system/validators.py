"""Server-side input validation. Each validator returns ``(clean, errors)``.

``errors`` maps a field name to a human-readable message; an empty dict means
the input is valid and ``clean`` holds the normalised values.
"""
import re
from datetime import date, datetime, timedelta

ISBN_RE = re.compile(r"^(\d{13}|\d{9}[\dX])$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
PHONE_CHARS_RE = re.compile(r"^\+?[0-9\s\-()]+$")
MAX_LOAN_DAYS = 365


def _text(form, name):
    return (form.get(name) or "").strip()


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_date(value):
    """Return a ``date`` for an ISO string (YYYY-MM-DD), or None if invalid."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def validate_book(form):
    errors = {}
    isbn = re.sub(r"[\s-]", "", _text(form, "isbn")).upper()
    title, author = _text(form, "title"), _text(form, "author")
    publisher, category = _text(form, "publisher"), _text(form, "category")
    shelf = _text(form, "shelf_location")

    if not isbn:
        errors["isbn"] = "ISBN is required."
    elif not ISBN_RE.match(isbn):
        errors["isbn"] = "Enter a valid 10- or 13-digit ISBN (hyphens are optional)."
    if not title:
        errors["title"] = "Title is required."
    elif len(title) > 200:
        errors["title"] = "Title must be 200 characters or fewer."
    if not author:
        errors["author"] = "Author is required."
    elif len(author) > 150:
        errors["author"] = "Author must be 150 characters or fewer."
    if len(publisher) > 150:
        errors["publisher"] = "Publisher must be 150 characters or fewer."
    if not category:
        errors["category"] = "Category is required."
    elif len(category) > 60:
        errors["category"] = "Category must be 60 characters or fewer."
    if len(shelf) > 30:
        errors["shelf_location"] = "Shelf location must be 30 characters or fewer."

    year = None
    year_raw = _text(form, "publication_year")
    if year_raw:
        year = _int(year_raw)
        if year is None or not 1000 <= year <= date.today().year:
            errors["publication_year"] = f"Enter a year between 1000 and {date.today().year}."

    quantity = _int(_text(form, "total_quantity"))
    if not _text(form, "total_quantity"):
        errors["total_quantity"] = "Total quantity is required."
    elif quantity is None or not 1 <= quantity <= 10000:
        errors["total_quantity"] = "Quantity must be a whole number between 1 and 10,000."

    clean = {"isbn": isbn, "title": title, "author": author, "publisher": publisher,
             "category": category, "publication_year": year, "total_quantity": quantity,
             "shelf_location": shelf}
    return clean, errors


def validate_member(form):
    errors = {}
    name, email = _text(form, "full_name"), _text(form, "email").lower()
    phone, address = _text(form, "phone"), _text(form, "address")

    if not name:
        errors["full_name"] = "Full name is required."
    elif not 2 <= len(name) <= 100:
        errors["full_name"] = "Full name must be between 2 and 100 characters."
    if not email:
        errors["email"] = "Email is required."
    elif len(email) > 120 or not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."
    digits = re.sub(r"\D", "", phone)
    if not phone:
        errors["phone"] = "Phone number is required."
    elif not PHONE_CHARS_RE.match(phone) or not 7 <= len(digits) <= 15:
        errors["phone"] = "Enter a valid phone number (7–15 digits, may start with +)."
    if len(address) > 250:
        errors["address"] = "Address must be 250 characters or fewer."

    return {"full_name": name, "email": email, "phone": phone, "address": address}, errors


def validate_issue(form, today=None):
    errors = {}
    today = today or date.today()
    member_code, book_code = _text(form, "member_id"), _text(form, "book_id")
    if not member_code:
        errors["member_id"] = "Select a member."
    if not book_code:
        errors["book_id"] = "Select a book."

    issue = parse_date(_text(form, "issue_date"))
    due = parse_date(_text(form, "due_date"))
    if issue is None:
        errors["issue_date"] = "Enter a valid issue date."
    elif issue > today:
        errors["issue_date"] = "The issue date cannot be in the future."
    if due is None:
        errors["due_date"] = "Enter a valid due date."
    elif issue is not None and due < issue:
        errors["due_date"] = "The due date cannot be before the issue date."
    elif issue is not None and due > issue + timedelta(days=MAX_LOAN_DAYS):
        errors["due_date"] = f"The due date cannot be more than {MAX_LOAN_DAYS} days after issue."

    clean = {"member_code": member_code, "book_code": book_code,
             "issue_date": issue.isoformat() if issue else "",
             "due_date": due.isoformat() if due else ""}
    return clean, errors


def validate_report_dates(start_raw, end_raw):
    """Validate the optional From/To filters of a report."""
    errors = []
    start, end = (start_raw or "").strip(), (end_raw or "").strip()
    if start and parse_date(start) is None:
        errors.append("The “From” date is not a valid date.")
        start = ""
    if end and parse_date(end) is None:
        errors.append("The “To” date is not a valid date.")
        end = ""
    if start and end and start > end:
        errors.append("The “From” date must not be after the “To” date.")
        start = end = ""
    return start, end, errors
