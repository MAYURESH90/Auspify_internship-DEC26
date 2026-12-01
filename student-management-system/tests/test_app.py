"""Backend tests. Run with:  python -m unittest discover -s tests -v"""
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import database as db  # noqa: E402
from app import create_app  # noqa: E402


def student_form(**overrides):
    form = {"full_name": "Aarav Sharma", "email": "aarav@college.edu", "phone": "+91 98765 43210",
            "gender": "Male", "date_of_birth": "2004-05-14", "department": "Computer Science",
            "semester": "3", "address": "12 Park Street, Mumbai", "enrollment_date": "2022-08-01"}
    form.update(overrides)
    return form


class BaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "database", "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path,
                               "SECRET_KEY": "test", "CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, **overrides):
        return self.client.post("/students/add", data=student_form(**overrides), follow_redirects=True)

    def row_count(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]


class StartupTests(BaseTestCase):
    def test_database_and_table_created_automatically(self):
        self.assertTrue(os.path.exists(self.db_path))
        with sqlite3.connect(self.db_path) as conn:
            columns = [r[1] for r in conn.execute("PRAGMA table_info(students)")]
        for name in ("id", "student_id", "full_name", "email", "phone", "gender", "date_of_birth",
                     "department", "semester", "address", "enrollment_date", "created_at", "updated_at"):
            self.assertIn(name, columns)

    def test_all_pages_load(self):
        self.add()
        for url in ("/", "/students", "/students/add", "/students/1", "/students/1/edit"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_unknown_student_returns_404(self):
        for url in ("/students/99", "/students/99/edit"):
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post("/students/99/delete").status_code, 404)

    def test_empty_states(self):
        self.assertIn(b"No students found", self.client.get("/students").data)
        self.assertIn(b"No students found", self.client.get("/").data)


class CreateTests(BaseTestCase):
    def test_add_student_saves_and_shows_success(self):
        response = self.add()
        self.assertIn(b"was added with ID", response.data)
        self.assertEqual(self.row_count(), 1)
        self.assertIn(b"Aarav Sharma", self.client.get("/students").data)

    def test_student_ids_are_unique_and_sequential(self):
        self.add()
        self.add(email="second@college.edu")
        with self.app.app_context():
            ids = [s["student_id"] for s in db.list_students()]
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(all(i.startswith("STU-") for i in ids))
        self.assertEqual(sorted(ids)[1][-4:], "0002")

    def test_duplicate_email_rejected_case_insensitive(self):
        self.add()
        response = self.add(email="AARAV@college.edu", full_name="Someone Else")
        self.assertIn(b"already registered", response.data)
        self.assertEqual(self.row_count(), 1)

    def test_required_fields_validated(self):
        response = self.client.post("/students/add", data={})
        self.assertEqual(response.status_code, 200)
        for message in (b"Enter the full name", b"valid email", b"phone number", b"Select a gender",
                        b"course or department", b"valid date of birth", b"valid enrollment date",
                        b"Enter the address"):
            self.assertIn(message, response.data)
        self.assertEqual(self.row_count(), 0)

    def test_field_validation_rules(self):
        cases = {"email": "not-an-email", "phone": "abc", "gender": "Robot", "semester": "9",
                 "department": "Astrology", "date_of_birth": "2999-01-01",
                 "enrollment_date": "2999-01-01"}
        for field, bad in cases.items():
            self.client.post("/students/add", data=student_form(**{field: bad}))
        self.assertEqual(self.row_count(), 0)

    def test_enrollment_must_follow_birth_date(self):
        self.client.post("/students/add", data=student_form(enrollment_date="2000-01-01"))
        self.assertEqual(self.row_count(), 0)

    def test_sql_injection_text_is_stored_literally(self):
        self.add(full_name="Robert'); DROP TABLE students;--")
        self.assertEqual(self.row_count(), 1)

    def test_html_is_escaped_on_output(self):
        self.add(full_name="<script>alert(1)</script>")
        self.assertNotIn(b"<script>alert(1)</script>", self.client.get("/students").data)


class UpdateDeleteTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.add()
        self.add(full_name="Meera Iyer", email="meera@college.edu", department="Physics")

    def test_edit_form_is_prefilled(self):
        page = self.client.get("/students/1/edit").data
        self.assertIn(b"Aarav Sharma", page)
        self.assertIn(b"aarav@college.edu", page)

    def test_update_saves_changes(self):
        response = self.client.post("/students/1/edit", data=student_form(full_name="Aarav K Sharma"),
                                    follow_redirects=True)
        self.assertIn(b"were saved", response.data)
        self.assertIn(b"Aarav K Sharma", response.data)

    def test_update_can_keep_own_email_but_not_take_another(self):
        ok = self.client.post("/students/1/edit", data=student_form(), follow_redirects=True)
        self.assertIn(b"were saved", ok.data)
        bad = self.client.post("/students/1/edit", data=student_form(email="meera@college.edu"))
        self.assertIn(b"already registered", bad.data)

    def test_delete_removes_record(self):
        response = self.client.post("/students/1/delete", follow_redirects=True)
        self.assertIn(b"was deleted", response.data)
        self.assertEqual(self.row_count(), 1)
        self.assertEqual(self.client.get("/students/1").status_code, 404)

    def test_delete_requires_post(self):
        self.assertEqual(self.client.get("/students/1/delete").status_code, 405)


class SearchTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.add()
        self.add(full_name="Meera Iyer", email="meera@college.edu", department="Physics")
        self.add(full_name="100% Match_Test", email="pct@college.edu", department="Physics")

    def test_search_by_name_email_and_student_id(self):
        self.assertIn(b"Meera Iyer", self.client.get("/students?q=meera").data)
        self.assertNotIn(b"Aarav Sharma", self.client.get("/students?q=meera").data)
        self.assertIn(b"aarav@college.edu", self.client.get("/students?q=aarav@").data)
        with self.app.app_context():
            sid = db.get_student(1)["student_id"]
        self.assertIn(b"Aarav Sharma", self.client.get(f"/students?q={sid}").data)

    def test_department_filter(self):
        page = self.client.get("/students?department=Physics").data
        self.assertIn(b"Meera Iyer", page)
        self.assertNotIn(b"Aarav Sharma", page)

    def test_search_and_filter_combine(self):
        page = self.client.get("/students?q=meera&department=Computer+Science").data
        self.assertIn(b"No students found", page)

    def test_wildcards_are_literal(self):
        with self.app.app_context():
            self.assertEqual(len(db.list_students("%")), 1)
            self.assertEqual(len(db.list_students("_")), 1)


class PersistenceAndSecurityTests(BaseTestCase):
    def test_data_survives_restart(self):
        self.add()
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path,
                                "SECRET_KEY": "test", "CSRF_ENABLED": False})
        self.assertIn(b"Aarav Sharma", restarted.test_client().get("/students").data)

    def test_csrf_blocks_posts_without_token(self):
        app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test"})
        client = app.test_client()
        self.assertEqual(client.post("/students/add", data=student_form()).status_code, 400)
        self.assertEqual(self.row_count(), 0)

    def test_csrf_accepts_valid_token(self):
        app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test"})
        client = app.test_client()
        client.get("/students/add")
        with client.session_transaction() as session:
            token = session["csrf_token"]
        response = client.post("/students/add", data=student_form(csrf_token=token))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.row_count(), 1)


if __name__ == "__main__":
    unittest.main()
