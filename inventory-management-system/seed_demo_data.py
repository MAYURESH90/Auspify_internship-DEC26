"""Optional: load realistic sample data so the application can be demonstrated.

Usage:  python seed_demo_data.py
All records are created through the same service functions the web forms use,
so stock levels, history and valuation stay consistent. The script refuses to
run if the database already contains products.
"""
import os
import random
import sys
from datetime import date, timedelta

import database
import services
from app import BASE_DIR

DB_PATH = os.path.join(BASE_DIR, "database", "inventory.db")

CATEGORIES = [
    ("Electronics", "Computers, monitors and power equipment"),
    ("Computer Accessories", "Peripherals, cables and storage"),
    ("Stationery", "Paper, pens and desk supplies"),
    ("Office Furniture", "Chairs, desks and storage units"),
    ("Packaging", "Cartons, tape and protective materials"),
    ("Cleaning Supplies", "Sanitation and housekeeping consumables"),
]
SUPPLIERS = [
    ("Northwind Electronics Pvt Ltd", "Aarav Mehta", "sales@northwind-electronics.example", "+91 22 4000 1101", "Andheri East, Mumbai 400069"),
    ("Bharat IT Distributors", "Neha Kulkarni", "orders@bharatit.example", "+91 20 4100 2202", "Hinjewadi Phase 1, Pune 411057"),
    ("Sahyadri Office Supplies", "Rohan Patil", "accounts@sahyadri-office.example", "+91 20 4200 3303", "Bhosari MIDC, Pune 411026"),
    ("Pioneer Furniture Works", "Meera Joshi", "contact@pioneerfurniture.example", "+91 253 400 4404", "Ambad MIDC, Nashik 422010"),
    ("Konkan Packaging Co.", "Imran Shaikh", "dispatch@konkanpack.example", "+91 22 4300 5505", "Taloja, Navi Mumbai 410208"),
]
# sku, name, category, supplier index, unit, cost, price, min, max, location, opening stock
PRODUCTS = [
    ("EL-LAP-001", 'Laptop 15.6" Core i5', 0, 0, "Piece", 42000, 48500, 5, 30, "Rack A1", 18),
    ("EL-MON-002", "24-inch LED Monitor", 0, 0, "Piece", 8500, 10500, 8, 40, "Rack A2", 25),
    ("EL-UPS-003", "UPS 1 kVA", 0, 0, "Piece", 3800, 4600, 5, 25, "Rack A3", 12),
    ("EL-WBC-004", "HD Webcam", 0, 1, "Piece", 1100, 1599, 10, 60, "Rack A4", 40),
    ("CA-KEY-001", "Wireless Keyboard", 1, 1, "Piece", 650, 999, 15, 80, "Rack B1", 60),
    ("CA-MOU-002", "Optical Mouse", 1, 1, "Piece", 280, 449, 20, 120, "Rack B1", 90),
    ("CA-HDD-003", "External HDD 1 TB", 1, 1, "Piece", 3300, 4199, 8, 40, "Rack B2", 22),
    ("CA-USB-004", "USB-C Cable 1 m", 1, 1, "Piece", 120, 249, 30, 200, "Bin B3", 140),
    ("CA-PEN-005", "Pen Drive 64 GB", 1, 1, "Piece", 380, 599, 20, 100, "Bin B3", 70),
    ("ST-A4P-001", "A4 Copier Paper (500 sheets)", 2, 2, "Pack", 285, 360, 40, 300, "Shelf C1", 200),
    ("ST-BPN-002", "Ball Pen Blue (Box of 50)", 2, 2, "Box", 140, 210, 15, 100, "Shelf C2", 55),
    ("ST-NTB-003", "Notebook A5 Ruled", 2, 2, "Piece", 38, 65, 50, 400, "Shelf C2", 260),
    ("ST-STP-004", "Stapler Heavy Duty", 2, 2, "Piece", 190, 320, 10, 60, "Shelf C3", 30),
    ("ST-MRK-005", "Whiteboard Marker (Set of 4)", 2, 2, "Set", 95, 160, 25, 150, "Shelf C3", 80),
    ("OF-CHR-001", "Ergonomic Office Chair", 3, 3, "Piece", 5200, 7400, 4, 20, "Warehouse D1", 10),
    ("OF-DSK-002", "Height-Adjustable Desk", 3, 3, "Piece", 11500, 15900, 3, 15, "Warehouse D2", 6),
    ("OF-CAB-003", "Steel Filing Cabinet", 3, 3, "Piece", 6200, 8300, 3, 12, "Warehouse D2", 7),
    ("PK-BOX-001", "Corrugated Carton Medium", 4, 4, "Piece", 22, 38, 100, 800, "Bay E1", 500),
    ("PK-TAP-002", "Packing Tape 48 mm", 4, 4, "Roll", 42, 70, 60, 400, "Bay E1", 250),
    ("PK-BUB-003", "Bubble Wrap Roll 50 m", 4, 4, "Roll", 410, 640, 10, 60, "Bay E2", 35),
    ("CL-SAN-001", "Hand Sanitizer 500 ml", 5, 2, "Bottle", 120, 190, 30, 200, "Bay F1", 120),
    ("CL-WIP-002", "Disinfectant Wipes", 5, 2, "Pack", 150, 240, 25, 150, "Bay F1", 85),
    ("CL-TIS-003", "Facial Tissue Box", 5, 2, "Box", 45, 80, 40, 300, "Bay F2", 180),
]
# Products pushed to a low / zero level at the end so alerts have real data.
FORCE_LOW = {"EL-UPS-003", "CA-HDD-003", "OF-DSK-002", "PK-BUB-003"}
FORCE_ZERO = {"OF-CAB-003", "CL-WIP-002"}


def main():
    database.init_db(DB_PATH)
    conn = database.connect(DB_PATH)
    if conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]:
        print("The database already contains products. Nothing was changed.")
        return 1
    rng = random.Random(2026)
    today = date.today()
    day = lambda offset: (today - timedelta(days=offset)).isoformat()

    category_ids = [services.create_category(conn, {"category_name": n, "description": d})
                    for n, d in CATEGORIES]
    supplier_ids = [services.create_supplier(conn, {
        "supplier_name": n, "contact_person": c, "email": e, "phone": p, "address": a})
        for n, c, e, p, a in SUPPLIERS]

    ids = {}
    for sku, name, cat, sup, unit, cost, price, minimum, maximum, location, opening in PRODUCTS:
        ids[sku] = services.create_product(conn, {
            "sku": sku, "product_name": name, "description": "", "category_id": category_ids[cat],
            "supplier_id": supplier_ids[sup], "unit": unit, "purchase_price": float(cost),
            "selling_price": float(price), "current_stock": 0, "minimum_stock": minimum,
            "maximum_stock": maximum, "storage_location": location})
        services.apply_stock_in(conn, ids[sku], opening, float(cost), supplier_ids[sup], day(14),
                                f"PO-{1000 + ids[sku]}", "Initial purchase order")
    stock = {p[0]: p[10] for p in PRODUCTS}
    meta = {p[0]: p for p in PRODUCTS}

    for offset in range(13, 0, -1):
        for sku in meta:
            if stock[sku] > meta[sku][7] and rng.random() < 0.3:
                quantity = max(1, min(stock[sku] - meta[sku][7], rng.randint(1, max(1, meta[sku][10] // 8))))
                services.apply_stock_out(conn, ids[sku], quantity, rng.choice(["Sale", "Sale", "Internal Use"]),
                                         day(offset), f"INV-{rng.randint(2000, 2999)}")
                stock[sku] -= quantity
            elif stock[sku] <= meta[sku][7] + 2 and offset < 10 and rng.random() < 0.6:
                quantity = meta[sku][8] // 2
                services.apply_stock_in(conn, ids[sku], quantity, float(meta[sku][5]),
                                        supplier_ids[meta[sku][3]], day(offset), f"PO-{rng.randint(3000, 3999)}")
                stock[sku] += quantity

    services.apply_adjustment(conn, ids["CA-USB-004"], stock["CA-USB-004"] - 3, "Damaged or expired",
                              day(3), "", "Three cables damaged in transit")
    stock["CA-USB-004"] -= 3
    services.apply_adjustment(conn, ids["ST-NTB-003"], stock["ST-NTB-003"] + 6, "Found stock",
                              day(1), "", "Cartons found during shelf count")
    stock["ST-NTB-003"] += 6

    for sku in FORCE_LOW | FORCE_ZERO:
        target = 0 if sku in FORCE_ZERO else max(1, meta[sku][7] - 1)
        if stock[sku] > target:
            services.apply_stock_out(conn, ids[sku], stock[sku] - target, "Sale", day(rng.choice([0, 1, 2])),
                                     f"INV-{rng.randint(2000, 2999)}")
            stock[sku] = target

    for sku, quantity in (("EL-MON-002", 6), ("ST-A4P-001", 40)):
        services.apply_stock_in(conn, ids[sku], quantity, float(meta[sku][5]), supplier_ids[meta[sku][3]],
                                day(0), "PO-4001", "Delivery received today")
    for sku, quantity in (("EL-LAP-001", 2), ("CA-MOU-002", 12), ("PK-TAP-002", 20)):
        quantity = min(quantity, stock[sku])
        if quantity:
            services.apply_stock_out(conn, ids[sku], quantity, "Sale", day(0), "INV-2999")
    conn.close()
    print("Demo data loaded: %d categories, %d suppliers, %d products and their stock history."
          % (len(CATEGORIES), len(SUPPLIERS), len(PRODUCTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
