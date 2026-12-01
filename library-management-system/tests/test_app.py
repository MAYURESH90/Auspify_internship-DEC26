"""Automated tests for Shelfmark.

Run from the project folder:   python -m unittest discover -s tests -t . -v
Each test uses its own temporary SQLite file, so the real database is never touched.
"""
import csv
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta

import database as db
import reports
import validators
from app import create_app


def iso(days_from_today=0):
    return (date.today() + timedelta(days=days_from_today)).isoformat()


def book_data(**overrides):
    data = {"isbn": "9780132350884", "title": "Clean Code", "author": "Robert C. Martin",
            "publisher": "Prentice Hall", "category": "Technology", "publication_year": 2008,
            "total_quantity": 2, "shelf_location": "T-01"}
    data.update(overrides)
    return data


def member_data(**overrides):
    data = {"full_name": "Aarav Sharma", "email": "aarav@example.com",
            "phone": "+91 98200 11111", "address": "Kalyan"}
    data.update(overrides)
    return data


class DatabaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "test.db")
        db.init_db(self.path)
        self.conn = db.get_connection(self.path)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def stock(self, code):
        row = db.get_book(self.conn, code)
        return row["available_quantity"], row["total_quantity"]

    def issue(self, book, member, issued=None, due=None):
        return db.issue_book(self.conn, book, member, issued or iso(0), due or iso(14))


class SchemaTests(DatabaseTestCase):
    def test_tables_and_view_exist(self):
        names = {r["name"] for r in self.conn.execute("SELECT name FROM sqlite_master")}
        for expected in ("books", "members", "transactions", "transaction_details"):
            self.assertIn(expected, names)

    def test_foreign_keys_are_enforced(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO transactions (transaction_id, book_id, member_id, book_code, "
                "book_title_snapshot, member_code, member_name_snapshot, issue_date, due_date) "
                "VALUES ('X', 999, 999, 'b', 't', 'm', 'n', '2024-01-01', '2024-01-02')")

    def test_available_quantity_cannot_go_negative_or_exceed_total(self):
        code = db.create_book(self.conn, book_data())
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE books SET available_quantity = -1 WHERE book_id = ?", (code,))
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE books SET available_quantity = 99 WHERE book_id = ?", (code,))

    def test_init_is_idempotent_and_data_persists(self):
        code = db.create_book(self.conn, book_data())
        self.conn.close()
        db.init_db(self.path)            # simulates restarting the application
        self.conn = db.get_connection(self.path)
        self.assertEqual(db.get_book(self.conn, code)["title"], "Clean Code")


class BookTests(DatabaseTestCase):
    def test_ids_are_generated_and_unique(self):
        first = db.create_book(self.conn, book_data())
        second = db.create_book(self.conn, book_data(isbn="9780201633610", title="Design Patterns"))
        self.assertEqual((first, second), ("BK-0001", "BK-0002"))
        book = db.get_book(self.conn, first)
        self.assertEqual(book["available_quantity"], book["total_quantity"])
        self.assertEqual(book["date_added"], iso(0))

    def test_duplicate_isbn_rejected(self):
        db.create_book(self.conn, book_data())
        with self.assertRaises(db.LibraryError) as ctx:
            db.create_book(self.conn, book_data(title="Another"))
        self.assertEqual(ctx.exception.field, "isbn")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM books").fetchone()[0], 1)

    def test_update_recalculates_available_from_active_loans(self):
        book = db.create_book(self.conn, book_data(total_quantity=3))
        member = db.create_member(self.conn, member_data())
        self.issue(book, member)
        db.update_book(self.conn, book, {**book_data(total_quantity=5), "title": "Clean Code 2e"})
        self.assertEqual(self.stock(book), (4, 5))
        self.assertEqual(db.get_book(self.conn, book)["title"], "Clean Code 2e")

    def test_update_cannot_drop_total_below_issued(self):
        book = db.create_book(self.conn, book_data(total_quantity=2))
        m1 = db.create_member(self.conn, member_data())
        m2 = db.create_member(self.conn, member_data(email="b@example.com"))
        self.issue(book, m1)
        self.issue(book, m2)
        with self.assertRaises(db.LibraryError):
            db.update_book(self.conn, book, book_data(total_quantity=1))
        self.assertEqual(self.stock(book), (0, 2))

    def test_update_to_duplicate_isbn_rejected(self):
        db.create_book(self.conn, book_data())
        other = db.create_book(self.conn, book_data(isbn="9780201633610", title="DP"))
        with self.assertRaises(db.LibraryError):
            db.update_book(self.conn, other, book_data(isbn="9780132350884"))

    def test_delete_blocked_while_issued_and_allowed_after_return(self):
        book = db.create_book(self.conn, book_data())
        member = db.create_member(self.conn, member_data())
        txn = self.issue(book, member)
        with self.assertRaises(db.LibraryError):
            db.delete_book(self.conn, book)
        self.assertIsNotNone(db.get_book(self.conn, book))
        db.return_book(self.conn, txn)
        db.delete_book(self.conn, book)
        self.assertIsNone(db.get_book(self.conn, book))
        history = db.get_transaction(self.conn, txn)       # history survives with a snapshot
        self.assertEqual(history["book_title"], "Clean Code")
        self.assertEqual(history["status"], "Returned")

    def test_search_and_filters(self):
        db.create_book(self.conn, book_data())
        b2 = db.create_book(self.conn, book_data(isbn="9780451524935", title="1984",
                                                 author="George Orwell", category="Fiction",
                                                 total_quantity=1))
        m = db.create_member(self.conn, member_data())
        self.issue(b2, m)                                   # 1984 now out of stock
        search = lambda **kw: [r["title"] for r in db.list_books(self.conn, **kw)["items"]]
        self.assertEqual(search(query="clean"), ["Clean Code"])
        self.assertEqual(search(query="orwell"), ["1984"])
        self.assertEqual(search(query="978-0-13-235088-4"), ["Clean Code"])
        self.assertEqual(search(query="9780451524935"), ["1984"])
        self.assertEqual(search(query="BK-0002"), ["1984"])
        self.assertEqual(search(category="Fiction"), ["1984"])
        self.assertEqual(search(availability="available"), ["Clean Code"])
        self.assertEqual(search(availability="unavailable"), ["1984"])
        self.assertEqual(search(query="%"), [])             # wildcard characters are literal

    def test_pagination(self):
        for i in range(25):
            db.create_book(self.conn, book_data(isbn=f"97800000000{i:02d}"[:13].ljust(13, "0"),
                                                title=f"Book {i}"))
        page3 = db.list_books(self.conn, page=3)
        self.assertEqual((page3["total"], page3["pages"], len(page3["items"])), (25, 3, 5))
        self.assertEqual(db.list_books(self.conn, page=99)["page"], 3)


class MemberTests(DatabaseTestCase):
    def test_create_update_search(self):
        code = db.create_member(self.conn, member_data())
        self.assertEqual(code, "MEM-0001")
        db.update_member(self.conn, code, member_data(full_name="Aarav S.", phone="022 1234 567"))
        self.assertEqual(db.get_member(self.conn, code)["full_name"], "Aarav S.")
        find = lambda q: len(db.list_members(self.conn, q)["items"])
        self.assertEqual((find("aarav"), find("MEM-0001"), find("example.com"), find("zzz")), (1, 1, 1, 0))

    def test_duplicate_email_rejected_case_insensitively(self):
        db.create_member(self.conn, member_data())
        with self.assertRaises(db.LibraryError) as ctx:
            db.create_member(self.conn, member_data(full_name="Other", email="AARAV@example.com"))
        self.assertEqual(ctx.exception.field, "email")

    def test_delete_blocked_with_active_loan_then_allowed(self):
        book = db.create_book(self.conn, book_data())
        member = db.create_member(self.conn, member_data())
        txn = self.issue(book, member)
        with self.assertRaises(db.LibraryError):
            db.delete_member(self.conn, member)
        db.return_book(self.conn, txn)
        db.delete_member(self.conn, member)
        self.assertIsNone(db.get_member(self.conn, member))
        self.assertEqual(db.get_transaction(self.conn, txn)["member_name"], "Aarav Sharma")


class IssueReturnTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.book = db.create_book(self.conn, book_data(total_quantity=2))
        self.m1 = db.create_member(self.conn, member_data())
        self.m2 = db.create_member(self.conn, member_data(full_name="Priya", email="p@example.com"))
        self.m3 = db.create_member(self.conn, member_data(full_name="Rohan", email="r@example.com"))

    def test_issue_decrements_and_records_transaction(self):
        txn = self.issue(self.book, self.m1)
        self.assertEqual(txn, "TXN-00001")
        self.assertEqual(self.stock(self.book), (1, 2))
        row = db.get_transaction(self.conn, txn)
        self.assertEqual((row["status"], row["return_date"], row["member_code"]), ("Issued", None, self.m1))

    def test_cannot_issue_when_no_copies_left(self):
        self.issue(self.book, self.m1)
        self.issue(self.book, self.m2)
        with self.assertRaises(db.LibraryError):
            self.issue(self.book, self.m3)
        self.assertEqual(self.stock(self.book), (0, 2))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 2)

    def test_same_member_cannot_hold_two_copies(self):
        self.issue(self.book, self.m1)
        with self.assertRaises(db.LibraryError):
            self.issue(self.book, self.m1)
        self.assertEqual(self.stock(self.book), (1, 2))

    def test_unknown_member_or_book_rejected(self):
        with self.assertRaises(db.LibraryError):
            self.issue(self.book, "MEM-9999")
        with self.assertRaises(db.LibraryError):
            self.issue("BK-9999", self.m1)
        self.assertEqual(self.stock(self.book), (2, 2))

    def test_issue_is_atomic_when_the_insert_fails(self):
        # due date before issue date violates a CHECK *after* the stock decrement ran;
        # the whole operation must roll back, leaving stock untouched.
        with self.assertRaises(db.LibraryError):
            db.issue_book(self.conn, self.book, self.m1, iso(0), iso(-5))
        self.assertEqual(self.stock(self.book), (2, 2))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0], 0)
        self.assertFalse(self.conn.in_transaction)

    def test_return_restores_stock_and_marks_returned(self):
        txn = self.issue(self.book, self.m1)
        db.return_book(self.conn, txn, iso(0))
        self.assertEqual(self.stock(self.book), (2, 2))
        row = db.get_transaction(self.conn, txn)
        self.assertEqual((row["status"], row["return_date"]), ("Returned", iso(0)))

    def test_duplicate_return_prevented_and_stock_not_inflated(self):
        txn = self.issue(self.book, self.m1)
        db.return_book(self.conn, txn)
        with self.assertRaises(db.LibraryError):
            db.return_book(self.conn, txn)
        self.assertEqual(self.stock(self.book), (2, 2))

    def test_return_unknown_transaction_and_bad_date(self):
        with self.assertRaises(db.LibraryError):
            db.return_book(self.conn, "TXN-99999")
        txn = self.issue(self.book, self.m1)
        with self.assertRaises(db.LibraryError):
            db.return_book(self.conn, txn, iso(-3))
        self.assertEqual(self.stock(self.book), (1, 2))

    def test_book_can_be_reissued_to_same_member_after_return(self):
        txn = self.issue(self.book, self.m1)
        db.return_book(self.conn, txn)
        self.assertEqual(self.issue(self.book, self.m1), "TXN-00002")

    def test_overdue_detection_and_transaction_filters(self):
        db.update_book(self.conn, self.book, book_data(total_quantity=3))
        overdue = self.issue(self.book, self.m1, iso(-20), iso(-6))
        current = self.issue(self.book, self.m2, iso(-1), iso(13))
        returned = db.issue_book(self.conn, self.book, self.m3, iso(-10), iso(4))
        db.return_book(self.conn, returned, iso(-2))
        ids = lambda **kw: sorted(r["transaction_id"] for r in db.list_transactions(self.conn, **kw)["items"])
        self.assertEqual(ids(status="Overdue"), [overdue])
        self.assertEqual(ids(status="Issued"), [current])
        self.assertEqual(ids(status="Returned"), [returned])
        self.assertEqual(ids(query="Aarav"), [overdue])            # member name
        self.assertEqual(ids(query="Clean"), sorted([overdue, current, returned]))   # book title
        self.assertEqual(ids(query=current), [current])            # transaction id
        self.assertEqual(ids(query=self.m2), [current])            # member id
        self.assertEqual(db.get_transaction(self.conn, overdue)["days_overdue"], 6)
        active = [r["transaction_id"] for r in db.list_active_issues(self.conn)["items"]]
        self.assertEqual(active, [overdue, current])                # earliest due first
        self.assertEqual([r["transaction_id"] for r in db.list_active_issues(self.conn, self.m2)["items"]], [current])

    def test_dashboard_stats(self):
        self.issue(self.book, self.m1, iso(-20), iso(-6))
        stats = db.dashboard_stats(self.conn)
        self.assertEqual(stats, {"titles": 1, "total_copies": 2, "available_copies": 1,
                                 "issued": 1, "members": 3, "overdue": 1})


class ReportTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.b1 = db.create_book(self.conn, book_data(total_quantity=2))
        self.b2 = db.create_book(self.conn, book_data(isbn="9780451524935", title="1984", total_quantity=1))
        self.m1 = db.create_member(self.conn, member_data())
        self.m2 = db.create_member(self.conn, member_data(full_name="=HYPERLINK(\"x\")", email="p@example.com"))
        self.overdue = self.issue(self.b2, self.m1, iso(-20), iso(-6))
        self.returned = db.issue_book(self.conn, self.b1, self.m2, iso(-9), iso(-2))
        db.return_book(self.conn, self.returned, iso(-1))      # returned late
        self.current = self.issue(self.b1, self.m1, iso(0), iso(14))

    def report(self, key, start="", end=""):
        return reports.build_report(self.conn, key, start, end)

    def test_every_report_builds_with_matching_column_counts(self):
        for key in reports.REPORTS:
            rpt = self.report(key)
            self.assertTrue(all(len(row) == len(rpt["headers"]) for row in rpt["rows"]), key)

    def test_inventory_and_available(self):
        inv = dict(self.report("inventory")["summary"])
        self.assertEqual((inv["Titles"], inv["Total copies"], inv["Available copies"], inv["Issued copies"]), (2, 3, 1, 2))
        avail = self.report("available")
        self.assertEqual([r[0] for r in avail["rows"]], [self.b1])    # 1984 is out of stock

    def test_issued_returned_overdue(self):
        issued = self.report("issued")
        self.assertEqual({r[0] for r in issued["rows"]}, {self.overdue, self.current})
        self.assertEqual(dict(issued["summary"])["Overdue"], 1)
        ret = self.report("returned")
        self.assertEqual([r[0] for r in ret["rows"]], [self.returned])
        self.assertEqual(dict(ret["summary"])["Late"], 1)
        od = self.report("overdue")
        self.assertEqual([r[0] for r in od["rows"]], [self.overdue])
        self.assertEqual(dict(od["summary"])["Longest overdue (days)"], 6)

    def test_members_and_transactions(self):
        mem = self.report("members")
        self.assertEqual(len(mem["rows"]), 2)
        self.assertEqual(dict(self.report("transactions")["summary"])["Transactions"], 3)

    def test_date_filters(self):
        self.assertEqual(len(self.report("transactions", iso(-30), iso(-15))["rows"]), 1)   # only the -20 issue
        self.assertEqual(len(self.report("transactions", iso(-5), iso(0))["rows"]), 1)      # only today's issue
        self.assertEqual(len(self.report("returned", iso(-1), iso(-1))["rows"]), 1)
        self.assertEqual(len(self.report("returned", iso(0), iso(0))["rows"]), 0)
        self.assertEqual(len(self.report("inventory", iso(1), "")["rows"]), 0)              # nothing added in future

    def test_csv_matches_report_and_neutralises_formulas(self):
        rpt = self.report("members")
        text = reports.report_to_csv(rpt)
        self.assertTrue(text.startswith("\ufeff"))
        rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
        self.assertEqual(rows[0], rpt["headers"])
        self.assertEqual(len(rows) - 1, len(rpt["rows"]))
        names = [r[1] for r in rows[1:]]
        self.assertIn("'=HYPERLINK(\"x\")", names)         # formula prefixed, not executed
        self.assertIn("+91 98200 11111", [r[3] for r in rows[1:]])   # phone numbers unchanged


class ValidatorTests(unittest.TestCase):
    def test_book_validation(self):
        clean, errors = validators.validate_book({"isbn": "978-0-13-235088-4", "title": " Clean Code ",
            "author": "RCM", "category": "Tech", "total_quantity": "3", "publication_year": "2008"})
        self.assertEqual(errors, {})
        self.assertEqual((clean["isbn"], clean["title"], clean["total_quantity"]), ("9780132350884", "Clean Code", 3))
        _, errors = validators.validate_book({})
        self.assertEqual(set(errors), {"isbn", "title", "author", "category", "total_quantity"})
        for bad in ("0", "-2", "abc", "1.5", "10001"):
            _, errors = validators.validate_book({"isbn": "9780132350884", "title": "t", "author": "a",
                                                  "category": "c", "total_quantity": bad})
            self.assertIn("total_quantity", errors, bad)
        _, errors = validators.validate_book({"isbn": "12345", "title": "t", "author": "a", "category": "c",
                                              "total_quantity": "1", "publication_year": "3000"})
        self.assertEqual(set(errors), {"isbn", "publication_year"})

    def test_member_validation(self):
        clean, errors = validators.validate_member({"full_name": "A B", "email": "A@Example.COM", "phone": "+91 98200 11111"})
        self.assertEqual((errors, clean["email"]), ({}, "a@example.com"))
        _, errors = validators.validate_member({"full_name": "A", "email": "nope", "phone": "abc"})
        self.assertEqual(set(errors), {"full_name", "email", "phone"})

    def test_issue_validation(self):
        base = {"member_id": "MEM-0001", "book_id": "BK-0001", "issue_date": iso(0), "due_date": iso(14)}
        self.assertEqual(validators.validate_issue(base)[1], {})
        self.assertIn("due_date", validators.validate_issue({**base, "due_date": iso(-1)})[1])
        self.assertIn("issue_date", validators.validate_issue({**base, "issue_date": iso(2)})[1])
        self.assertIn("due_date", validators.validate_issue({**base, "due_date": iso(400)})[1])
        self.assertEqual(set(validators.validate_issue({})[1]), {"member_id", "book_id", "issue_date", "due_date"})

    def test_report_dates(self):
        self.assertEqual(validators.validate_report_dates("2024-01-01", "2024-02-01")[:2], ("2024-01-01", "2024-02-01"))
        self.assertTrue(validators.validate_report_dates("2024-03-01", "2024-02-01")[2])
        self.assertTrue(validators.validate_report_dates("garbage", "")[2])


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app({"DATABASE": os.path.join(self.tmp, "web.db"), "TESTING": True,
                               "SECRET_KEY": "test-key"})
        self.client = self.app.test_client()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, url, data=None, follow=True):
        with self.client.session_transaction() as sess:
            sess["csrf_token"] = "token"
        return self.client.post(url, data={"csrf_token": "token", **(data or {})}, follow_redirects=follow)

    def add_book(self, **overrides):
        form = {"isbn": "9780132350884", "title": "Clean Code", "author": "Robert Martin",
                "category": "Technology", "total_quantity": "2", "publisher": "PH",
                "publication_year": "2008", "shelf_location": "T-01"}
        form.update(overrides)
        return self.post("/books/add", form)

    def add_member(self, **overrides):
        form = {"full_name": "Aarav Sharma", "email": "aarav@example.com", "phone": "9820011111", "address": "Kalyan"}
        form.update(overrides)
        return self.post("/members/add", form)

    def stock(self):
        conn = db.get_connection(self.app.config["DATABASE"])
        try:
            return tuple(conn.execute("SELECT available_quantity, total_quantity FROM books").fetchone())
        finally:
            conn.close()

    def test_all_pages_load_on_an_empty_database(self):
        for url in ["/", "/books", "/books/add", "/members", "/members/add", "/issue", "/return",
                    "/transactions", "/reports", *[f"/reports?type={k}" for k in reports.REPORTS]]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_unknown_urls_give_friendly_404(self):
        for url in ("/nope", "/books/BK-0999", "/books/BK-0999/edit", "/members/MEM-0999/edit", "/reports?type=bad"):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 404, url)
            self.assertIn(b"Back to dashboard", response.data)

    def test_post_without_csrf_token_is_rejected(self):
        response = self.client.post("/books/add", data={"title": "x"})
        self.assertEqual(response.status_code, 400)
        response = self.client.post("/books/add", data={"csrf_token": "forged"})
        self.assertEqual(response.status_code, 400)

    def test_security_headers_present(self):
        headers = self.client.get("/").headers
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_book_lifecycle_through_the_browser_routes(self):
        page = self.add_book()
        self.assertIn(b"BK-0001", page.data)
        self.assertIn(b"was added to the catalogue", page.data)
        dup = self.add_book(title="Copy")
        self.assertEqual(dup.status_code, 400)
        self.assertIn(b"already exists", dup.data)
        invalid = self.add_book(isbn="1", total_quantity="0")
        self.assertEqual(invalid.status_code, 400)
        self.assertIn(b"valid 10- or 13-digit ISBN", invalid.data)
        edit_page = self.client.get("/books/BK-0001/edit")
        self.assertIn(b'value="Clean Code"', edit_page.data)
        self.assertIn(b"was updated", self.post("/books/BK-0001/edit", {
            "isbn": "9780132350884", "title": "Clean Code 2e", "author": "Robert Martin",
            "category": "Technology", "total_quantity": "5"}).data)
        self.assertEqual(self.stock(), (5, 5))
        self.assertIn(b"was deleted", self.post("/books/BK-0001/delete").data)
        self.assertEqual(self.client.get("/books/BK-0001").status_code, 404)

    def test_member_lifecycle_and_duplicate_email(self):
        self.assertIn(b"MEM-0001", self.add_member().data)
        dup = self.add_member(full_name="Someone Else")
        self.assertEqual(dup.status_code, 400)
        self.assertIn(b"already registered", dup.data)
        self.assertEqual(self.add_member(email="bad", phone="1").status_code, 400)
        self.assertIn(b"was updated", self.post("/members/MEM-0001/edit", {
            "full_name": "Aarav S.", "email": "aarav@example.com", "phone": "9820011111"}).data)
        self.assertIn(b"Aarav S.", self.client.get("/members?q=aarav").data)
        self.assertNotIn(b"Aarav S.", self.client.get("/members?q=nobody").data)

    def test_issue_return_flow_with_inventory_and_protection_rules(self):
        self.add_book(total_quantity="1")
        self.add_member()
        self.add_member(full_name="Priya", email="p@example.com")
        form = {"member_id": "MEM-0001", "book_id": "BK-0001", "issue_date": iso(0), "due_date": iso(14)}
        issued = self.post("/issue", form)
        self.assertIn(b"TXN-00001", issued.data)
        self.assertEqual(self.stock(), (0, 1))

        # unavailable book, deletion/edit protection
        blocked = self.post("/issue", {**form, "member_id": "MEM-0002"})
        self.assertEqual(blocked.status_code, 400)
        self.assertIn(b"No copies", blocked.data)
        self.assertIn(b"still issued", self.post("/books/BK-0001/delete").data)
        self.assertIn(b"still have 1 issued book", self.post("/members/MEM-0001/delete").data)
        self.assertEqual(self.stock(), (0, 1))

        # return page search and selection
        self.assertIn(b"TXN-00001", self.client.get("/return?q=MEM-0001").data)
        self.assertNotIn(b"TXN-00001", self.client.get("/return?q=MEM-0002").data)
        self.assertIn(b"Confirm return", self.client.get("/return?txn=TXN-00001").data)

        # return, then duplicate return
        self.assertIn(b"Return recorded", self.post("/return", {"transaction_id": "TXN-00001"}).data)
        self.assertEqual(self.stock(), (1, 1))
        again = self.post("/return", {"transaction_id": "TXN-00001"})
        self.assertIn(b"already been returned", again.data)
        self.assertEqual(self.stock(), (1, 1))

        # now deletion is allowed and history survives
        self.assertIn(b"was removed", self.post("/members/MEM-0001/delete").data)
        self.assertIn(b"Aarav Sharma", self.client.get("/transactions?status=Returned").data)

    def test_issue_form_validation_errors(self):
        self.add_book()
        self.add_member()
        bad = self.post("/issue", {"member_id": "MEM-0001", "book_id": "BK-0001",
                                   "issue_date": iso(0), "due_date": iso(-3)})
        self.assertEqual(bad.status_code, 400)
        self.assertIn(b"due date cannot be before", bad.data)
        self.assertEqual(self.stock(), (2, 2))

    def test_reports_page_and_csv_export_match_filters(self):
        self.add_book()
        self.add_member()
        self.post("/issue", {"member_id": "MEM-0001", "book_id": "BK-0001", "issue_date": iso(0), "due_date": iso(7)})
        page = self.client.get("/reports?type=issued")
        self.assertIn(b"TXN-00001", page.data)
        response = self.client.get("/reports/export?type=issued")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["Content-Type"])
        self.assertIn("attachment", response.headers["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "Transaction ID")
        self.assertEqual(rows[1][0], "TXN-00001")
        empty = self.client.get(f"/reports/export?type=issued&start={iso(5)}&end={iso(9)}")
        self.assertEqual(len(list(csv.reader(io.StringIO(empty.data.decode("utf-8-sig"))))), 1)  # header only
        self.assertEqual(self.client.get("/reports/export?type=issued&start=2025-02-01&end=2025-01-01").status_code, 400)

    def test_user_input_is_escaped_in_html(self):
        self.add_book(title="<script>alert(1)</script>", isbn="9780201633610")
        html = self.client.get("/books").data
        self.assertNotIn(b"<script>alert(1)</script>", html)
        self.assertIn(b"&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_sql_injection_attempts_are_treated_as_text(self):
        self.add_book()
        for payload in ("' OR 1=1 --", "x'; DROP TABLE books; --"):
            self.assertEqual(self.client.get("/books", query_string={"q": payload}).status_code, 200)
        self.assertEqual(self.stock(), (2, 2))


if __name__ == "__main__":
    unittest.main()
