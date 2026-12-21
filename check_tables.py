import os, tempfile, sqlite3, traceback
from app import create_app

fd, path = tempfile.mkstemp()
os.close(fd)
app = create_app({'TESTING': True, 'DATABASE': path, 'REMOTE_MODE': False})

con = sqlite3.connect(path)
tables = sorted([r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()])
print("Tables:", tables)

# Check lab_test_catalog columns
try:
    cols = [r[1] for r in con.execute("PRAGMA table_info(lab_test_catalog)").fetchall()]
    print("lab_test_catalog columns:", cols)
except Exception as e:
    print("lab_test_catalog ERROR:", e)

# Check lab_orders columns
try:
    cols = [r[1] for r in con.execute("PRAGMA table_info(lab_orders)").fetchall()]
    print("lab_orders columns:", cols)
except Exception as e:
    print("lab_orders ERROR:", e)

con.close()
os.unlink(path)
