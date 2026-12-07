"""Business logic: validation, CRUD, stock movements and read queries."""
import re
import sqlite3
from datetime import date, datetime, timedelta
from uuid import uuid4

from database import transaction

UNITS = ["Piece", "Box", "Pack", "Carton", "Set", "Pair", "Dozen",
         "Kilogram", "Litre", "Metre", "Roll", "Bottle"]
OUT_REASONS = ["Sale", "Internal Use", "Damaged Goods", "Other"]
ADJUST_REASONS = ["Stock count correction", "Damaged or expired", "Found stock",
                  "Data entry error", "Other"]
TYPE_LABELS = {"IN": "Stock In", "OUT": "Stock Out", "ADJUSTMENT": "Adjustment"}
TYPE_PREFIX = {"IN": "STI", "OUT": "STO", "ADJUSTMENT": "ADJ"}

# Single definition of the stock status rule (products must be aliased as "p").
STATUS_SQL = ("CASE WHEN p.current_stock = 0 THEN 'Out of Stock' "
              "WHEN p.current_stock <= p.minimum_stock THEN 'Low Stock' "
              "ELSE 'In Stock' END")
STATUS_FILTERS = {
    "in": "p.current_stock > p.minimum_stock",
    "low": "p.current_stock > 0 AND p.current_stock <= p.minimum_stock",
    "out": "p.current_stock = 0",
}

PRODUCT_SELECT = f"""
    SELECT p.*, c.category_name, s.supplier_name,
           {STATUS_SQL} AS status,
           ROUND(p.current_stock * p.purchase_price, 2) AS stock_value
    FROM products p
    JOIN categories c ON c.id = p.category_id
    LEFT JOIN suppliers s ON s.id = p.supplier_id
"""
TX_SELECT = """
    SELECT t.*, p.product_id AS product_code, p.product_name, p.sku, p.unit,
           c.category_name, s.supplier_name
    FROM stock_transactions t
    JOIN products p ON p.id = t.product_id
    JOIN categories c ON c.id = p.category_id
    LEFT JOIN suppliers s ON s.id = t.supplier_id
"""

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+()\-.\s]{7,20}$")
SKU_RE = re.compile(r"^[A-Z0-9][A-Z0-9._/\-]{0,39}$")


class ValidationError(Exception):
    """Invalid user input. ``errors`` maps form field names to messages."""

    def __init__(self, errors):
        super().__init__("; ".join(errors.values()))
        self.errors = errors


class BusinessRuleError(Exception):
    """An operation that is refused to protect data integrity."""


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def stock_status(stock, minimum):
    if stock == 0:
        return "Out of Stock"
    return "Low Stock" if stock <= minimum else "In Stock"


def like_pattern(text):
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _text(form, key):
    return (form.get(key) or "").strip()


def _max_length(errors, key, value, limit, label):
    if len(value) > limit:
        errors[key] = f"{label} must be {limit} characters or fewer."


def _whole_number(form, key, errors, label, minimum=0, required=True):
    raw = _text(form, key)
    if not raw:
        if required:
            errors[key] = f"{label} is required."
        return None
    if not re.fullmatch(r"[+-]?\d{1,9}", raw):
        errors[key] = f"{label} must be a whole number."
        return None
    value = int(raw)
    if value < minimum:
        errors[key] = f"{label} must be {minimum:,} or more."
        return None
    return value


def _price(form, key, errors, label):
    raw = _text(form, key)
    if not raw:
        errors[key] = f"{label} is required."
        return None
    if not re.fullmatch(r"\d{1,9}(\.\d{1,2})?", raw):
        errors[key] = f"{label} must be an amount such as 149.50 (no negatives, 2 decimals max)."
        return None
    return float(raw)


def _transaction_date(form, errors, key="transaction_date"):
    raw = _text(form, key)
    if not raw:
        return date.today().isoformat()
    try:
        parsed = datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        errors[key] = "Enter a valid date."
        return None
    if parsed > date.today():
        errors[key] = "The date cannot be in the future."
        return None
    if parsed.year < 2000:
        errors[key] = "Enter a date from the year 2000 onwards."
        return None
    return parsed.isoformat()


def _paginate(conn, sql, params, page, per_page, order_by):
    """Run a SELECT with paging. ``sql`` and ``order_by`` are code constants;
    all user values travel in ``params``."""
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    pages = max(1, -(-total // per_page))
    page = min(max(page, 1), pages)
    rows = conn.execute(f"{sql} ORDER BY {order_by} LIMIT ? OFFSET ?",
                        (*params, per_page, (page - 1) * per_page)).fetchall()
    return {"rows": rows, "page": page, "pages": pages,
            "total": total, "per_page": per_page}


def _where(clauses):
    return " WHERE " + " AND ".join(clauses) if clauses else ""


# --------------------------------------------------------------------------
# Categories
# --------------------------------------------------------------------------
def validate_category(conn, form, row_id=None):
    errors = {}
    name = _text(form, "category_name")
    description = _text(form, "description")
    if not name:
        errors["category_name"] = "Category name is required."
    else:
        _max_length(errors, "category_name", name, 80, "Category name")
    _max_length(errors, "description", description, 300, "Description")
    if "category_name" not in errors and conn.execute(
            "SELECT 1 FROM categories WHERE category_name = ? AND id IS NOT ?",
            (name, row_id)).fetchone():
        errors["category_name"] = f"A category named “{name}” already exists."
    if errors:
        raise ValidationError(errors)
    return {"category_name": name, "description": description}


def create_category(conn, data):
    with transaction(conn):
        try:
            cursor = conn.execute(
                "INSERT INTO categories (category_name, description) VALUES (?, ?)",
                (data["category_name"], data["description"]))
        except sqlite3.IntegrityError as error:
            raise ValidationError({"category_name": "That category already exists."}) from error
    return cursor.lastrowid


def update_category(conn, row_id, data):
    with transaction(conn):
        try:
            cursor = conn.execute(
                "UPDATE categories SET category_name = ?, description = ? WHERE id = ?",
                (data["category_name"], data["description"], row_id))
        except sqlite3.IntegrityError as error:
            raise ValidationError({"category_name": "That category already exists."}) from error
        if cursor.rowcount == 0:
            raise BusinessRuleError("Category not found.")


def delete_category(conn, row_id):
    category = get_category(conn, row_id)
    if category is None:
        raise BusinessRuleError("Category not found.")
    in_use = conn.execute("SELECT COUNT(*) FROM products WHERE category_id = ?",
                          (row_id,)).fetchone()[0]
    if in_use:
        raise BusinessRuleError(
            f"“{category['category_name']}” is assigned to {in_use} product(s). "
            "Move those products to another category first.")
    with transaction(conn):
        conn.execute("DELETE FROM categories WHERE id = ?", (row_id,))
    return category["category_name"]


def get_category(conn, row_id):
    return conn.execute("SELECT * FROM categories WHERE id = ?", (row_id,)).fetchone()


def all_categories(conn):
    return conn.execute(
        "SELECT * FROM categories ORDER BY category_name COLLATE NOCASE").fetchall()


def list_categories(conn, q=""):
    sql = ("SELECT c.*, COUNT(p.id) AS product_count FROM categories c "
           "LEFT JOIN products p ON p.category_id = c.id")
    params = []
    if q:
        sql += (" WHERE c.category_name LIKE ? ESCAPE '\\' OR c.description LIKE ? ESCAPE '\\'"
                " OR printf('CAT-%03d', c.id) LIKE ? ESCAPE '\\'")
        params = [like_pattern(q)] * 3
    sql += " GROUP BY c.id ORDER BY c.category_name COLLATE NOCASE"
    return conn.execute(sql, params).fetchall()


# --------------------------------------------------------------------------
# Suppliers
# --------------------------------------------------------------------------
def validate_supplier(conn, form, row_id=None):
    errors = {}
    name = _text(form, "supplier_name")
    contact = _text(form, "contact_person")
    email = _text(form, "email")
    phone = _text(form, "phone")
    address = _text(form, "address")
    if not name:
        errors["supplier_name"] = "Supplier name is required."
    else:
        _max_length(errors, "supplier_name", name, 120, "Supplier name")
    _max_length(errors, "contact_person", contact, 80, "Contact person")
    _max_length(errors, "address", address, 250, "Address")
    if email and (len(email) > 120 or not EMAIL_RE.match(email)):
        errors["email"] = "Enter a valid email address."
    if phone and not PHONE_RE.match(phone):
        errors["phone"] = "Enter a valid phone number (7-20 digits, may include + - ( ))."
    if "supplier_name" not in errors and conn.execute(
            "SELECT 1 FROM suppliers WHERE supplier_name = ? AND id IS NOT ?",
            (name, row_id)).fetchone():
        errors["supplier_name"] = f"A supplier named “{name}” already exists."
    if email and "email" not in errors and conn.execute(
            "SELECT 1 FROM suppliers WHERE email = ? COLLATE NOCASE AND id IS NOT ?",
            (email, row_id)).fetchone():
        errors["email"] = "Another supplier already uses this email address."
    if errors:
        raise ValidationError(errors)
    return {"supplier_name": name, "contact_person": contact,
            "email": email or None, "phone": phone, "address": address}


def create_supplier(conn, data):
    with transaction(conn):
        try:
            cursor = conn.execute(
                "INSERT INTO suppliers (supplier_id, supplier_name, contact_person, email, phone, address) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (f"TMP-{uuid4().hex}", data["supplier_name"], data["contact_person"],
                 data["email"], data["phone"], data["address"]))
        except sqlite3.IntegrityError as error:
            raise ValidationError({"supplier_name": "This supplier already exists."}) from error
        row_id = cursor.lastrowid
        conn.execute("UPDATE suppliers SET supplier_id = ? WHERE id = ?",
                     (f"SUP-{row_id:03d}", row_id))
    return row_id


def update_supplier(conn, row_id, data):
    with transaction(conn):
        try:
            cursor = conn.execute(
                "UPDATE suppliers SET supplier_name = ?, contact_person = ?, email = ?, "
                "phone = ?, address = ? WHERE id = ?",
                (data["supplier_name"], data["contact_person"], data["email"],
                 data["phone"], data["address"], row_id))
        except sqlite3.IntegrityError as error:
            raise ValidationError({"supplier_name": "This supplier already exists."}) from error
        if cursor.rowcount == 0:
            raise BusinessRuleError("Supplier not found.")


def delete_supplier(conn, row_id):
    supplier = get_supplier(conn, row_id)
    if supplier is None:
        raise BusinessRuleError("Supplier not found.")
    products = conn.execute("SELECT COUNT(*) FROM products WHERE supplier_id = ?",
                            (row_id,)).fetchone()[0]
    movements = conn.execute("SELECT COUNT(*) FROM stock_transactions WHERE supplier_id = ?",
                             (row_id,)).fetchone()[0]
    if products or movements:
        raise BusinessRuleError(
            f"{supplier['supplier_name']} is linked to {products} product(s) and "
            f"{movements} stock transaction(s), so it cannot be deleted.")
    with transaction(conn):
        conn.execute("DELETE FROM suppliers WHERE id = ?", (row_id,))
    return supplier["supplier_name"]


def get_supplier(conn, row_id):
    return conn.execute("SELECT * FROM suppliers WHERE id = ?", (row_id,)).fetchone()


def all_suppliers(conn):
    return conn.execute(
        "SELECT * FROM suppliers ORDER BY supplier_name COLLATE NOCASE").fetchall()


def list_suppliers(conn, q=""):
    sql = ("SELECT s.*, COUNT(p.id) AS product_count FROM suppliers s "
           "LEFT JOIN products p ON p.supplier_id = s.id")
    params = []
    if q:
        sql += (" WHERE s.supplier_name LIKE ? ESCAPE '\\' OR s.contact_person LIKE ? ESCAPE '\\'"
                " OR s.email LIKE ? ESCAPE '\\' OR s.phone LIKE ? ESCAPE '\\'"
                " OR s.supplier_id LIKE ? ESCAPE '\\'")
        params = [like_pattern(q)] * 5
    sql += " GROUP BY s.id ORDER BY s.supplier_name COLLATE NOCASE"
    return conn.execute(sql, params).fetchall()


# --------------------------------------------------------------------------
# Products
# --------------------------------------------------------------------------
def validate_product(conn, form, creating=True, row_id=None):
    errors = {}
    sku = _text(form, "sku").upper()
    name = _text(form, "product_name")
    description = _text(form, "description")
    location = _text(form, "storage_location")
    unit = _text(form, "unit")

    if not sku:
        errors["sku"] = "SKU is required."
    elif not SKU_RE.match(sku):
        errors["sku"] = "SKU may use letters, numbers, dots, dashes and slashes (max 40 characters)."
    elif conn.execute("SELECT 1 FROM products WHERE sku = ? AND id IS NOT ?",
                      (sku, row_id)).fetchone():
        errors["sku"] = f"SKU {sku} is already used by another product."

    if not name:
        errors["product_name"] = "Product name is required."
    else:
        _max_length(errors, "product_name", name, 120, "Product name")
    _max_length(errors, "description", description, 500, "Description")
    _max_length(errors, "storage_location", location, 80, "Storage location")

    category_id = _whole_number(form, "category_id", errors, "Category", minimum=1)
    if category_id is not None and get_category(conn, category_id) is None:
        errors["category_id"] = "Choose an existing category."
    supplier_id = _whole_number(form, "supplier_id", errors, "Supplier", minimum=1, required=False)
    if supplier_id is not None and get_supplier(conn, supplier_id) is None:
        errors["supplier_id"] = "Choose an existing supplier."
    if unit not in UNITS:
        errors["unit"] = "Choose a unit of measurement."

    purchase_price = _price(form, "purchase_price", errors, "Purchase price")
    selling_price = _price(form, "selling_price", errors, "Selling price")
    minimum = _whole_number(form, "minimum_stock", errors, "Minimum stock level")
    maximum = _whole_number(form, "maximum_stock", errors, "Maximum stock level", required=False)
    current = None
    if creating:
        current = _whole_number(form, "current_stock", errors, "Current stock")
    if maximum is not None and minimum is not None and maximum < minimum:
        errors["maximum_stock"] = "Maximum stock level cannot be below the minimum level."
    if creating and maximum is not None and current is not None and current > maximum \
            and "maximum_stock" not in errors:
        errors["current_stock"] = "Current stock cannot exceed the maximum stock level."

    if errors:
        raise ValidationError(errors)
    return {"sku": sku, "product_name": name, "description": description,
            "category_id": category_id, "supplier_id": supplier_id, "unit": unit,
            "purchase_price": purchase_price, "selling_price": selling_price,
            "current_stock": current, "minimum_stock": minimum,
            "maximum_stock": maximum, "storage_location": location}


def _integrity_to_validation(error):
    if "UNIQUE" in str(error).upper():
        return ValidationError({"sku": "This SKU is already used by another product."})
    return ValidationError({"sku": "A value is outside the allowed range."})


def create_product(conn, data):
    """Insert a product. Opening stock is recorded as a Stock In transaction so
    the history always explains the current quantity."""
    with transaction(conn):
        try:
            cursor = conn.execute(
                "INSERT INTO products (product_id, sku, product_name, description, category_id, "
                "supplier_id, unit, purchase_price, selling_price, current_stock, minimum_stock, "
                "maximum_stock, storage_location) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"TMP-{uuid4().hex}", data["sku"], data["product_name"], data["description"],
                 data["category_id"], data["supplier_id"], data["unit"], data["purchase_price"],
                 data["selling_price"], data["current_stock"], data["minimum_stock"],
                 data["maximum_stock"], data["storage_location"]))
        except sqlite3.IntegrityError as error:
            raise _integrity_to_validation(error) from error
        row_id = cursor.lastrowid
        conn.execute("UPDATE products SET product_id = ? WHERE id = ?",
                     (f"PRD-{row_id:04d}", row_id))
        opening = data["current_stock"]
        if opening > 0:
            _insert_transaction(conn, row_id, "IN", opening, 0, opening, data["purchase_price"],
                                data["supplier_id"], "", "Opening stock",
                                "Initial stock recorded when the product was added.",
                                date.today().isoformat())
    return row_id


def update_product(conn, row_id, data):
    """Update descriptive fields only. Stock quantity changes go through stock movements."""
    with transaction(conn):
        try:
            cursor = conn.execute(
                "UPDATE products SET sku = ?, product_name = ?, description = ?, category_id = ?, "
                "supplier_id = ?, unit = ?, purchase_price = ?, selling_price = ?, "
                "minimum_stock = ?, maximum_stock = ?, storage_location = ?, updated_at = ? "
                "WHERE id = ?",
                (data["sku"], data["product_name"], data["description"], data["category_id"],
                 data["supplier_id"], data["unit"], data["purchase_price"], data["selling_price"],
                 data["minimum_stock"], data["maximum_stock"], data["storage_location"],
                 now_text(), row_id))
        except sqlite3.IntegrityError as error:
            raise _integrity_to_validation(error) from error
        if cursor.rowcount == 0:
            raise BusinessRuleError("Product not found.")


def delete_product(conn, row_id):
    product = get_product(conn, row_id)
    if product is None:
        raise BusinessRuleError("Product not found.")
    movements = conn.execute("SELECT COUNT(*) FROM stock_transactions WHERE product_id = ?",
                             (row_id,)).fetchone()[0]
    if movements:
        raise BusinessRuleError(
            f"{product['product_name']} has {movements} stock transaction(s) on record and cannot "
            "be deleted. Its history is needed for audit trails and reports.")
    with transaction(conn):
        conn.execute("DELETE FROM products WHERE id = ?", (row_id,))
    return product["product_name"]


def get_product(conn, row_id):
    return conn.execute(PRODUCT_SELECT + " WHERE p.id = ?", (row_id,)).fetchone()


def all_products(conn):
    return conn.execute(PRODUCT_SELECT + " ORDER BY p.product_name COLLATE NOCASE").fetchall()


def search_products(conn, q="", category=None, supplier=None, status="", page=1, per_page=15):
    clauses, params = [], []
    if q:
        clauses.append("(p.product_name LIKE ? ESCAPE '\\' OR p.product_id LIKE ? ESCAPE '\\' "
                        "OR p.sku LIKE ? ESCAPE '\\' OR c.category_name LIKE ? ESCAPE '\\' "
                        "OR s.supplier_name LIKE ? ESCAPE '\\')")
        params += [like_pattern(q)] * 5
    if category:
        clauses.append("p.category_id = ?")
        params.append(category)
    if supplier:
        clauses.append("p.supplier_id = ?")
        params.append(supplier)
    if status in STATUS_FILTERS:
        clauses.append(f"({STATUS_FILTERS[status]})")
    return _paginate(conn, PRODUCT_SELECT + _where(clauses), params, page, per_page,
                     "p.product_name COLLATE NOCASE, p.id")


# --------------------------------------------------------------------------
# Stock movements
# --------------------------------------------------------------------------
def _insert_transaction(conn, product_row_id, kind, quantity, previous, new, unit_price,
                        supplier_id, reference, reason, notes, tx_date):
    sequence = conn.execute("SELECT COUNT(*) FROM stock_transactions WHERE transaction_type = ?",
                            (kind,)).fetchone()[0] + 1
    transaction_id = f"{TYPE_PREFIX[kind]}-{sequence:05d}"
    conn.execute(
        "INSERT INTO stock_transactions (transaction_id, product_id, transaction_type, quantity, "
        "previous_stock, new_stock, unit_price, supplier_id, reference_number, reason, notes, "
        "transaction_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (transaction_id, product_row_id, kind, quantity, previous, new, unit_price,
         supplier_id, reference, reason, notes, tx_date))
    return transaction_id


def _product_row(conn, product_id):
    row = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
    if row is None:
        raise BusinessRuleError("The selected product no longer exists.")
    return row


def _product_from_form(conn, form, errors):
    raw = _text(form, "product_id")
    if not raw.isdigit():
        errors["product_id"] = "Select a product."
        return None
    row = conn.execute("SELECT * FROM products WHERE id = ?", (int(raw),)).fetchone()
    if row is None:
        errors["product_id"] = "The selected product does not exist."
        return None
    return row


def _common_fields(form, errors):
    reference = _text(form, "reference_number")
    notes = _text(form, "notes")
    _max_length(errors, "reference_number", reference, 60, "Reference number")
    _max_length(errors, "notes", notes, 500, "Notes")
    return reference, notes


def parse_stock_in(conn, form):
    errors = {}
    product = _product_from_form(conn, form, errors)
    quantity = _whole_number(form, "quantity", errors, "Quantity received", minimum=1)
    unit_price = _price(form, "unit_price", errors, "Purchase price")
    supplier_id = _whole_number(form, "supplier_id", errors, "Supplier", minimum=1, required=False)
    if supplier_id is not None and get_supplier(conn, supplier_id) is None:
        errors["supplier_id"] = "Choose an existing supplier."
    tx_date = _transaction_date(form, errors)
    reference, notes = _common_fields(form, errors)
    if errors:
        raise ValidationError(errors)
    return {"product_id": product["id"], "quantity": quantity, "unit_price": unit_price,
            "supplier_id": supplier_id, "transaction_date": tx_date,
            "reference_number": reference, "notes": notes}


def parse_stock_out(conn, form):
    errors = {}
    product = _product_from_form(conn, form, errors)
    quantity = _whole_number(form, "quantity", errors, "Quantity issued", minimum=1)
    reason = _text(form, "reason")
    if reason not in OUT_REASONS:
        errors["reason"] = "Choose a reason."
    tx_date = _transaction_date(form, errors)
    reference, notes = _common_fields(form, errors)
    if reason == "Other" and not notes:
        errors["notes"] = "Add a note explaining the reason."
    if product is not None and quantity is not None and quantity > product["current_stock"]:
        errors["quantity"] = (f"Only {product['current_stock']:,} in stock for "
                              f"{product['product_name']}. The quantity cannot exceed this.")
    if errors:
        raise ValidationError(errors)
    return {"product_id": product["id"], "quantity": quantity, "reason": reason,
            "transaction_date": tx_date, "reference_number": reference, "notes": notes}


def parse_adjustment(conn, form):
    errors = {}
    product = _product_from_form(conn, form, errors)
    new_quantity = _whole_number(form, "new_quantity", errors, "Counted quantity", minimum=0)
    reason = _text(form, "reason")
    if reason not in ADJUST_REASONS:
        errors["reason"] = "A reason is required for every adjustment."
    tx_date = _transaction_date(form, errors)
    reference, notes = _common_fields(form, errors)
    if reason == "Other" and not notes:
        errors["notes"] = "Add a note explaining the reason."
    if product is not None and new_quantity is not None \
            and new_quantity == product["current_stock"]:
        errors["new_quantity"] = "The counted quantity matches the system quantity. Nothing to adjust."
    if errors:
        raise ValidationError(errors)
    return {"product_id": product["id"], "new_quantity": new_quantity, "reason": reason,
            "transaction_date": tx_date, "reference_number": reference, "notes": notes}


def apply_stock_in(conn, product_id, quantity, unit_price, supplier_id, transaction_date,
                   reference_number="", notes="", reason="Purchase"):
    """Receive stock. The product's purchase price becomes the weighted average cost."""
    if quantity < 1:
        raise ValidationError({"quantity": "Quantity received must be 1 or more."})
    with transaction(conn):
        product = _product_row(conn, product_id)
        previous = product["current_stock"]
        new = previous + quantity
        average_cost = round((previous * product["purchase_price"] + quantity * unit_price) / new, 2)
        conn.execute("UPDATE products SET current_stock = ?, purchase_price = ?, updated_at = ? "
                     "WHERE id = ?", (new, average_cost, now_text(), product_id))
        transaction_id = _insert_transaction(conn, product_id, "IN", quantity, previous, new,
                                             unit_price, supplier_id, reference_number, reason,
                                             notes, transaction_date)
    maximum = product["maximum_stock"]
    return {"transaction_id": transaction_id, "previous_stock": previous, "new_stock": new,
            "exceeds_maximum": maximum is not None and new > maximum,
            "product_name": product["product_name"], "unit": product["unit"]}


def apply_stock_out(conn, product_id, quantity, reason, transaction_date,
                    reference_number="", notes=""):
    if quantity < 1:
        raise ValidationError({"quantity": "Quantity issued must be 1 or more."})
    with transaction(conn):
        product = _product_row(conn, product_id)
        previous = product["current_stock"]
        if quantity > previous:
            raise ValidationError({"quantity": (
                f"Only {previous:,} in stock for {product['product_name']}. "
                "The quantity cannot exceed this.")})
        new = previous - quantity
        updated = conn.execute(
            "UPDATE products SET current_stock = current_stock - ?, updated_at = ? "
            "WHERE id = ? AND current_stock >= ?", (quantity, now_text(), product_id, quantity))
        if updated.rowcount != 1:
            raise BusinessRuleError("Stock changed while saving. Please try again.")
        transaction_id = _insert_transaction(conn, product_id, "OUT", quantity, previous, new,
                                             product["purchase_price"], None, reference_number,
                                             reason, notes, transaction_date)
    return {"transaction_id": transaction_id, "previous_stock": previous, "new_stock": new,
            "product_name": product["product_name"], "unit": product["unit"],
            "status": stock_status(new, product["minimum_stock"])}


def apply_adjustment(conn, product_id, new_quantity, reason, transaction_date,
                     reference_number="", notes=""):
    if new_quantity < 0:
        raise ValidationError({"new_quantity": "Counted quantity cannot be negative."})
    if not reason:
        raise ValidationError({"reason": "A reason is required for every adjustment."})
    with transaction(conn):
        product = _product_row(conn, product_id)
        previous = product["current_stock"]
        if new_quantity == previous:
            raise ValidationError({"new_quantity": "The counted quantity matches the system "
                                                   "quantity. Nothing to adjust."})
        conn.execute("UPDATE products SET current_stock = ?, updated_at = ? WHERE id = ?",
                     (new_quantity, now_text(), product_id))
        transaction_id = _insert_transaction(conn, product_id, "ADJUSTMENT",
                                             abs(new_quantity - previous), previous, new_quantity,
                                             product["purchase_price"], None, reference_number,
                                             reason, notes, transaction_date)
    return {"transaction_id": transaction_id, "previous_stock": previous,
            "new_stock": new_quantity, "difference": new_quantity - previous,
            "product_name": product["product_name"]}


# --------------------------------------------------------------------------
# History and dashboard queries
# --------------------------------------------------------------------------
def search_transactions(conn, q="", tx_type="", date_from=None, date_to=None,
                        product_row_id=None, page=1, per_page=20):
    clauses, params = [], []
    if q:
        clauses.append("(t.transaction_id LIKE ? ESCAPE '\\' OR p.product_name LIKE ? ESCAPE '\\' "
                       "OR p.sku LIKE ? ESCAPE '\\' OR p.product_id LIKE ? ESCAPE '\\' "
                       "OR t.reference_number LIKE ? ESCAPE '\\')")
        params += [like_pattern(q)] * 5
    if tx_type in TYPE_LABELS:
        clauses.append("t.transaction_type = ?")
        params.append(tx_type)
    if date_from:
        clauses.append("t.transaction_date >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("t.transaction_date <= ?")
        params.append(date_to)
    if product_row_id:
        clauses.append("t.product_id = ?")
        params.append(product_row_id)
    return _paginate(conn, TX_SELECT + _where(clauses), params, page, per_page,
                     "t.transaction_date DESC, t.id DESC")


def recent_transactions(conn, types=("IN", "OUT", "ADJUSTMENT"), limit=8):
    marks = ",".join("?" * len(types))
    return conn.execute(
        f"{TX_SELECT} WHERE t.transaction_type IN ({marks}) "
        "ORDER BY t.transaction_date DESC, t.id DESC LIMIT ?", (*types, limit)).fetchall()


def dashboard_data(conn):
    today = date.today()
    totals = conn.execute(
        "SELECT COUNT(*) AS total_products, "
        "COALESCE(SUM(current_stock), 0) AS total_units, "
        "COALESCE(SUM(CASE WHEN current_stock = 0 THEN 1 END), 0) AS out_of_stock, "
        "COALESCE(SUM(CASE WHEN current_stock > 0 AND current_stock <= minimum_stock "
        "THEN 1 END), 0) AS low_stock, "
        "ROUND(COALESCE(SUM(current_stock * purchase_price), 0), 2) AS inventory_value "
        "FROM products").fetchone()
    stats = dict(totals)
    flows = {"IN": [0, 0], "OUT": [0, 0]}
    for row in conn.execute(
            "SELECT transaction_type, COALESCE(SUM(quantity), 0) AS units, COUNT(*) AS n "
            "FROM stock_transactions WHERE transaction_date = ? AND transaction_type IN ('IN','OUT') "
            "GROUP BY transaction_type", (today.isoformat(),)):
        flows[row["transaction_type"]] = [row["units"], row["n"]]
    stats.update(in_units=flows["IN"][0], in_count=flows["IN"][1],
                 out_units=flows["OUT"][0], out_count=flows["OUT"][1])

    days = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    per_day = {d.isoformat(): {"IN": 0, "OUT": 0} for d in days}
    for row in conn.execute(
            "SELECT transaction_date, transaction_type, SUM(quantity) AS units "
            "FROM stock_transactions WHERE transaction_date >= ? AND transaction_type IN ('IN','OUT') "
            "GROUP BY transaction_date, transaction_type", (days[0].isoformat(),)):
        if row["transaction_date"] in per_day:
            per_day[row["transaction_date"]][row["transaction_type"]] = row["units"]
    flow_chart = {"labels": [d.strftime("%d %b") for d in days],
                  "stock_in": [per_day[d.isoformat()]["IN"] for d in days],
                  "stock_out": [per_day[d.isoformat()]["OUT"] for d in days]}

    categories = conn.execute(
        "SELECT c.category_name, SUM(p.current_stock) AS units, "
        "ROUND(SUM(p.current_stock * p.purchase_price), 2) AS value "
        "FROM categories c JOIN products p ON p.category_id = c.id "
        "GROUP BY c.id HAVING SUM(p.current_stock) > 0 ORDER BY value DESC").fetchall()
    category_chart = {"labels": [r["category_name"] for r in categories],
                      "values": [r["value"] for r in categories],
                      "units": [r["units"] for r in categories]}

    alerts = conn.execute(
        PRODUCT_SELECT + " WHERE p.current_stock <= p.minimum_stock "
        "ORDER BY (p.current_stock = 0) DESC, p.current_stock ASC, p.product_name LIMIT 8").fetchall()
    return {"stats": stats, "flow_chart": flow_chart, "category_chart": category_chart,
            "alerts": alerts, "recent": recent_transactions(conn, limit=8)}
