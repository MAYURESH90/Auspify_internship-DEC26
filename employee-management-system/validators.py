"""Input validation for employee, department and password forms.

Every validator returns ``(clean_values, errors)``. ``errors`` maps a field name
to a human-readable message; the record may only be saved when it is empty.
"""
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

EMPLOYMENT_TYPES = ("Full-Time", "Part-Time", "Contract", "Intern")
EMPLOYMENT_STATUSES = ("Active", "Inactive", "On Leave", "Resigned")
GENDERS = ("Male", "Female", "Other", "Prefer not to say")

NAME_RE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ '’.\-])*$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9\s\-().]{5,19}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MIN_JOINING_DATE = date(1980, 1, 1)
MAX_SALARY = Decimal("100000000")


def parse_date(value):
    """Return a ``date`` for a strict YYYY-MM-DD string, otherwise ``None``."""
    if not isinstance(value, str) or not DATE_RE.match(value.strip()):
        return None
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _age_on(birth, today):
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def _validate_name(value, label, field, errors):
    if not value:
        errors[field] = f"{label} is required."
    elif len(value) > 50:
        errors[field] = f"{label} must be 50 characters or fewer."
    elif not NAME_RE.match(value):
        errors[field] = f"{label} may contain letters, spaces, hyphens, apostrophes and full stops only."


def _reports_to_self(db, candidate_pk, employee_pk):
    """True if ``employee_pk`` appears in the management chain above ``candidate_pk``."""
    current = candidate_pk
    for _ in range(100):
        if current == employee_pk:
            return True
        row = db.execute("SELECT manager_id FROM employees WHERE id = ?", (current,)).fetchone()
        if row is None or row["manager_id"] is None:
            return False
        current = row["manager_id"]
    return True


def validate_employee(form, db, editing_pk=None):
    """Validate an employee form. ``editing_pk`` is the row id when updating."""
    get = lambda key: (form.get(key) or "").strip()  # noqa: E731
    errors, clean = {}, {}
    today = date.today()

    clean["first_name"], clean["last_name"] = get("first_name"), get("last_name")
    _validate_name(clean["first_name"], "First name", "first_name", errors)
    _validate_name(clean["last_name"], "Last name", "last_name", errors)

    email = get("email").lower()
    clean["email"] = email
    if not email:
        errors["email"] = "Email address is required."
    elif len(email) > 254 or not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address, for example name@company.com."
    else:
        sql, params = "SELECT id FROM employees WHERE email = ? COLLATE NOCASE", [email]
        if editing_pk is not None:
            sql, params = sql + " AND id != ?", params + [editing_pk]
        if db.execute(sql, params).fetchone():
            errors["email"] = "Another employee is already registered with this email address."

    phone = get("phone")
    clean["phone"] = phone
    digits = re.sub(r"\D", "", phone)
    if not phone:
        errors["phone"] = "Phone number is required."
    elif not PHONE_RE.match(phone) or not 7 <= len(digits) <= 15:
        errors["phone"] = "Enter a valid phone number with 7 to 15 digits, for example +1 555 010 2000."

    gender = get("gender")
    clean["gender"] = gender or None
    if gender and gender not in GENDERS:
        errors["gender"] = "Select a gender from the list."

    dob_text = get("date_of_birth")
    clean["date_of_birth"] = dob_text or None
    dob = None
    if dob_text:
        dob = parse_date(dob_text)
        if dob is None:
            errors["date_of_birth"] = "Enter the date of birth as a valid date."
        elif not 16 <= _age_on(dob, today) <= 100:
            errors["date_of_birth"] = "Date of birth must give an age between 16 and 100."

    clean["address"] = get("address")
    if not clean["address"]:
        errors["address"] = "Address is required."
    elif len(clean["address"]) > 255:
        errors["address"] = "Address must be 255 characters or fewer."

    clean["department_id"] = None
    department_text = get("department_id")
    if not department_text.isdigit():
        errors["department_id"] = "Select a department."
    elif db.execute("SELECT 1 FROM departments WHERE id = ?", (int(department_text),)).fetchone() is None:
        errors["department_id"] = "The selected department does not exist."
    else:
        clean["department_id"] = int(department_text)

    clean["designation"] = get("designation")
    if not clean["designation"]:
        errors["designation"] = "Job designation is required."
    elif len(clean["designation"]) > 80:
        errors["designation"] = "Job designation must be 80 characters or fewer."

    joining_text = get("joining_date")
    clean["joining_date"] = joining_text
    joining = parse_date(joining_text)
    if not joining_text:
        errors["joining_date"] = "Date of joining is required."
    elif joining is None:
        errors["joining_date"] = "Enter the date of joining as a valid date."
    elif joining < MIN_JOINING_DATE or joining > today + timedelta(days=365):
        errors["joining_date"] = "Date of joining must be between 1 Jan 1980 and one year from today."
    elif dob and joining.year - dob.year < 16:
        errors["joining_date"] = "Employee must be at least 16 years old on the date of joining."

    clean["employment_type"] = get("employment_type")
    if clean["employment_type"] not in EMPLOYMENT_TYPES:
        errors["employment_type"] = "Select an employment type from the list."
    clean["employment_status"] = get("employment_status")
    if clean["employment_status"] not in EMPLOYMENT_STATUSES:
        errors["employment_status"] = "Select an employment status from the list."

    clean["manager_id"] = None
    manager_text = get("manager_id")
    if manager_text:
        manager = None
        if manager_text.isdigit():
            manager = db.execute(
                "SELECT id FROM employees WHERE id = ? AND is_archived = 0", (int(manager_text),)
            ).fetchone()
        if manager is None:
            errors["manager_id"] = "Select a valid reporting manager."
        elif editing_pk is not None and _reports_to_self(db, manager["id"], editing_pk):
            errors["manager_id"] = "An employee cannot report to themselves or to someone in their own reporting line."
        else:
            clean["manager_id"] = manager["id"]

    clean["basic_salary"] = None
    salary_text = get("basic_salary").replace(",", "")
    if salary_text:
        try:
            salary = Decimal(salary_text)
            if not salary.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            errors["basic_salary"] = "Basic salary must be a number."
        else:
            if salary < 0:
                errors["basic_salary"] = "Basic salary cannot be negative."
            elif salary > MAX_SALARY:
                errors["basic_salary"] = "Basic salary is too large."
            else:
                clean["basic_salary"] = float(salary.quantize(Decimal("0.01")))
    return clean, errors


def validate_department(form, db, editing_pk=None):
    """Validate a department form."""
    get = lambda key: (form.get(key) or "").strip()  # noqa: E731
    errors = {}
    clean = {"department_name": get("department_name"), "description": get("description") or None,
             "department_head_id": None}

    name = clean["department_name"]
    if not name:
        errors["department_name"] = "Department name is required."
    elif not 2 <= len(name) <= 100:
        errors["department_name"] = "Department name must be 2 to 100 characters."
    else:
        sql, params = "SELECT id FROM departments WHERE department_name = ? COLLATE NOCASE", [name]
        if editing_pk is not None:
            sql, params = sql + " AND id != ?", params + [editing_pk]
        if db.execute(sql, params).fetchone():
            errors["department_name"] = "A department with this name already exists."

    if clean["description"] and len(clean["description"]) > 500:
        errors["description"] = "Description must be 500 characters or fewer."

    head_text = get("department_head_id")
    if head_text:
        head = None
        if head_text.isdigit():
            head = db.execute(
                "SELECT id FROM employees WHERE id = ? AND is_archived = 0", (int(head_text),)
            ).fetchone()
        if head is None:
            errors["department_head_id"] = "Select a valid employee as department head."
        else:
            clean["department_head_id"] = head["id"]
    return clean, errors


def validate_new_password(current_hash_ok, new_password, confirmation):
    """Validate a password change; returns a list of error messages."""
    problems = []
    if not current_hash_ok:
        problems.append("The current password is incorrect.")
    if len(new_password) < 8 or not re.search(r"[A-Za-z]", new_password) or not re.search(r"\d", new_password):
        problems.append("The new password must be at least 8 characters and include a letter and a number.")
    if new_password != confirmation:
        problems.append("The new password and its confirmation do not match.")
    return problems


