"""Automated tests. Run from the project root with:  python -m unittest discover -s tests -v"""
import html
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import database
import reports
import services
from app import create_app


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-key"})
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["csrf_token"] = "test-token"
        self.connections = []

    def tearDown(self):
        for connection in self.connections:
            connection.close()
        self.tmp.cleanup()

    # --- helpers ---
    def db(self):
        connection = database.connect(self.db_path)
        self.connections.append(connection)
        return connection

    def post(self, url, data=None, follow=False):
        payload = dict(data or {})
        payload["csrf_token"] = "test-token"
        return self.client.post(url, data=payload, follow_redirects=follow)

    def make_category(self, name="Electronics"):
        self.post("/categories/add", {"category_name": name, "description": "Test"})
        return self.db().execute("SELECT id FROM categories WHERE category_name = ?", (name,)).fetchone()["id"]

    def make_supplier(self, name="Acme Supplies", email="acme@example.com"):
        self.post("/suppliers/add", {"supplier_name": name, "email": email, "phone": "+91 20 1234 5678"})
        return self.db().execute("SELECT id FROM suppliers WHERE supplier_name = ?", (name,)).fetchone()["id"]

    def make_product(self, sku="SKU-1", name="Widget", stock=10, minimum=5, maximum="", cost="100",
                     price="150", category=None, supplier=None):
        category = category or self.make_category("Cat-" + sku)
        data = {"sku": sku, "product_name": name, "category_id": category, "unit": "Piece",
                "purchase_price": cost, "selling_price": price, "current_stock": str(stock),
                "minimum_stock": str(minimum), "maximum_stock": maximum, "storage_location": "A1"}
        if supplier:
            data["supplier_id"] = supplier
        self.post("/inventory/add", data)
        return self.db().execute("SELECT id FROM products WHERE sku = ?", (sku.upper(),)).fetchone()["id"]

    def product(self, product_id):
        return self.db().execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()

    def transactions(self, product_id):
        return self.db().execute("SELECT * FROM stock_transactions WHERE product_id = ? ORDER BY id",
                                 (product_id,)).fetchall()

    def stock_in(self, product_id, quantity, price="100", **extra):
        data = {"product_id": product_id, "quantity": quantity, "unit_price": price}
        data.update(extra)
        return self.post("/stock/in", data)

    def stock_out(self, product_id, quantity, reason="Sale", **extra):
        data = {"product_id": product_id, "quantity": quantity, "reason": reason}
        data.update(extra)
        return self.post("/stock/out", data)


class TestStartupAndDatabase(AppTestCase):
    def test_01_application_starts(self):
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_02_database_initialises_with_all_tables(self):
        tables = {r["name"] for r in self.db().execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"products", "categories", "suppliers", "stock_transactions"} <= tables)
        self.assertEqual(self.db().execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_03_database_blocks_negative_stock_directly(self):
        pid = self.make_product()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db().execute("UPDATE products SET current_stock = -1 WHERE id = ?", (pid,))

    def test_04_missing_csrf_token_is_rejected(self):
        response = self.client.post("/categories/add", data={"category_name": "X"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM categories").fetchone()[0], 0)

    def test_05_unknown_page_shows_error_page(self):
        response = self.client.get("/does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertIn(b"Back to dashboard", response.data)


class TestProducts(AppTestCase):
    def test_add_product_generates_id_and_opening_transaction(self):
        pid = self.make_product(sku="abc-1", stock=12)
        product = self.product(pid)
        self.assertEqual(product["product_id"], f"PRD-{pid:04d}")
        self.assertEqual(product["sku"], "ABC-1")
        self.assertEqual(product["current_stock"], 12)
        history = self.transactions(pid)
        self.assertEqual(len(history), 1)
        self.assertEqual((history[0]["previous_stock"], history[0]["new_stock"]), (0, 12))

    def test_duplicate_sku_rejected_case_insensitively(self):
        category = self.make_category()
        self.make_product(sku="DUP-1", category=category)
        self.make_product(sku="dup-1", name="Other", category=category)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM products").fetchone()[0], 1)

    def test_required_and_numeric_validation(self):
        category = self.make_category()
        base = {"sku": "V-1", "product_name": "Valid", "category_id": category, "unit": "Piece",
                "purchase_price": "10", "selling_price": "15", "current_stock": "1", "minimum_stock": "1"}
        bad_cases = [{"sku": ""}, {"product_name": ""}, {"purchase_price": "-5"}, {"purchase_price": "abc"},
                     {"selling_price": "1.234"}, {"current_stock": "-3"}, {"current_stock": "2.5"},
                     {"minimum_stock": "x"}, {"unit": "Bogus"}, {"category_id": "9999"},
                     {"maximum_stock": "0", "minimum_stock": "5"}, {"maximum_stock": "1", "current_stock": "5"}]
        for override in bad_cases:
            response = self.post("/inventory/add", {**base, **override})
            self.assertEqual(response.status_code, 200, override)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM products").fetchone()[0], 0)
        self.post("/inventory/add", base)
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM products").fetchone()[0], 1)

    def test_edit_product_changes_details_but_not_stock_or_history(self):
        pid = self.make_product(sku="E-1", stock=8)
        category = self.product(pid)["category_id"]
        self.post(f"/inventory/{pid}/edit", {
            "sku": "E-1", "product_name": "Renamed", "category_id": category, "unit": "Box",
            "purchase_price": "55", "selling_price": "99", "minimum_stock": "2", "current_stock": "999"})
        product = self.product(pid)
        self.assertEqual((product["product_name"], product["unit"], product["minimum_stock"]), ("Renamed", "Box", 2))
        self.assertEqual(product["current_stock"], 8)
        self.assertEqual(len(self.transactions(pid)), 1)

    def test_edit_form_is_prepopulated_and_rejects_duplicate_sku(self):
        a = self.make_product(sku="A-1", name="Alpha")
        b = self.make_product(sku="B-1", name="Beta")
        page = self.client.get(f"/inventory/{a}/edit").get_data(as_text=True)
        self.assertIn('value="Alpha"', page)
        self.post(f"/inventory/{b}/edit", {"sku": "A-1", "product_name": "Beta", "category_id": self.product(b)["category_id"],
                                           "unit": "Piece", "purchase_price": "1", "selling_price": "2", "minimum_stock": "0"})
        self.assertEqual(self.product(b)["sku"], "B-1")

    def test_delete_product_without_history_is_allowed(self):
        pid = self.make_product(sku="D-1", stock=0)
        self.assertEqual(self.transactions(pid), [])
        self.post(f"/inventory/{pid}/delete")
        self.assertIsNone(self.product(pid))

    def test_delete_product_with_history_is_blocked(self):
        pid = self.make_product(sku="D-2", stock=5)
        self.post(f"/inventory/{pid}/delete")
        self.assertIsNotNone(self.product(pid))
        self.assertEqual(len(self.transactions(pid)), 1)


class TestCategoriesAndSuppliers(AppTestCase):
    def test_category_lifecycle(self):
        cid = self.make_category("Tools")
        self.post("/categories/add", {"category_name": "tools"})
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM categories").fetchone()[0], 1)
        self.post(f"/categories/{cid}/edit", {"category_name": "Hand Tools", "description": "Updated"})
        self.assertEqual(self.db().execute("SELECT category_name FROM categories WHERE id=?", (cid,)).fetchone()[0], "Hand Tools")
        self.post(f"/categories/{cid}/delete")
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM categories").fetchone()[0], 0)

    def test_category_in_use_cannot_be_deleted(self):
        cid = self.make_category("Used")
        self.make_product(sku="C-1", category=cid)
        self.post(f"/categories/{cid}/delete")
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM categories").fetchone()[0], 1)

    def test_category_search(self):
        self.make_category("Packaging")
        self.make_category("Furniture")
        listed = re.findall(r'class="fw-medium">([^<]+)<', self.client.get("/categories?q=pack").get_data(as_text=True))
        self.assertEqual(listed, ["Packaging"])

    def test_supplier_lifecycle_and_duplicates(self):
        sid = self.make_supplier("Globex", "g@example.com")
        self.post("/suppliers/add", {"supplier_name": "globex"})
        self.post("/suppliers/add", {"supplier_name": "Other", "email": "G@example.com"})
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM suppliers").fetchone()[0], 1)
        self.post(f"/suppliers/{sid}/edit", {"supplier_name": "Globex Ltd", "contact_person": "Sam", "phone": "+91 98765 43210"})
        row = self.db().execute("SELECT * FROM suppliers WHERE id=?", (sid,)).fetchone()
        self.assertEqual((row["supplier_name"], row["contact_person"], row["supplier_id"]), ("Globex Ltd", "Sam", f"SUP-{sid:03d}"))
        self.post(f"/suppliers/{sid}/delete")
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM suppliers").fetchone()[0], 0)

    def test_supplier_validation_and_protection(self):
        self.post("/suppliers/add", {"supplier_name": "Bad", "email": "not-an-email"})
        self.post("/suppliers/add", {"supplier_name": "Bad2", "phone": "abc"})
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM suppliers").fetchone()[0], 0)
        sid = self.make_supplier("Linked", "l@example.com")
        self.make_product(sku="S-1", supplier=sid)
        self.post(f"/suppliers/{sid}/delete")
        self.assertEqual(self.db().execute("SELECT COUNT(*) FROM suppliers").fetchone()[0], 1)

    def test_supplier_search(self):
        self.make_supplier("Alpha Traders", "a@example.com")
        self.make_supplier("Beta Corp", "b@example.com")
        listed = re.findall(r'class="fw-medium">([^<]+)<', self.client.get("/suppliers?q=alpha").get_data(as_text=True))
        self.assertEqual(listed, ["Alpha Traders"])


class TestStockMovements(AppTestCase):
    def test_stock_in_increases_stock_and_records_values(self):
        pid = self.make_product(stock=10, cost="100")
        self.stock_in(pid, 5, price="130", reference_number="PO-1", notes="Delivery")
        product = self.product(pid)
        self.assertEqual(product["current_stock"], 15)
        self.assertAlmostEqual(product["purchase_price"], 110.0)  # weighted average cost
        txn = self.transactions(pid)[-1]
        self.assertEqual((txn["transaction_type"], txn["quantity"], txn["previous_stock"], txn["new_stock"]),
                         ("IN", 5, 10, 15))
        self.assertEqual((txn["transaction_id"], txn["reference_number"], txn["unit_price"]), ("STI-00002", "PO-1", 130.0))

    def test_stock_in_validation(self):
        pid = self.make_product(stock=3)
        for quantity in ("0", "-2", "abc", "1.5", ""):
            self.stock_in(pid, quantity)
        self.post("/stock/in", {"product_id": "", "quantity": "1", "unit_price": "1"})
        self.assertEqual(self.product(pid)["current_stock"], 3)
        self.assertEqual(len(self.transactions(pid)), 1)

    def test_stock_out_decreases_stock(self):
        pid = self.make_product(stock=10)
        self.stock_out(pid, 4, reference_number="INV-9")
        self.assertEqual(self.product(pid)["current_stock"], 6)
        txn = self.transactions(pid)[-1]
        self.assertEqual((txn["transaction_type"], txn["previous_stock"], txn["new_stock"], txn["reason"]), ("OUT", 10, 6, "Sale"))
        self.assertEqual(txn["transaction_id"], "STO-00001")

    def test_stock_out_cannot_exceed_available_stock(self):
        pid = self.make_product(stock=3)
        response = self.stock_out(pid, 4)
        self.assertIn("cannot exceed", response.get_data(as_text=True))
        self.assertEqual(self.product(pid)["current_stock"], 3)
        self.assertEqual(len(self.transactions(pid)), 1)

    def test_stock_never_negative_across_sequences(self):
        pid = self.make_product(stock=5)
        for quantity in (2, 2, 2, 1, 1):
            self.stock_out(pid, quantity)
        self.assertEqual(self.product(pid)["current_stock"], 0)
        self.assertTrue(all(t["new_stock"] >= 0 for t in self.transactions(pid)))
        with self.assertRaises(services.ValidationError):
            services.apply_stock_out(self.db(), pid, 1, "Sale", date.today().isoformat())

    def test_stock_out_requires_valid_reason_and_note_for_other(self):
        pid = self.make_product(stock=5)
        self.stock_out(pid, 1, reason="")
        self.stock_out(pid, 1, reason="Bogus")
        self.stock_out(pid, 1, reason="Other")
        self.assertEqual(self.product(pid)["current_stock"], 5)
        self.stock_out(pid, 1, reason="Other", notes="Sample for client")
        self.assertEqual(self.product(pid)["current_stock"], 4)

    def test_future_date_rejected(self):
        pid = self.make_product(stock=5)
        self.stock_out(pid, 1, transaction_date=(date.today() + timedelta(days=2)).isoformat())
        self.assertEqual(self.product(pid)["current_stock"], 5)

    def test_adjustment_records_previous_new_and_difference(self):
        pid = self.make_product(stock=10)
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "7", "reason": "Damaged or expired", "notes": "Water damage"})
        self.assertEqual(self.product(pid)["current_stock"], 7)
        txn = self.transactions(pid)[-1]
        self.assertEqual((txn["transaction_type"], txn["previous_stock"], txn["new_stock"], txn["quantity"]), ("ADJUSTMENT", 10, 7, 3))
        self.assertEqual(txn["reason"], "Damaged or expired")
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "12", "reason": "Found stock"})
        self.assertEqual(self.product(pid)["current_stock"], 12)
        self.assertEqual(self.transactions(pid)[-1]["new_stock"] - self.transactions(pid)[-1]["previous_stock"], 5)

    def test_adjustment_requires_reason_and_a_change_and_nonnegative(self):
        pid = self.make_product(stock=10)
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "5", "reason": ""})
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "10", "reason": "Found stock"})
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "-1", "reason": "Found stock"})
        self.assertEqual(self.product(pid)["current_stock"], 10)
        self.assertEqual(len(self.transactions(pid)), 1)

    def test_previous_and_new_stock_form_unbroken_chain(self):
        pid = self.make_product(stock=10)
        self.stock_in(pid, 5)
        self.stock_out(pid, 8)
        self.post("/stock/adjust", {"product_id": pid, "new_quantity": "20", "reason": "Found stock"})
        history = self.transactions(pid)
        for earlier, later in zip(history, history[1:]):
            self.assertEqual(earlier["new_stock"], later["previous_stock"])
        self.assertEqual(history[-1]["new_stock"], self.product(pid)["current_stock"])

    def test_failed_operation_rolls_back_completely(self):
        pid = self.make_product(stock=10)
        with mock.patch.object(services, "_insert_transaction", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                services.apply_stock_in(self.db(), pid, 5, 100.0, None, date.today().isoformat())
            with self.assertRaises(RuntimeError):
                services.apply_stock_out(self.db(), pid, 5, "Sale", date.today().isoformat())
        self.assertEqual(self.product(pid)["current_stock"], 10)
        self.assertEqual(len(self.transactions(pid)), 1)

    def test_stock_in_above_maximum_warns_but_records(self):
        pid = self.make_product(stock=5, maximum="10")
        response = self.client.post(
            "/stock/in", data={"csrf_token": "test-token", "product_id": pid, "quantity": "20", "unit_price": "100"},
            follow_redirects=True)
        self.assertIn("above the maximum", response.get_data(as_text=True))
        self.assertEqual(self.product(pid)["current_stock"], 25)


class TestStatusAndSearch(AppTestCase):
    def test_status_detection_and_boundaries(self):
        self.assertEqual(services.stock_status(11, 10), "In Stock")
        self.assertEqual(services.stock_status(10, 10), "Low Stock")
        self.assertEqual(services.stock_status(1, 10), "Low Stock")
        self.assertEqual(services.stock_status(0, 10), "Out of Stock")
        self.assertEqual(services.stock_status(1, 0), "In Stock")
        self.assertEqual(services.stock_status(0, 0), "Out of Stock")

    def test_status_updates_automatically_with_stock_changes(self):
        pid = self.make_product(stock=10, minimum=5)
        status = lambda: services.get_product(self.db(), pid)["status"]
        self.assertEqual(status(), "In Stock")
        self.stock_out(pid, 5)
        self.assertEqual(status(), "Low Stock")
        self.stock_out(pid, 5)
        self.assertEqual(status(), "Out of Stock")
        self.stock_in(pid, 6)
        self.assertEqual(status(), "In Stock")

    def seed_three(self):
        cat_a, cat_b = self.make_category("Alpha Cat"), self.make_category("Beta Cat")
        sup_a, sup_b = self.make_supplier("Sup A", "a@x.com"), self.make_supplier("Sup B", "b@x.com")
        ok = self.make_product(sku="OK-1", name="Healthy Item", stock=50, minimum=5, category=cat_a, supplier=sup_a)
        low = self.make_product(sku="LOW-1", name="Scarce Item", stock=3, minimum=5, category=cat_b, supplier=sup_b)
        out = self.make_product(sku="OUT-1", name="Empty Item", stock=0, minimum=5, category=cat_a, supplier=sup_b)
        return ok, low, out, cat_a, cat_b, sup_a, sup_b

    def names(self, url):
        return re.findall(r'class="row-link" href="/inventory/\d+">([^<]+)<', self.client.get(url).get_data(as_text=True))

    def test_inventory_search_fields(self):
        ok, low, out, cat_a, cat_b, sup_a, sup_b = self.seed_three()
        self.assertEqual(self.names("/inventory?q=healthy"), ["Healthy Item"])
        self.assertEqual(self.names("/inventory?q=low-1"), ["Scarce Item"])
        self.assertEqual(self.names(f"/inventory?q=PRD-{out:04d}"), ["Empty Item"])
        self.assertEqual(sorted(self.names("/inventory?q=alpha cat")), ["Empty Item", "Healthy Item"])
        self.assertEqual(self.names("/inventory?q=sup a"), ["Healthy Item"])
        self.assertEqual(self.names("/inventory?q=%25"), [])

    def test_inventory_filters(self):
        ok, low, out, cat_a, cat_b, sup_a, sup_b = self.seed_three()
        self.assertEqual(sorted(self.names(f"/inventory?category={cat_a}")), ["Empty Item", "Healthy Item"])
        self.assertEqual(sorted(self.names(f"/inventory?supplier={sup_b}")), ["Empty Item", "Scarce Item"])
        self.assertEqual(self.names("/inventory?status=in"), ["Healthy Item"])
        self.assertEqual(self.names("/inventory?status=low"), ["Scarce Item"])
        self.assertEqual(self.names("/inventory?status=out"), ["Empty Item"])
        self.assertEqual(self.names(f"/inventory?category={cat_a}&status=out"), ["Empty Item"])

    def test_stock_history_filters(self):
        pid = self.make_product(sku="H-1", name="Hist Item", stock=10)
        other = self.make_product(sku="H-2", name="Other Item", stock=10)
        self.stock_out(pid, 2, reference_number="INV-77", transaction_date="2025-01-10")
        self.stock_in(other, 4, transaction_date="2025-02-10")
        get = lambda q: self.client.get("/stock/history?" + q).get_data(as_text=True)
        self.assertIn("STO-00001", get("q=STO-00001"))
        self.assertNotIn("Other Item", get("q=Hist"))
        self.assertIn("INV-77", get("q=INV-77"))
        only_out = get("type=OUT")
        self.assertIn("Hist Item", only_out)
        self.assertNotIn("STI-00003", only_out)
        january = get("date_from=2025-01-01&date_to=2025-01-31")
        self.assertIn("STO-00001", january)
        self.assertNotIn("STI-00003", january)
        self.assertIn("swapped", get("date_from=2025-02-28&date_to=2025-02-01"))

    def test_pagination(self):
        category = self.make_category("Bulk")
        for n in range(18):
            self.make_product(sku=f"P-{n:02d}", name=f"Item {n:02d}", stock=1, category=category)
        self.assertEqual(len(self.names("/inventory")), 15)
        self.assertEqual(len(self.names("/inventory?page=2")), 3)
        self.assertEqual(len(self.names("/inventory?page=99")), 3)


class TestReportsAndDashboard(AppTestCase):
    def setUp(self):
        super().setUp()
        self.cat = self.make_category("Hardware")
        self.cat2 = self.make_category("Office")
        self.sup = self.make_supplier("Valuer Ltd", "v@x.com")
        self.a = self.make_product(sku="R-1", name="Alpha", stock=10, minimum=3, cost="100", price="150", category=self.cat, supplier=self.sup)
        self.b = self.make_product(sku="R-2", name="Bravo", stock=2, minimum=5, cost="50", price="80", category=self.cat2)
        self.c = self.make_product(sku="R-3", name="Charlie", stock=0, minimum=2, cost="30", price="60", category=self.cat)
        self.stock_in(self.a, 5, price="100", transaction_date="2025-03-01")
        self.stock_out(self.a, 4, transaction_date="2025-03-05")

    def report(self, key, **filters):
        return reports.build_report(self.db(), key, **filters)

    def test_valuation_uses_actual_stock_and_purchase_price(self):
        report = self.report("valuation")
        self.assertEqual(dict((l, v) for l, v, _ in report["summary"])["Inventory value (cost)"], 11 * 100 + 2 * 50)
        self.assertEqual(dict((l, v) for l, v, _ in report["summary"])["Retail value"], 11 * 150 + 2 * 80)

    def test_complete_current_low_and_out_reports(self):
        self.assertEqual(len(self.report("complete")["rows"]), 3)
        self.assertEqual(len(self.report("current_stock")["rows"]), 3)
        low = self.report("low_stock")["rows"]
        self.assertEqual([r[1] for r in low], ["Bravo"])
        self.assertEqual(low[0][7], 3)  # units to minimum
        self.assertEqual([r[1] for r in self.report("out_of_stock")["rows"]], ["Charlie"])

    def test_stock_in_out_reports_and_date_filtering(self):
        stock_in = self.report("stock_in", date_from="2025-03-01", date_to="2025-03-01")
        self.assertEqual(len(stock_in["rows"]), 1)
        self.assertEqual(dict((l, v) for l, v, _ in stock_in["summary"])["Units received"], 5)
        self.assertEqual(len(self.report("stock_in", date_from="2025-03-02", date_to="2026-01-01")["rows"]), 0)
        self.assertEqual(len(self.report("stock_out", date_from="2025-03-01", date_to="2025-03-31")["rows"]), 1)
        self.assertEqual(len(self.report("stock_in")["rows"]), 3)  # opening stock of A and B + 1 receipt

    def test_movement_report_totals(self):
        summary = dict((l, v) for l, v, _ in self.report("movement")["summary"])
        self.assertEqual((summary["Units in"], summary["Units out"]), (10 + 2 + 5, 4))

    def test_category_and_supplier_reports(self):
        by_cat = {r[0]: r for r in self.report("by_category")["rows"]}
        self.assertEqual((by_cat["Hardware"][1], by_cat["Hardware"][2], by_cat["Hardware"][3]), (2, 11, 1100.0))
        self.assertEqual(by_cat["Hardware"][6], 1)  # out of stock count
        by_sup = {r[0]: r for r in self.report("by_supplier")["rows"]}
        self.assertEqual(by_sup["Valuer Ltd"][3], 1100.0)
        self.assertEqual(by_sup["Unassigned"][2], 2)
        filtered = self.report("by_category", category_id=self.cat2)["rows"]
        self.assertEqual([r[0] for r in filtered], ["Office"])

    def test_category_filter_applies_to_product_and_transaction_reports(self):
        self.assertEqual([r[1] for r in self.report("complete", category_id=self.cat2)["rows"]], ["Bravo"])
        self.assertEqual({r[2] for r in self.report("movement", category_id=self.cat2)["rows"]}, {"IN"})

    def test_csv_export_matches_selected_report_and_filters(self):
        response = self.client.get(f"/reports/export?report=stock_in&date_from=2025-03-01&date_to=2025-03-31&category={self.cat}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.content_type)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        lines = response.get_data(as_text=True).lstrip("\ufeff").strip().split("\r\n")
        self.assertEqual(lines[0].split(",")[:3], ["Date", "Transaction", "Product"])
        self.assertEqual(len(lines), 2)
        self.assertIn("Alpha", lines[1])
        expected = reports.to_csv(self.report("stock_in", date_from="2025-03-01", date_to="2025-03-31", category_id=self.cat))
        self.assertEqual(response.get_data(as_text=True).lstrip("\ufeff"), expected)

    def test_all_reports_render_and_export(self):
        for key in reports.REPORTS:
            self.assertEqual(self.client.get(f"/reports?report={key}").status_code, 200, key)
            self.assertEqual(self.client.get(f"/reports/export?report={key}").status_code, 200, key)
        self.assertEqual(self.client.get("/reports?report=nonsense").status_code, 404)

    def test_csv_neutralises_formula_injection(self):
        self.post(f"/inventory/{self.a}/edit", {"sku": "R-1", "product_name": "=HYPERLINK(1)", "category_id": self.cat,
                                                "unit": "Piece", "purchase_price": "100", "selling_price": "150", "minimum_stock": "3"})
        text = self.client.get("/reports/export?report=complete").get_data(as_text=True)
        self.assertIn("'=HYPERLINK(1)", text)

    def test_dashboard_statistics_are_accurate(self):
        stats = services.dashboard_data(self.db())["stats"]
        self.assertEqual(stats["total_products"], 3)
        self.assertEqual(stats["total_units"], 11 + 2)
        self.assertEqual(stats["low_stock"], 1)
        self.assertEqual(stats["out_of_stock"], 1)
        self.assertEqual(stats["inventory_value"], 1200.0)
        # Today's activity: opening stock of A and B (10 + 2) on creation. Dated receipts above are in 2025.
        self.assertEqual(stats["in_units"], 12)
        self.stock_out(self.a, 3)
        self.stock_in(self.b, 4)
        stats = services.dashboard_data(self.db())["stats"]
        self.assertEqual((stats["out_units"], stats["out_count"]), (3, 1))
        self.assertEqual(stats["in_units"], 16)
        self.assertEqual(stats["total_units"], 13 - 3 + 4)
        page = self.client.get("/").get_data(as_text=True)
        self.assertIn("Low stock alerts", page)
        self.assertIn("Bravo", page)

    def test_dashboard_chart_data_comes_from_database(self):
        data = services.dashboard_data(self.db())
        self.assertEqual(sorted(data["category_chart"]["labels"]), ["Hardware", "Office"])
        self.assertEqual(sum(data["flow_chart"]["stock_in"]), 12)
        self.assertEqual(len(data["flow_chart"]["labels"]), 7)


class TestPersistenceAndNavigation(AppTestCase):
    def test_data_persists_after_restarting_the_application(self):
        pid = self.make_product(sku="PERSIST-1", name="Durable", stock=9)
        self.stock_out(pid, 2)
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-key"})
        connection = database.connect(self.db_path)
        self.connections.append(connection)
        product = services.get_product(connection, pid)
        self.assertEqual((product["product_name"], product["current_stock"]), ("Durable", 7))
        with restarted.test_client() as client:
            self.assertIn("Durable", client.get("/inventory").get_data(as_text=True))

    def test_every_navigation_link_and_page_action_works(self):
        sup = self.make_supplier()
        pid = self.make_product(sku="NAV-1", supplier=sup)
        self.stock_out(pid, 1)
        pages = ["/", "/inventory", "/inventory/add", f"/inventory/{pid}", f"/inventory/{pid}/edit",
                 "/categories", "/suppliers", "/suppliers/add", f"/suppliers/{sup}/edit", "/stock/in",
                 "/stock/out", "/stock/adjust", "/stock/history", "/reports", "/reports?report=valuation"]
        checked = set()
        for page in pages:
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200, page)
            body = response.get_data(as_text=True)
            for href in re.findall(r'href="(/[^"#]*)"', body):
                href = html.unescape(href)
                if href.startswith("/static/") or href in checked:
                    continue
                checked.add(href)
                self.assertEqual(self.client.get(href).status_code, 200, f"{href} (linked from {page})")
            adapter = self.app.url_map.bind("localhost")
            for action in re.findall(r'data-(?:action|edit-url|add-url)="([^"]+)"', body):
                adapter.match(html.unescape(action), method="POST")  # raises if not routable
        for sidebar in ("/", "/inventory", "/categories", "/suppliers", "/stock/in", "/stock/out", "/stock/history", "/reports"):
            self.assertIn(sidebar, checked | {"/"})

    def test_sidebar_contains_all_eight_modules(self):
        body = self.client.get("/").get_data(as_text=True)
        for label in ("Dashboard", "Inventory", "Categories", "Suppliers", "Stock In", "Stock Out", "Stock History", "Reports"):
            self.assertIn(f"</i>{label}</a>", body)

    def test_empty_states_render(self):
        for page in ("/inventory", "/categories", "/suppliers", "/stock/history"):
            self.assertIn("empty-state", self.client.get(page).get_data(as_text=True), page)


if __name__ == "__main__":
    unittest.main()
