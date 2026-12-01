"""Load demonstration data (books, members, loans) into an empty database.

Usage:  python seed.py
Everything is inserted through the same functions the application uses, so the
inventory counts and transaction records stay consistent.
"""
import sys
from datetime import date, timedelta

import database as db

BOOKS = [
    ("9780132350884", "Clean Code", "Robert C. Martin", "Prentice Hall", "Technology", 2008, 4, "T-01"),
    ("9780201633610", "Design Patterns", "Erich Gamma et al.", "Addison-Wesley", "Technology", 1994, 2, "T-02"),
    ("9780596517748", "JavaScript: The Good Parts", "Douglas Crockford", "O'Reilly Media", "Technology", 2008, 3, "T-03"),
    ("9781491946008", "Fluent Python", "Luciano Ramalho", "O'Reilly Media", "Technology", 2015, 3, "T-04"),
    ("9780743273565", "The Great Gatsby", "F. Scott Fitzgerald", "Scribner", "Fiction", 1925, 5, "F-01"),
    ("9780451524935", "1984", "George Orwell", "Signet Classics", "Fiction", 1949, 4, "F-02"),
    ("9780061120084", "To Kill a Mockingbird", "Harper Lee", "Harper Perennial", "Fiction", 1960, 3, "F-03"),
    ("9780141439518", "Pride and Prejudice", "Jane Austen", "Penguin Classics", "Fiction", 1813, 2, "F-04"),
    ("9780553380163", "A Brief History of Time", "Stephen Hawking", "Bantam", "Science", 1988, 3, "S-01"),
    ("9780062316097", "Sapiens", "Yuval Noah Harari", "Harper", "History", 2015, 4, "H-01"),
    ("9780679783268", "Discovery of India", "Jawaharlal Nehru", "Oxford University Press", "History", 1946, 2, "H-02"),
    ("9780143424161", "Wings of Fire", "A. P. J. Abdul Kalam", "Universities Press", "Biography", 1999, 3, "B-01"),
    ("9780140449136", "The Story of My Experiments with Truth", "M. K. Gandhi", "Penguin", "Biography", 1927, 2, "B-02"),
    ("9780198526636", "Oxford Dictionary of English", "Oxford Editors", "Oxford University Press", "Reference", 2010, 1, "R-01"),
    ("9780590353427", "Harry Potter and the Sorcerer's Stone", "J. K. Rowling", "Scholastic", "Children", 1997, 5, "C-01"),
]

MEMBERS = [
    ("Aarav Sharma", "aarav.sharma@example.com", "+91 98200 11111", "Kalyan West, Maharashtra"),
    ("Priya Patil", "priya.patil@example.com", "+91 98200 22222", "Dombivli East, Maharashtra"),
    ("Rohan Deshmukh", "rohan.deshmukh@example.com", "+91 98200 33333", "Thane, Maharashtra"),
    ("Sneha Kulkarni", "sneha.kulkarni@example.com", "+91 98200 44444", "Ulhasnagar, Maharashtra"),
    ("Vikram Singh", "vikram.singh@example.com", "+91 98200 55555", "Mumbai, Maharashtra"),
    ("Meera Iyer", "meera.iyer@example.com", "+91 98200 66666", "Navi Mumbai, Maharashtra"),
    ("Karan Mehta", "karan.mehta@example.com", "+91 98200 77777", "Pune, Maharashtra"),
    ("Anita Joshi", "anita.joshi@example.com", "+91 98200 88888", "Badlapur, Maharashtra"),
]

# (book index, member index, issued N days ago, loan length in days, returned N days ago or None)
LOANS = [
    (0, 0, 40, 14, 30), (4, 1, 35, 14, 22), (5, 2, 30, 14, 12), (8, 3, 28, 14, 10),
    (1, 0, 25, 14, None),   # overdue by 11 days
    (6, 4, 20, 14, None),   # overdue by 6 days
    (2, 5, 8, 14, None), (9, 6, 5, 14, None), (11, 7, 2, 14, None), (14, 1, 1, 21, None),
]


def seed():
    conn = db.get_connection()
    try:
        if conn.execute("SELECT COUNT(*) FROM books").fetchone()[0] or \
           conn.execute("SELECT COUNT(*) FROM members").fetchone()[0]:
            print("The database already contains data; nothing was added.")
            return 1
        book_codes = [db.create_book(conn, {
            "isbn": isbn, "title": title, "author": author, "publisher": publisher,
            "category": category, "publication_year": year, "total_quantity": qty,
            "shelf_location": shelf}) for isbn, title, author, publisher, category, year, qty, shelf in BOOKS]
        member_codes = [db.create_member(conn, {
            "full_name": n, "email": e, "phone": p, "address": a}) for n, e, p, a in MEMBERS]
        today = date.today()
        for book_i, member_i, issued_ago, days, returned_ago in LOANS:
            issued = today - timedelta(days=issued_ago)
            code = db.issue_book(conn, book_codes[book_i], member_codes[member_i],
                                 issued.isoformat(), (issued + timedelta(days=days)).isoformat())
            if returned_ago is not None:
                db.return_book(conn, code, (today - timedelta(days=returned_ago)).isoformat())
        print(f"Added {len(BOOKS)} books, {len(MEMBERS)} members and {len(LOANS)} transactions.")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    db.init_db()
    sys.exit(seed())
