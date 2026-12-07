# Employee Management System

A web application for managing employee records and organisational data, built for **Auspify Internship - Task 4 (Medium)**.
It follows the same stack as the earlier Student, Library and Inventory Management System projects: Flask, SQLite, Bootstrap 5 and JavaScript.

## Project overview

Administrators sign in to register employees, maintain departments, search and filter staff, review a dashboard of live statistics, generate reports and export them to CSV. Every change to an employee record is written to a read-only audit trail.

## Objectives

- Keep accurate, consistent employee and department records.
- Cover the task workflow: management screens, registration, update and deletion, report generation and performance optimisation.
- Demonstrate the software development lifecycle, database operations, application design and testing.

## Features

- **Dashboard** - total, active, inactive and on-leave employees, department count, recent additions; Chart.js charts for department and status distribution; recent registrations and recently updated records; quick actions and employee search. All numbers are calculated from the database.
- **Employees** - register, view, edit and delete with confirmation. Employee IDs (`EMP0001`) are generated automatically. Deleting archives the record (soft delete): it disappears from lists, reports and statistics, its history is kept, and it can be restored from *Show archived*.
- **Departments** - add, view, edit, delete and search by ID, name or head. Each shows its employee count and members. A department that still has employees cannot be deleted until they are reassigned (a reassign action is provided).
- **Employee Directory** - card or list layout, search, filters for department, status and employment type, and a profile page per employee.
- **Search, filter and sort** - search by name, ID, email, phone or designation; filter by department, status, employment type and joining date; sort by name, ID, joining date, department, designation or status; paginated.
- **Reports** - nine reports (complete, active, inactive, on leave, resigned, department-wise, employment type, new joiners, joining date) with summary figures, department, status and date-range filters, CSV export that matches the selected filters, and a print view.
- **Employee history** - each changed field is logged with old value, new value and time. The table is protected by database triggers so it cannot be edited or deleted.
- **Security** - login with hashed passwords, CSRF protection on every form, parameterised SQL, server-side validation, security headers, spreadsheet-formula protection in CSV exports. Basic salary is visible only to signed-in administrators.
- **Settings** - change password and view record counts.

## Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | HTML5, CSS3, JavaScript, Bootstrap 5, Bootstrap Icons, Chart.js (loaded from the jsDelivr CDN, so an internet connection is needed in the browser) |
| Backend | Python 3.10 or newer, Flask |
| Database | SQLite (Python standard library) |
| Tests | `unittest` (Python standard library) |

## Database design

**employees** - `id`, `employee_id` (unique), `first_name`, `last_name`, `email` (unique, case-insensitive), `phone`, `gender`, `date_of_birth`, `address`, `department_id` (FK to departments, restrict delete), `designation`, `joining_date`, `employment_type`, `employment_status`, `manager_id` (self-referencing FK), `basic_salary` (>= 0), `is_archived`, `created_at`, `updated_at`.

**departments** - `id`, `department_id` (unique, `DEP001`), `department_name` (unique, case-insensitive), `description`, `department_head_id` (FK to employees), `created_at`, `updated_at`.

**employee_history** - `id`, `employee_id` (FK to employees), `action_type`, `field_changed`, `old_value`, `new_value`, `changed_at`. Update and delete are blocked by triggers.

**users** - `id`, `username`, `password_hash`, `created_at` (administrator accounts).

Foreign keys are enabled on every connection, `CHECK` constraints restrict status, type, gender and salary values, and indexes cover department, status, type, joining date, archive flag, manager and name. Multi-step changes (create, update with history, archive, reassign) run in a single transaction. The database file is created automatically on first start.

## Project structure

```
employee-management-system/
├── app.py              Flask app: routes, CSRF, headers, error pages
├── database.py         Schema, connection handling and all SQL
├── validators.py       Form validation rules
├── reports.py          Report definitions, queries and CSV export
├── seed.py             Optional demo data loader
├── requirements.txt
├── README.md
├── database/           employee.db is created here on first run
├── templates/          base, dashboard, employees, forms, directory, departments, reports, settings, login, error
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   └── images/
└── tests/
    ├── __init__.py
    └── test_app.py
```

## Installation (Windows, VS Code)

1. Install Python 3.10 or newer from python.org and tick **Add python.exe to PATH**.
2. Unzip the project and open the `employee-management-system` folder in VS Code (**File > Open Folder**).
3. Open a terminal in VS Code (**Terminal > New Terminal**) and create a virtual environment:

   ```
   py -m venv venv
   venv\Scripts\activate
   ```

   If PowerShell blocks the activation script, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned` and activate again.
4. Install the dependencies:

   ```
   pip install -r requirements.txt
   ```

## Running the application

```
python app.py
```

Open **http://127.0.0.1:5000** in your browser and sign in with:

- Username: `admin`
- Password: `Admin@123`

Change the password under **Settings** straight away (or set the `EMS_ADMIN_PASSWORD` environment variable before the first start). Stop the server with `Ctrl+C`.

To fill the system with demonstration data (6 departments, 36 employees), run this once before or after starting the app:

```
python seed.py
```

## Running the tests

```
python -m unittest discover -s tests -t . -v
```

The suite covers start-up, database creation, registration and validation, duplicate IDs and emails, updates and history, archiving and restoring, departments and their deletion rules, search, filters, sorting, pagination, the directory, dashboard figures, every report, CSV export, persistence across restarts, navigation links and form targets, CSRF and security behaviour. It uses a temporary database, so your real data is never touched.

## Generating reports

1. Click **Reports** in the sidebar and choose a report from the list.
2. Narrow it with the department, status and joining-date filters, then click **Apply filters**. (Status reports such as *Active Employees* have the status fixed; *New Joiners* shows the last 30 days unless you pick a date range.)
3. Click **Export CSV** to download exactly what is on screen. The file opens in Excel. Use **Print** for a paper or PDF copy.

## Notes

- Deleting an employee archives it rather than erasing it, so historical reports and the audit trail stay intact.
- The session secret is generated on first run and stored in `database/secret.key`. Set `SECRET_KEY` to use your own.
- Run behind a production WSGI server and HTTPS before any real deployment; `python app.py` is intended for local use.
