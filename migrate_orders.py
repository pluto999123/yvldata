import sqlite3

DB_PATH = "yvl.db"  # adjust if your database file is named differently

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()

# Add created_at column if it doesn't exist
try:
    cursor.execute("ALTER TABLE orders ADD COLUMN created_at TEXT")
    print("✅ Added created_at column to orders")
except Exception as e:
    print("ℹ️ Skipped:", e)

conn.commit()
conn.close()
