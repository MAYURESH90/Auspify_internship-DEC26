# Student Management System

A web application for managing student records, built with Flask and SQLite.

## Objectives

- Add, view, update and delete student records.
- Search students by name, student ID or email, and filter by course/department.
- Store data permanently in SQLite with validation and safe, parameterised queries.

## Features

- **Dashboard** with total students, departments in use, students added this month, recently added students, a department breakdown, a Quick add button and global search.
- **Add student** with automatic unique IDs (format `STU-2026-0001`), field validation, email format check and duplicate-email prevention.
- **Student table** showing ID, name, email, phone, course/department, semester, gender, date of birth, address, enrollment date and View / Edit / Delete actions.
- **Student profile** page, and an **edit form** pre-filled with the current data.
- **Delete confirmation** dialog before a record is removed.
- **Search and filter** (name, student ID, email, department), with empty-state messages.
- Success and error notifications, responsive layout (desktop, tablet, mobile), CSRF protection on all forms.

## Technologies

Python 3.9+, Flask 3, SQLite (Python `sqlite3`), HTML5, CSS3, JavaScript, Bootstrap 5.3 and Bootstrap Icons (loaded from a CDN, so an internet connection is needed to see the full styling).

## Project structure

```
student-management-system/
├── app.py              Flask app: routes, validation, CSRF, error pages
├── database.py         SQLite schema and all queries
├── requirements.txt
├── README.md
├── database/           students.db is created here automatically
├── templates/          base, dashboard, students, add/edit form, details, error, partials
├── static/
│   ├── css/style.css
│   ├── js/script.js
│   └── images/
└── tests/test_app.py   Automated tests
```

## Installation (Windows + VS Code)

1. Install Python 3.9 or newer from python.org. Tick **"Add Python to PATH"** during setup.
2. Extract the project, then in VS Code choose **File > Open Folder** and select `student-management-system`.
3. Open a terminal with **Terminal > New Terminal** (PowerShell) and run:

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process RemoteSigned` once and activate again.

## Run the application

```powershell
python app.py
```

Open **http://127.0.0.1:5000** in your browser. Stop the server with `Ctrl + C`.

## Database

SQLite file `database/students.db` is created automatically on first start, with a `students` table:
`id` (primary key), `student_id` (unique), `full_name`, `email` (unique, case-insensitive), `phone`, `gender`, `date_of_birth`, `department`, `semester`, `address`, `enrollment_date`, `created_at`, `updated_at`.
Data persists between restarts. Delete `students.db` to start with an empty database.
The session secret is read from the `SECRET_KEY` environment variable, or generated once and saved in `database/secret.key`.

## Testing

```powershell
python -m unittest discover -s tests -v
```

The 24 tests use a temporary database and cover startup, create, duplicate email, validation, search/filter, update, delete, persistence after restart, CSRF and output escaping. No extra packages are required.
