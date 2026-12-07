"""Report builders. Every report returns the same structure, which is used for
both the on-screen table and the CSV export so the two always match."""
import csv
import io

import services

REPORTS = {
    "complete": {"title": "Complete Inventory Report", "dated": False, "icon": "bi-card-checklist",
                 "description": "Every product with stock, pricing, location and status."},
    "current_stock": {"title": "Current Stock Report", "dated": False, "icon": "bi-boxes",
                      "description": "Quantity on hand against minimum levels."},
    "low_stock": {"title": "Low Stock Report", "dated": False, "icon": "bi-exclamation-triangle",
                  "description": "Products at or below their minimum level that still have stock."},
    "out_of_stock": {"title": "Out of Stock Report", "dated": False, "icon": "bi-x-octagon",
                     "description": "Products with zero units on hand."},
    "stock_in": {"title": "Stock In Report", "dated": True, "icon": "bi-box-arrow-in-down",
                 "description": "Stock received within the selected dates."},
    "stock_out": {"title": "Stock Out Report", "dated": True, "icon": "bi-box-arrow-up",
                  "description": "Stock issued within the selected dates."},
    "movement": {"title": "Stock Movement History", "dated": True, "icon": "bi-clock-history",
                 "description": "Every stock in, stock out and adjustment."},
    "by_category": {"title": "Category-wise Inventory Report", "dated": False,
                    "icon": "bi-tags", "description": "Stock and value grouped by category."},
    "by_supplier": {"title": "Supplier-wise Inventory Report", "dated": False,
                    "icon": "bi-truck", "description": "Stock and value grouped by supplier."},
    "valuation": {"title": "Inventory Valuation Report", "dated": False, "icon": "bi-cash-stack",
                  "description": "Stock multiplied by purchase price, with retail value."},
}


def _products(conn, category_id, extra=None, order="p.product_name COLLATE NOCASE"):
    sql = services.PRODUCT_SELECT + " WHERE 1 = 1"
    params = []
    if category_id:
        sql += " AND p.category_id = ?"
        params.append(category_id)
    if extra:
        sql += f" AND ({extra})"  # ``extra`` and ``order`` are code constants
    return conn.execute(f"{sql} ORDER BY {order}", params).fetchall()


def _transactions(conn, types, date_from, date_to, category_id):
    sql = (services.TX_SELECT + " WHERE t.transaction_type IN (%s)" % ",".join("?" * len(types)))
    params = list(types)
    if date_from:
        sql += " AND t.transaction_date >= ?"
        params.append(date_from)
    if date_to:
        sql += " AND t.transaction_date <= ?"
        params.append(date_to)
    if category_id:
        sql += " AND p.category_id = ?"
        params.append(category_id)
    return conn.execute(sql + " ORDER BY t.transaction_date DESC, t.id DESC", params).fetchall()


def _value(rows):
    return round(sum(r["stock_value"] for r in rows), 2)


def _units(rows):
    return sum(r["current_stock"] for r in rows)


def _complete(conn, date_from, date_to, category_id):
    rows = _products(conn, category_id)
    columns = [("Product ID", "text"), ("Product", "text"), ("SKU", "text"), ("Category", "text"),
               ("Supplier", "text"), ("Unit", "text"), ("Stock", "int"), ("Min", "int"),
               ("Max", "int"), ("Purchase price", "money"), ("Selling price", "money"),
               ("Stock value", "money"), ("Location", "text"), ("Status", "status")]
    data = [[r["product_id"], r["product_name"], r["sku"], r["category_name"],
             r["supplier_name"] or "Unassigned", r["unit"], r["current_stock"],
             r["minimum_stock"], r["maximum_stock"], r["purchase_price"], r["selling_price"],
             r["stock_value"], r["storage_location"], r["status"]] for r in rows]
    summary = [("Products", len(rows), "int"), ("Stock units", _units(rows), "int"),
               ("Inventory value", _value(rows), "money"),
               ("Low stock", sum(r["status"] == "Low Stock" for r in rows), "int"),
               ("Out of stock", sum(r["status"] == "Out of Stock" for r in rows), "int")]
    return columns, data, summary


def _current_stock(conn, date_from, date_to, category_id):
    rows = _products(conn, category_id)
    columns = [("Product ID", "text"), ("Product", "text"), ("SKU", "text"), ("Category", "text"),
               ("Stock", "int"), ("Unit", "text"), ("Min", "int"), ("Status", "status")]
    data = [[r["product_id"], r["product_name"], r["sku"], r["category_name"],
             r["current_stock"], r["unit"], r["minimum_stock"], r["status"]] for r in rows]
    summary = [("Products", len(rows), "int"), ("Stock units", _units(rows), "int"),
               ("In stock", sum(r["status"] == "In Stock" for r in rows), "int")]
    return columns, data, summary


def _shortage(conn, category_id, condition, label):
    rows = _products(conn, category_id, condition, "p.current_stock, p.product_name COLLATE NOCASE")
    columns = [("Product ID", "text"), ("Product", "text"), ("SKU", "text"), ("Category", "text"),
               ("Supplier", "text"), ("Stock", "int"), ("Min", "int"),
               ("Units to minimum", "int"), ("Unit", "text"), ("Status", "status")]
    data = [[r["product_id"], r["product_name"], r["sku"], r["category_name"],
             r["supplier_name"] or "Unassigned", r["current_stock"], r["minimum_stock"],
             max(r["minimum_stock"] - r["current_stock"], 0), r["unit"], r["status"]]
            for r in rows]
    summary = [(label, len(rows), "int"), ("Units on hand", _units(rows), "int")]
    return columns, data, summary


def _low_stock(conn, date_from, date_to, category_id):
    return _shortage(conn, category_id, services.STATUS_FILTERS["low"], "Low stock items")


def _out_of_stock(conn, date_from, date_to, category_id):
    return _shortage(conn, category_id, services.STATUS_FILTERS["out"], "Out of stock items")


def _stock_in(conn, date_from, date_to, category_id):
    rows = _transactions(conn, ("IN",), date_from, date_to, category_id)
    columns = [("Date", "date"), ("Transaction", "text"), ("Product", "text"), ("SKU", "text"),
               ("Category", "text"), ("Quantity", "int"), ("Unit price", "money"),
               ("Total value", "money"), ("Supplier", "text"), ("Reference", "text")]
    data = [[r["transaction_date"], r["transaction_id"], r["product_name"], r["sku"],
             r["category_name"], r["quantity"], r["unit_price"],
             round(r["quantity"] * r["unit_price"], 2), r["supplier_name"] or "Unassigned",
             r["reference_number"]] for r in rows]
    summary = [("Transactions", len(rows), "int"),
               ("Units received", sum(r["quantity"] for r in rows), "int"),
               ("Total value", round(sum(r[7] for r in data), 2), "money")]
    return columns, data, summary


def _stock_out(conn, date_from, date_to, category_id):
    rows = _transactions(conn, ("OUT",), date_from, date_to, category_id)
    columns = [("Date", "date"), ("Transaction", "text"), ("Product", "text"), ("SKU", "text"),
               ("Category", "text"), ("Quantity", "int"), ("Unit cost", "money"),
               ("Cost value", "money"), ("Reason", "text"), ("Reference", "text")]
    data = [[r["transaction_date"], r["transaction_id"], r["product_name"], r["sku"],
             r["category_name"], r["quantity"], r["unit_price"],
             round(r["quantity"] * r["unit_price"], 2), r["reason"], r["reference_number"]]
            for r in rows]
    summary = [("Transactions", len(rows), "int"),
               ("Units issued", sum(r["quantity"] for r in rows), "int"),
               ("Cost value", round(sum(r[7] for r in data), 2), "money")]
    return columns, data, summary


def _movement(conn, date_from, date_to, category_id):
    rows = _transactions(conn, ("IN", "OUT", "ADJUSTMENT"), date_from, date_to, category_id)
    columns = [("Date", "date"), ("Transaction", "text"), ("Type", "type"), ("Product", "text"),
               ("SKU", "text"), ("Change", "signed"), ("Previous stock", "int"),
               ("New stock", "int"), ("Reference", "text"), ("Reason", "text")]
    data = [[r["transaction_date"], r["transaction_id"], r["transaction_type"], r["product_name"],
             r["sku"], r["new_stock"] - r["previous_stock"], r["previous_stock"],
             r["new_stock"], r["reference_number"], r["reason"]] for r in rows]
    summary = [("Transactions", len(rows), "int"),
               ("Units in", sum(r["quantity"] for r in rows if r["transaction_type"] == "IN"), "int"),
               ("Units out", sum(r["quantity"] for r in rows if r["transaction_type"] == "OUT"), "int"),
               ("Net adjustments",
                sum(r["new_stock"] - r["previous_stock"] for r in rows
                    if r["transaction_type"] == "ADJUSTMENT"), "signed")]
    return columns, data, summary


_GROUP_COLUMNS = [("Products", "int"), ("Stock units", "int"), ("Stock value", "money"),
                  ("Share of value", "percent"), ("Low stock", "int"), ("Out of stock", "int")]
_GROUP_AGGREGATES = (
    "COUNT(p.id) AS products, COALESCE(SUM(p.current_stock), 0) AS units, "
    "ROUND(COALESCE(SUM(p.current_stock * p.purchase_price), 0), 2) AS value, "
    "COALESCE(SUM(CASE WHEN p.current_stock > 0 AND p.current_stock <= p.minimum_stock "
    "THEN 1 END), 0) AS low, COALESCE(SUM(CASE WHEN p.current_stock = 0 THEN 1 END), 0) AS out")


def _grouped(label, rows):
    total = sum(r[3] for r in rows)
    data = [[r[0], r[1], r[2], r[3], (r[3] / total * 100) if total else 0.0, r[4], r[5]]
            for r in rows]
    summary = [(label, len(rows), "int"), ("Stock units", sum(r[2] for r in rows), "int"),
               ("Inventory value", round(total, 2), "money")]
    return data, summary


def _by_category(conn, date_from, date_to, category_id):
    sql = (f"SELECT c.category_name, {_GROUP_AGGREGATES} FROM categories c "
           "LEFT JOIN products p ON p.category_id = c.id")
    params = []
    if category_id:
        sql += " WHERE c.id = ?"
        params.append(category_id)
    rows = conn.execute(sql + " GROUP BY c.id ORDER BY value DESC, c.category_name", params).fetchall()
    data, summary = _grouped("Categories", [tuple(r) for r in rows])
    return [("Category", "text")] + _GROUP_COLUMNS, data, summary


def _by_supplier(conn, date_from, date_to, category_id):
    join_filter = " AND p.category_id = ?" if category_id else ""
    params = [category_id] if category_id else []
    rows = [tuple(r) for r in conn.execute(
        f"SELECT s.supplier_name, {_GROUP_AGGREGATES} FROM suppliers s "
        f"LEFT JOIN products p ON p.supplier_id = s.id{join_filter} "
        "GROUP BY s.id ORDER BY value DESC, s.supplier_name", params).fetchall()]
    unassigned = conn.execute(
        f"SELECT 'Unassigned', {_GROUP_AGGREGATES} FROM products p "
        f"WHERE p.supplier_id IS NULL{join_filter}", params).fetchone()
    if unassigned[1]:
        rows.append(tuple(unassigned))
    rows.sort(key=lambda r: (-r[3], r[0].lower()))
    data, summary = _grouped("Suppliers", rows)
    return [("Supplier", "text")] + _GROUP_COLUMNS, data, summary


def _valuation(conn, date_from, date_to, category_id):
    rows = _products(conn, category_id, order="stock_value DESC, p.product_name COLLATE NOCASE")
    columns = [("Product ID", "text"), ("Product", "text"), ("SKU", "text"), ("Category", "text"),
               ("Stock", "int"), ("Unit", "text"), ("Purchase price", "money"),
               ("Stock value", "money"), ("Selling price", "money"), ("Retail value", "money"),
               ("Potential margin", "money")]
    data = []
    for r in rows:
        retail = round(r["current_stock"] * r["selling_price"], 2)
        data.append([r["product_id"], r["product_name"], r["sku"], r["category_name"],
                     r["current_stock"], r["unit"], r["purchase_price"], r["stock_value"],
                     r["selling_price"], retail, round(retail - r["stock_value"], 2)])
    cost, retail = round(sum(r[7] for r in data), 2), round(sum(r[9] for r in data), 2)
    summary = [("Stock units", _units(rows), "int"), ("Inventory value (cost)", cost, "money"),
               ("Retail value", retail, "money"), ("Potential margin", round(retail - cost, 2), "money")]
    return columns, data, summary


_BUILDERS = {"complete": _complete, "current_stock": _current_stock, "low_stock": _low_stock,
             "out_of_stock": _out_of_stock, "stock_in": _stock_in, "stock_out": _stock_out,
             "movement": _movement, "by_category": _by_category, "by_supplier": _by_supplier,
             "valuation": _valuation}


def build_report(conn, key, date_from=None, date_to=None, category_id=None):
    if key not in REPORTS:
        raise KeyError(key)
    if not REPORTS[key]["dated"]:
        date_from = date_to = None
    columns, rows, summary = _BUILDERS[key](conn, date_from, date_to, category_id)
    return {"key": key, **REPORTS[key], "columns": columns, "rows": rows, "summary": summary,
            "date_from": date_from, "date_to": date_to, "category_id": category_id}


def _csv_cell(value, kind):
    if value is None:
        return ""
    if kind == "money":
        return f"{value:.2f}"
    if kind == "percent":
        return f"{value:.1f}"
    if kind in ("int", "signed"):
        return int(value)
    text = str(value)
    if kind == "text" and text and text[0] in "=+-@\t\r":
        return "'" + text  # neutralise spreadsheet formula injection
    return text


def to_csv(report):
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([label for label, _ in report["columns"]])
    for row in report["rows"]:
        writer.writerow([_csv_cell(v, kind) for v, (_, kind) in zip(row, report["columns"])])
    return buffer.getvalue()
