"""Automated tests for the Employee Management System (standard-library unittest)."""
import csv
import io
import json
import re
import shutil
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import database as store
from app import create_app

ADMIN_PASSWORD = "Test@12345"


class BaseTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = str(Path(self.tmp) / "test.db")
        self.app = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-key",
                               "ADMIN_PASSWORD": ADMIN_PASSWORD})
        self.client = self.app.test_client()
        self.login()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers ---------------------------------------------------------------
    def status(self, url):
        response = self.client.get(url)
        response.close()
        return response.status_code

    def token(self, client=None):
        client = client or self.client
        client.get("/login")
        with client.session_transaction() as session:
            return session["_csrf"]

    def login(self, client=None, password=ADMIN_PASSWORD):
        client = client or self.client
        return client.post("/login", data={"username": "admin", "password": password,
                                           "csrf_token": self.token(client)}, follow_redirects=True)

    def post(self, url, data=None, follow=True):
        with self.client.session_transaction() as session:
            data = dict(data or {}, csrf_token=session["_csrf"])
        return self.client.post(url, data=data, follow_redirects=follow)

    def query(self, sql, params=()):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            return connection.execute(sql, params).fetchall()
        finally:
            connection.close()

    def add_department(self, name="Engineering", **extra):
        self.post("/departments/add", {"department_name": name, **extra})
        return self.query("SELECT id FROM departments WHERE department_name = ?", (name,))[0]["id"]

    def employee_data(self, department_id, **overrides):
        data = {"first_name": "Asha", "last_name": "Verma", "email": "asha.verma@example.com",
                "phone": "+1 555 010 2000", "gender": "Female", "date_of_birth": "1992-04-12",
                "address": "12 Park Street, Springfield", "department_id": department_id,
                "designation": "Software Engineer", "joining_date": "2023-03-01", "employment_type": "Full-Time",
                "employment_status": "Active", "manager_id": "", "basic_salary": "55000"}
        data.update(overrides)
        return data

    def add_employee(self, department_id, **overrides):
        data = self.employee_data(department_id, **overrides)
        self.post("/employees/add", data)
        rows = self.query("SELECT id FROM employees WHERE email = ?", (data["email"].lower(),))
        return rows[0]["id"] if rows else None


class StartupAndDatabaseTests(BaseTestCase):
    def test_app_starts_and_login_page_renders(self):
        self.assertEqual(self.app.test_client().get("/login").status_code, 200)

    def test_database_initialises_with_required_tables_and_admin(self):
        tables = {r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({"employees", "departments", "employee_history", "users"} <= tables)
        self.assertEqual(len(self.query("SELECT * FROM users")), 1)

    def test_login_required_and_wrong_password_rejected(self):
        anonymous = self.app.test_client()
        self.assertEqual(anonymous.get("/employees").status_code, 302)
        response = self.login(anonymous, password="wrong")
        self.assertIn(b"incorrect", response.data)
        self.assertEqual(anonymous.get("/employees").status_code, 302)

    def test_post_without_csrf_token_is_rejected(self):
        response = self.client.post("/departments/add", data={"department_name": "Sneaky"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.query("SELECT * FROM departments"), [])

    def test_password_can_be_changed(self):
        self.post("/settings/password", {"current_password": ADMIN_PASSWORD, "new_password": "NewPass123",
                                         "confirm_password": "NewPass123"})
        other = self.app.test_client()
        self.assertIn(b"incorrect", self.login(other, password=ADMIN_PASSWORD).data)
        self.assertNotIn(b"incorrect", self.login(other, password="NewPass123").data)


class EmployeeTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.dept = self.add_department()

    def test_employee_registration_generates_id_and_history(self):
        pk = self.add_employee(self.dept)
        row = self.query("SELECT * FROM employees WHERE id = ?", (pk,))[0]
        self.assertEqual(row["employee_id"], f"EMP{pk:04d}")
        self.assertEqual(row["basic_salary"], 55000.0)
        history = self.query("SELECT action_type FROM employee_history WHERE employee_id = ?", (pk,))
        self.assertEqual([h["action_type"] for h in history], ["CREATED"])

    def test_employee_ids_are_unique_and_sequential(self):
        first = self.add_employee(self.dept)
        second = self.add_employee(self.dept, email="second@example.com")
        ids = [r["employee_id"] for r in self.query("SELECT employee_id FROM employees ORDER BY id")]
        self.assertEqual(ids, [f"EMP{first:04d}", f"EMP{second:04d}"])
        self.assertEqual(len(set(ids)), 2)

    def test_duplicate_employee_id_is_prevented_by_database(self):
        pk = self.add_employee(self.dept)
        code = self.query("SELECT employee_id FROM employees WHERE id = ?", (pk,))[0]["employee_id"]
        connection = sqlite3.connect(self.db_path)
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO employees (employee_id, first_name, last_name, email, phone, address, department_id, "
                "designation, joining_date, employment_type, employment_status, created_at, updated_at) "
                "VALUES (?, 'A', 'B', 'dup-id@example.com', '5550102000', 'x', ?, 'x', '2023-01-01', 'Intern', "
                "'Active', 'n', 'n')", (code, self.dept))
        connection.close()

    def test_duplicate_email_is_prevented_case_insensitively(self):
        self.add_employee(self.dept)
        response = self.post("/employees/add", self.employee_data(self.dept, email="ASHA.VERMA@example.com"))
        self.assertIn(b"already registered", response.data)
        self.assertEqual(len(self.query("SELECT * FROM employees")), 1)

    def test_invalid_input_is_not_saved(self):
        bad_cases = {
            "email": "not-an-email", "phone": "abc", "joining_date": "2023-13-45",
            "basic_salary": "-5", "first_name": "", "employment_status": "Retired",
            "date_of_birth": "2030-01-01", "department_id": "9999",
        }
        for field, value in bad_cases.items():
            with self.subTest(field=field):
                data = self.employee_data(self.dept)
                data[field] = value
                self.post("/employees/add", data)
                self.assertEqual(self.query("SELECT * FROM employees"), [])

    def test_non_numeric_salary_and_future_joining_date_rejected(self):
        self.post("/employees/add", self.employee_data(self.dept, basic_salary="lots"))
        far = (date.today() + timedelta(days=800)).isoformat()
        self.post("/employees/add", self.employee_data(self.dept, joining_date=far))
        self.assertEqual(self.query("SELECT * FROM employees"), [])

    def test_optional_fields_may_be_blank(self):
        pk = self.add_employee(self.dept, gender="", date_of_birth="", basic_salary="", manager_id="")
        row = self.query("SELECT * FROM employees WHERE id = ?", (pk,))[0]
        self.assertIsNone(row["basic_salary"])
        self.assertIsNone(row["gender"])

    def test_employee_can_be_viewed(self):
        pk = self.add_employee(self.dept)
        self.assertIn(b"Asha Verma", self.client.get(f"/employees/{pk}").data)
        self.assertIn(b"EMP", self.client.get("/employees").data)
        self.assertEqual(self.client.get("/employees/9999").status_code, 404)

    def test_employee_update_records_history_for_each_changed_field(self):
        pk = self.add_employee(self.dept)
        other = self.add_department("Finance")
        self.post(f"/employees/{pk}/edit", self.employee_data(
            other, designation="Senior Engineer", employment_status="On Leave"))
        row = self.query("SELECT * FROM employees WHERE id = ?", (pk,))[0]
        self.assertEqual((row["designation"], row["employment_status"], row["department_id"]),
                         ("Senior Engineer", "On Leave", other))
        history = {h["field_changed"]: (h["old_value"], h["new_value"]) for h in self.query(
            "SELECT * FROM employee_history WHERE action_type = 'UPDATED' AND employee_id = ?", (pk,))}
        self.assertEqual(history["Designation"], ("Software Engineer", "Senior Engineer"))
        self.assertEqual(history["Employment status"], ("Active", "On Leave"))
        self.assertEqual(history["Department"], ("Engineering", "Finance"))
        self.assertIn(b"Senior Engineer", self.client.get(f"/employees/{pk}/history").data)

    def test_update_without_changes_adds_no_history(self):
        pk = self.add_employee(self.dept)
        self.post(f"/employees/{pk}/edit", self.employee_data(self.dept))
        self.assertEqual(len(self.query("SELECT * FROM employee_history WHERE employee_id = ?", (pk,))), 1)

    def test_edit_form_is_prepopulated(self):
        pk = self.add_employee(self.dept)
        page = self.client.get(f"/employees/{pk}/edit").data.decode()
        self.assertIn('value="asha.verma@example.com"', page)
        self.assertIn('value="55000.00"', page)

    def test_updating_to_another_employees_email_is_rejected(self):
        self.add_employee(self.dept)
        pk = self.add_employee(self.dept, email="b@example.com")
        response = self.post(f"/employees/{pk}/edit", self.employee_data(self.dept, email="asha.verma@example.com"))
        self.assertIn(b"already registered", response.data)

    def test_history_is_read_only(self):
        pk = self.add_employee(self.dept)
        connection = sqlite3.connect(self.db_path)
        with self.assertRaises(sqlite3.DatabaseError):
            connection.execute("UPDATE employee_history SET action_type = 'X' WHERE employee_id = ?", (pk,))
        with self.assertRaises(sqlite3.DatabaseError):
            connection.execute("DELETE FROM employee_history WHERE employee_id = ?", (pk,))
        connection.close()
        self.assertEqual(self.post(f"/employees/{pk}/history", follow=False).status_code, 405)

    def test_delete_archives_employee_and_keeps_history_then_restores(self):
        pk = self.add_employee(self.dept)
        self.post(f"/employees/{pk}/delete")
        row = self.query("SELECT is_archived FROM employees WHERE id = ?", (pk,))[0]
        self.assertEqual(row["is_archived"], 1)
        self.assertNotIn(b"Asha Verma", self.client.get("/employees").data)
        self.assertNotIn(b"Asha Verma", self.client.get("/directory").data)
        self.assertIn(b"Asha Verma", self.client.get("/employees?archived=1").data)
        self.assertEqual(self.client.get(f"/employees/{pk}/edit", follow_redirects=False).status_code, 302)
        actions = [h["action_type"] for h in self.query("SELECT action_type FROM employee_history ORDER BY id")]
        self.assertEqual(actions, ["CREATED", "ARCHIVED"])
        self.post(f"/employees/{pk}/restore")
        self.assertIn(b"Asha Verma", self.client.get("/employees").data)

    def test_archiving_a_manager_detaches_reports_and_department_head(self):
        manager = self.add_employee(self.dept, email="boss@example.com", first_name="Boss")
        report = self.add_employee(self.dept, email="rep@example.com", first_name="Rep", manager_id=str(manager))
        self.post(f"/departments/{self.dept}/edit", {"department_name": "Engineering", "department_head_id": manager})
        self.post(f"/employees/{manager}/delete")
        self.assertIsNone(self.query("SELECT manager_id FROM employees WHERE id = ?", (report,))[0]["manager_id"])
        self.assertIsNone(self.query("SELECT department_head_id FROM departments WHERE id = ?", (self.dept,))[0][0])

    def test_employee_cannot_report_to_self_or_create_cycle(self):
        boss = self.add_employee(self.dept, email="boss@example.com")
        rep = self.add_employee(self.dept, email="rep@example.com", manager_id=str(boss))
        self.post(f"/employees/{boss}/edit", self.employee_data(self.dept, email="boss@example.com", manager_id=str(rep)))
        self.assertIsNone(self.query("SELECT manager_id FROM employees WHERE id = ?", (boss,))[0]["manager_id"])
        self.post(f"/employees/{boss}/edit", self.employee_data(self.dept, email="boss@example.com", manager_id=str(boss)))
        self.assertIsNone(self.query("SELECT manager_id FROM employees WHERE id = ?", (boss,))[0]["manager_id"])


class DepartmentTests(BaseTestCase):
    def test_department_creation_generates_id(self):
        pk = self.add_department("Human Resources", description="People team")
        row = self.query("SELECT * FROM departments WHERE id = ?", (pk,))[0]
        self.assertEqual(row["department_id"], f"DEP{pk:03d}")
        self.assertEqual(row["description"], "People team")

    def test_department_can_be_edited(self):
        pk = self.add_department("Ops")
        self.post(f"/departments/{pk}/edit", {"department_name": "Operations", "description": "Runs things"})
        row = self.query("SELECT * FROM departments WHERE id = ?", (pk,))[0]
        self.assertEqual((row["department_name"], row["description"]), ("Operations", "Runs things"))

    def test_duplicate_department_names_are_prevented(self):
        self.add_department("Sales")
        response = self.post("/departments/add", {"department_name": "sales"})
        self.assertIn(b"already exists", response.data)
        self.assertEqual(len(self.query("SELECT * FROM departments")), 1)
        other = self.add_department("Marketing")
        response = self.post(f"/departments/{other}/edit", {"department_name": "SALES"})
        self.assertIn(b"already exists", response.data)

    def test_empty_department_can_be_deleted(self):
        pk = self.add_department("Temp")
        self.post(f"/departments/{pk}/delete")
        self.assertEqual(self.query("SELECT * FROM departments"), [])

    def test_department_with_employees_cannot_be_deleted_until_reassigned(self):
        source, target = self.add_department("Source"), self.add_department("Target")
        employee = self.add_employee(source)
        response = self.post(f"/departments/{source}/delete")
        self.assertIn(b"cannot be deleted", response.data)
        self.assertEqual(len(self.query("SELECT * FROM departments")), 2)
        self.post(f"/departments/{source}/reassign", {"target_department": target})
        self.assertEqual(self.query("SELECT department_id FROM employees WHERE id = ?", (employee,))[0][0], target)
        change = self.query("SELECT * FROM employee_history WHERE field_changed = 'Department'")[0]
        self.assertEqual((change["old_value"], change["new_value"]), ("Source", "Target"))
        self.post(f"/departments/{source}/delete")
        self.assertEqual([r["department_name"] for r in self.query("SELECT department_name FROM departments")], ["Target"])

    def test_archived_employees_also_block_department_deletion(self):
        dept = self.add_department("Legacy")
        employee = self.add_employee(dept)
        self.post(f"/employees/{employee}/delete")
        self.post(f"/departments/{dept}/delete")
        self.assertEqual(len(self.query("SELECT * FROM departments")), 1)

    def test_department_employee_counts_and_search(self):
        dept = self.add_department("Engineering")
        self.add_department("Finance")
        first = self.add_employee(dept)
        self.add_employee(dept, email="b@example.com")
        self.post(f"/departments/{dept}/edit", {"department_name": "Engineering", "department_head_id": first})
        rows = {r["department_name"]: r["employee_count"] for r in store.list_departments(self.connection())}
        self.assertEqual(rows, {"Engineering": 2, "Finance": 0})
        self.assertIn(b"Finance", self.client.get("/departments?q=fin").data)
        self.assertNotIn(b"Finance", self.client.get("/departments?q=Asha").data)
        self.assertIn(b"Engineering", self.client.get("/departments?q=DEP001").data)
        self.assertIn(b"Asha Verma", self.client.get(f"/departments/{dept}").data)

    def connection(self):
        connection = store.connect(self.db_path)
        self.addCleanup(connection.close)
        return connection


class SearchFilterAndDirectoryTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.eng, self.fin = self.add_department("Engineering"), self.add_department("Finance")
        self.add_employee(self.eng, first_name="Asha", last_name="Verma", email="asha@example.com",
                          phone="+1 555 010 1111", designation="Developer", joining_date="2021-01-10")
        self.add_employee(self.fin, first_name="Ben", last_name="Carter", email="ben@example.com",
                          phone="+1 555 010 2222", designation="Accountant", employment_type="Contract",
                          employment_status="On Leave", joining_date="2023-06-15")
        self.add_employee(self.fin, first_name="Chloe", last_name="Dunn", email="chloe@example.com",
                          phone="+1 555 010 3333", designation="Analyst", employment_type="Part-Time",
                          employment_status="Resigned", joining_date="2022-02-20")

    def names(self, url):
        page = self.client.get(url).data.decode()
        return {n for n in ("Asha Verma", "Ben Carter", "Chloe Dunn") if n in page}

    def test_search_by_each_supported_field(self):
        employee_code = self.query("SELECT employee_id FROM employees WHERE email='ben@example.com'")[0][0]
        for term, expected in {"carter": {"Ben Carter"}, "Asha V": {"Asha Verma"}, employee_code: {"Ben Carter"},
                               "chloe@example": {"Chloe Dunn"}, "555 010 1111": {"Asha Verma"},
                               "Accountant": {"Ben Carter"}, "zzz": set()}.items():
            with self.subTest(term=term):
                self.assertEqual(self.names(f"/employees?q={term}"), expected)

    def test_search_treats_wildcards_literally(self):
        self.assertEqual(self.names("/employees?q=%25"), set())

    def test_filters(self):
        self.assertEqual(self.names(f"/employees?department={self.fin}"), {"Ben Carter", "Chloe Dunn"})
        self.assertEqual(self.names("/employees?status=On+Leave"), {"Ben Carter"})
        self.assertEqual(self.names("/employees?employment_type=Part-Time"), {"Chloe Dunn"})
        self.assertEqual(self.names("/employees?joined_from=2022-01-01&joined_to=2022-12-31"), {"Chloe Dunn"})
        self.assertEqual(self.names(f"/employees?department={self.fin}&status=Resigned"), {"Chloe Dunn"})

    def test_sorting(self):
        def order(query):
            page = self.client.get(f"/employees?{query}").data.decode()
            return sorted((page.index(n), n) for n in ("Asha Verma", "Ben Carter", "Chloe Dunn") if n in page)
        self.assertEqual([n for _, n in order("sort=name&dir=desc")], ["Chloe Dunn", "Ben Carter", "Asha Verma"])
        self.assertEqual([n for _, n in order("sort=joining_date&dir=asc")], ["Asha Verma", "Chloe Dunn", "Ben Carter"])
        self.assertEqual([n for _, n in order("sort=department&dir=asc")][0], "Asha Verma")

    def test_pagination(self):
        for i in range(12):
            self.add_employee(self.eng, email=f"p{i}@example.com", first_name="Pat" + chr(97 + i))
        first = self.client.get("/employees").data.decode()
        second = self.client.get("/employees?page=2").data.decode()
        self.assertIn("Showing 1 to 10 of 15", first)
        self.assertEqual(len(re.findall(r'<td class="text-nowrap">EMP', first)), 10)
        self.assertIn("Showing 11 to 15 of 15", second)

    def test_directory_shows_accurate_records_in_both_layouts(self):
        for view in ("cards", "list"):
            page = self.client.get(f"/directory?view={view}").data.decode()
            for text in ("Asha Verma", "Developer", "Engineering", "Ben Carter", "On Leave", "Chloe Dunn"):
                self.assertIn(text, page)
        self.assertEqual(self.names("/directory?status=Active"), {"Asha Verma"})
        self.assertEqual(self.names(f"/directory?department={self.fin}&employment_type=Contract"), {"Ben Carter"})
        self.assertEqual(self.names("/directory?q=dunn"), {"Chloe Dunn"})


class DashboardAndReportTests(BaseTestCase):
    def setUp(self):
        super().setUp()
        self.eng, self.fin = self.add_department("Engineering"), self.add_department("Finance")
        self.add_department("Empty Dept")
        recent_join = (date.today() - timedelta(days=5)).isoformat()
        specs = [("a", self.eng, "Active", "Full-Time", "2020-05-01"), ("b", self.eng, "Active", "Intern", recent_join),
                 ("c", self.fin, "Inactive", "Contract", "2021-07-01"), ("d", self.fin, "On Leave", "Full-Time", "2019-01-01"),
                 ("e", self.fin, "Resigned", "Part-Time", "2018-01-01")]
        for key, dept, status, kind, joined in specs:
            self.add_employee(dept, first_name=f"Person{key.upper()}", email=f"{key}@example.com",
                              employment_status=status, employment_type=kind, joining_date=joined)

    def test_dashboard_statistics_match_database(self):
        with self.app.app_context():
            stats = store.dashboard_stats(store.get_db())
            distribution = {r["department_name"]: r["employee_count"] for r in store.department_distribution(store.get_db())}
        self.assertEqual(stats["total"], 5)
        self.assertEqual(stats["by_status"], {"Active": 2, "Inactive": 1, "On Leave": 1, "Resigned": 1})
        self.assertEqual(stats["departments"], 3)
        self.assertEqual(stats["recent"], 5)
        self.assertEqual(distribution, {"Engineering": 2, "Finance": 3, "Empty Dept": 0})
        page = self.client.get("/").data.decode()
        chart = json.loads(re.search(r'id="chart-data">(.*?)</script>', page, re.S).group(1))
        self.assertEqual(chart["departments"]["counts"], [3, 2, 0])
        self.assertEqual(chart["statuses"]["counts"], [2, 1, 1, 1])
        self.assertIn("PersonA", page)

    def test_dashboard_updates_after_changes(self):
        pk = self.query("SELECT id FROM employees WHERE email = 'a@example.com'")[0]["id"]
        self.post(f"/employees/{pk}/delete")
        with self.app.app_context():
            self.assertEqual(store.dashboard_stats(store.get_db())["total"], 4)
        self.assertIn(b"Archived", self.client.get("/").data)

    def report(self, report_type, query=""):
        response = self.client.get(f"/reports/export?type={report_type}{query}")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.content_type)
        return list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))

    def test_status_reports(self):
        for key, status, count in (("active", "Active", 2), ("inactive", "Inactive", 1),
                                   ("on_leave", "On Leave", 1), ("resigned", "Resigned", 1)):
            with self.subTest(report=key):
                rows = self.report(key)
                self.assertEqual(len(rows) - 1, count)
                self.assertTrue(all(r[7] == status for r in rows[1:]))
                self.assertIn(status.encode(), self.client.get(f"/reports?type={key}").data)

    def test_complete_report_and_filters(self):
        self.assertEqual(len(self.report("complete")) - 1, 5)
        self.assertEqual(len(self.report("complete", f"&department={self.fin}")) - 1, 3)
        self.assertEqual(len(self.report("complete", "&status=Active")) - 1, 2)
        rows = self.report("complete", f"&department={self.fin}&status=Resigned")
        self.assertEqual([r[1] for r in rows[1:]], ["PersonE Verma"])
        rows = self.report("complete", "&joined_from=2019-01-01&joined_to=2020-12-31")
        self.assertEqual({r[1] for r in rows[1:]}, {"PersonA Verma", "PersonD Verma"})

    def test_department_wise_report(self):
        rows = {r[1]: r for r in self.report("department")[1:]}
        self.assertEqual(rows["Engineering"][3:], ["2", "2", "0", "0", "0"])
        self.assertEqual(rows["Finance"][3:], ["3", "0", "1", "1", "1"])
        self.assertEqual(rows["Empty Dept"][3], "0")
        self.assertEqual(len(self.report("department", f"&department={self.eng}")) - 1, 1)

    def test_employment_type_report(self):
        rows = {r[0]: r for r in self.report("employment_type")[1:]}
        self.assertEqual({k: v[1] for k, v in rows.items()}, {"Full-Time": "2", "Part-Time": "1", "Contract": "1", "Intern": "1"})
        self.assertEqual(rows["Full-Time"][-1], "40.0%")

    def test_new_joiners_and_joining_date_reports(self):
        self.assertEqual([r[1] for r in self.report("new_joiners")[1:]], ["PersonB Verma"])
        wide = self.report("new_joiners", "&joined_from=2018-01-01&joined_to=2030-01-01")
        self.assertEqual(len(wide) - 1, 5)
        rows = self.report("joining_date")[1:]
        self.assertEqual([r[4] for r in rows], sorted(r[4] for r in rows))
        self.assertEqual(len(rows), 5)

    def test_report_pages_render_summary_and_every_report_type(self):
        from reports import REPORTS
        for definition in REPORTS:
            with self.subTest(report=definition["key"]):
                page = self.client.get(f"/reports?type={definition['key']}")
                self.assertEqual(page.status_code, 200)
                self.assertIn(definition["title"].encode(), page.data)
                self.assertIn(b"Export CSV", page.data)
        self.assertIn(b"Total employees", self.client.get("/reports?type=complete").data)

    def test_export_matches_selected_filters_and_download_headers(self):
        response = self.client.get(f"/reports/export?type=complete&department={self.eng}")
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn(".csv", response.headers["Content-Disposition"])
        names = [r[1] for r in csv.reader(io.StringIO(response.data.decode("utf-8-sig")))][1:]
        self.assertEqual(sorted(names), ["PersonA Verma", "PersonB Verma"])
        page = self.client.get(f"/reports?type=complete&department={self.eng}").data.decode()
        self.assertIn("/reports/export?type=complete&amp;department=" + str(self.eng), page)

    def test_archived_employees_are_excluded_from_reports(self):
        pk = self.query("SELECT id FROM employees WHERE email = 'e@example.com'")[0]["id"]
        self.post(f"/employees/{pk}/delete")
        self.assertEqual(len(self.report("resigned")) - 1, 0)

    def test_csv_export_neutralises_formulas(self):
        self.add_employee(self.eng, first_name="=SUM(A1)", email="f@example.com")
        # names must pass validation, so test the sanitiser directly
        from reports import _safe_cell
        self.assertEqual(_safe_cell("=SUM(A1)"), "'=SUM(A1)")
        self.assertEqual(_safe_cell("+1 555 010 2000"), "+1 555 010 2000")
        self.assertEqual(_safe_cell("@cmd"), "'@cmd")


class PersistenceAndNavigationTests(BaseTestCase):
    def test_data_persists_after_restarting_the_application(self):
        dept = self.add_department("Persistent")
        self.add_employee(dept)
        restarted = create_app({"TESTING": True, "DATABASE": self.db_path, "SECRET_KEY": "test-key",
                                "ADMIN_PASSWORD": ADMIN_PASSWORD})
        client = restarted.test_client()
        self.login(client)
        self.assertIn(b"Asha Verma", client.get("/employees").data)
        self.assertIn(b"Persistent", client.get("/departments").data)
        self.assertEqual(len(self.query("SELECT * FROM users")), 1)

    def test_all_navigation_links_and_forms_resolve(self):
        dept = self.add_department("Engineering")
        pk = self.add_employee(dept)
        pages = ["/", "/employees", "/employees/add", f"/employees/{pk}", f"/employees/{pk}/edit",
                 f"/employees/{pk}/history", "/directory", "/departments", "/departments/add",
                 f"/departments/{dept}", f"/departments/{dept}/edit", "/reports", "/reports?type=department", "/settings"]
        adapter = self.app.url_map.bind("localhost")
        seen = set()
        for page in pages:
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200, page)
            html = response.data.decode()
            for href in re.findall(r'href="(/[^"#]*)"', html):
                seen.add(href.replace("&amp;", "&"))
            for form in re.findall(r"<form[^>]*>", html):
                action = re.search(r'action="([^"]+)"', form)
                if action:
                    method = (re.search(r'method="(\w+)"', form) or re.search(r"()", form)).group(1).upper() or "GET"
                    adapter.match(action.group(1).split("?")[0], method=method)
        self.assertGreater(len(seen), 15)
        for href in sorted(seen):
            self.assertEqual(self.status(href), 200, href)

    def test_sidebar_contains_all_required_links(self):
        page = self.client.get("/").data.decode()
        for label in ("Dashboard", "Employees", "Departments", "Add Employee", "Employee Directory", "Reports", "Settings"):
            self.assertIn(f"<span>{label}</span>", page)

    def test_static_assets_served_and_script_has_no_debug_output(self):
        self.assertEqual(self.status("/static/js/script.js"), 200)
        self.assertNotIn("console.log", Path("static/js/script.js").read_text(encoding="utf-8"))
        self.assertEqual(self.status("/static/css/style.css"), 200)

    def test_error_pages_and_security_headers(self):
        response = self.client.get("/does-not-exist")
        self.assertEqual(response.status_code, 404)
        self.assertIn(b"Page not found", response.data)
        self.assertEqual(self.client.get("/employees").headers["X-Frame-Options"], "DENY")
        self.assertIn("default-src 'self'", self.client.get("/employees").headers["Content-Security-Policy"])

    def test_sql_injection_attempt_is_harmless(self):
        dept = self.add_department("Engineering")
        self.add_employee(dept)
        response = self.client.get("/employees?q=' OR 1=1 --&department=1;DROP TABLE employees")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.query("SELECT * FROM employees")), 1)

    def test_open_redirect_is_blocked(self):
        client = self.app.test_client()
        response = client.post("/login?next=//evil.example", data={"username": "admin", "password": ADMIN_PASSWORD,
                                                                  "csrf_token": self.token(client)})
        self.assertNotIn("evil.example", response.headers["Location"])


if __name__ == "__main__":
    unittest.main()
