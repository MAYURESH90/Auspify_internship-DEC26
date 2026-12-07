"""Optional: load realistic demonstration data into an empty database.

Usage:  python seed.py
Records are created through the same data layer as the web forms, so the audit
history is populated as well. The script refuses to run if employees already exist.
"""
import random
from datetime import date, timedelta

import database as store
from app import create_app

DEPARTMENTS = [
    ("Engineering", "Builds and maintains the company's software products."),
    ("Human Resources", "Recruitment, onboarding and employee welfare."),
    ("Finance", "Accounting, budgeting and financial reporting."),
    ("Sales", "Customer acquisition and account management."),
    ("Marketing", "Brand, campaigns and market research."),
    ("Operations", "Day-to-day business operations and logistics."),
]
DESIGNATIONS = {
    "Engineering": ["Software Engineer", "Senior Software Engineer", "QA Engineer", "DevOps Engineer"],
    "Human Resources": ["HR Executive", "Talent Acquisition Specialist", "HR Manager"],
    "Finance": ["Accountant", "Financial Analyst", "Finance Manager"],
    "Sales": ["Sales Executive", "Account Manager", "Sales Manager"],
    "Marketing": ["Marketing Executive", "Content Strategist", "Marketing Manager"],
    "Operations": ["Operations Coordinator", "Logistics Analyst", "Operations Manager"],
}
FIRST = ["Aarav", "Maya", "Liam", "Sofia", "Noah", "Priya", "Ethan", "Zara", "Lucas", "Anika", "Omar", "Elena",
         "Daniel", "Hana", "Marcus", "Isla", "Rohan", "Chloe", "Samuel", "Nadia", "Victor", "Leila", "Owen", "Tara"]
LAST = ["Sharma", "Carter", "Nguyen", "Okafor", "Bennett", "Rossi", "Haddad", "Kim", "Fischer", "Patel", "Morales",
        "Larsen", "Singh", "Dubois", "Walker", "Tanaka"]
TYPES = ["Full-Time"] * 6 + ["Part-Time", "Contract", "Intern"]
STATUSES = ["Active"] * 7 + ["Inactive", "On Leave", "Resigned"]


def main():
    app = create_app()
    with app.app_context():
        db = store.get_db()
        if db.execute("SELECT COUNT(*) FROM employees").fetchone()[0]:
            print("The database already contains employees; nothing was added.")
            return
        rng = random.Random(2024)
        department_ids = {}
        for name, description in DEPARTMENTS:
            existing = db.execute("SELECT id FROM departments WHERE department_name = ?", (name,)).fetchone()
            department_ids[name] = existing["id"] if existing else store.create_department(
                db, {"department_name": name, "description": description, "department_head_id": None})
        heads, total = {}, 0
        for i in range(36):
            department = DEPARTMENTS[i % len(DEPARTMENTS)][0]
            first, last = rng.choice(FIRST), rng.choice(LAST)
            joined = date.today() - timedelta(days=rng.randint(10, 1800))
            pk = store.create_employee(db, {
                "first_name": first, "last_name": last, "email": f"{first}.{last}{i}@example.com".lower(),
                "phone": f"+1 555 01{rng.randint(0, 9)} {rng.randint(1000, 9999)}",
                "gender": rng.choice(["Male", "Female", "Other", None]),
                "date_of_birth": (date.today() - timedelta(days=rng.randint(8000, 17000))).isoformat(),
                "address": f"{rng.randint(10, 99)} {rng.choice(['Park', 'Lake', 'Hill', 'Mill'])} Street, Springfield",
                "department_id": department_ids[department], "designation": rng.choice(DESIGNATIONS[department]),
                "joining_date": joined.isoformat(), "employment_type": rng.choice(TYPES),
                "employment_status": rng.choice(STATUSES), "manager_id": heads.get(department),
                "basic_salary": float(rng.randint(30, 120) * 1000)})
            heads.setdefault(department, pk)
            total += 1
        for name, pk in heads.items():
            department = store.get_department(db, department_ids[name])
            store.update_department(db, department["id"], {
                "department_name": department["department_name"], "description": department["description"],
                "department_head_id": pk})
        print(f"Added {len(DEPARTMENTS)} departments and {total} employees.")


if __name__ == "__main__":
    main()
