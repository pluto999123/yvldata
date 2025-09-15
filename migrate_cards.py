import sqlite3

DB_FILE = "database.db"

schema = """
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    bin TEXT,
    card_balance REAL,
    price REAL,
    sensitive TEXT,
    stock INTEGER,
    site TEXT,
    number TEXT,
    exp TEXT,
    cvv TEXT,
    available INTEGER DEFAULT 1,
    status TEXT DEFAULT 'available',
    balance TEXT,
    created_at TEXT
);
"""

def migrate():
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()

    # check if cards table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='cards';")
    exists = cursor.fetchone()

    if exists:
        print("✅ 'cards' table already exists. No changes made.")
    else:
        print("⚡ Creating 'cards' table...")
        cursor.executescript(schema)
        print("✅ 'cards' table created successfully!")

    conn.commit()
    conn.close()

if __name__ == "__main__":
    migrate()
