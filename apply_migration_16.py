"""
Terapkan migrasi 16 langsung ke Supabase via koneksi DB.
Jalankan: python apply_migration_16.py
"""
import os
from dotenv import load_dotenv

load_dotenv()

db_url = os.getenv("SUPABASE_DB_URL", "")
if not db_url:
    print("ERROR: SUPABASE_DB_URL tidak ada di .env")
    exit(1)

migration_file = os.path.join(
    os.path.dirname(__file__), "db", "16_doctor_lab_dashboard_fix.sql"
)

try:
    import psycopg
    print("Connecting to Supabase...")
    # Gunakan superuser connection (db url langsung tanpa SET ROLE)
    con = psycopg.connect(db_url, sslmode="require", autocommit=False)
    print("Terhubung\n")

    with open(migration_file, encoding="utf-8") as f:
        sql = f.read()

    print(f"Menerapkan {migration_file}...")
    # Jalankan sebagai satu transaksi
    with con.transaction():
        con.execute(sql)
    print("Migrasi berhasil diterapkan\n")

    # Verifikasi
    print("Verifikasi:")
    with con.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='latihan' AND table_name='lab_test_catalog' "
            "ORDER BY ordinal_position"
        )
        cols = [r[0] for r in cur.fetchall()]
        print(f"  lab_test_catalog kolom: {cols}")

        cur.execute(
            "SELECT constraint_name FROM information_schema.table_constraints "
            "WHERE table_schema='latihan' AND table_name='user_profiles' "
            "AND constraint_type='CHECK' AND constraint_name LIKE '%role%'"
        )
        constraint = cur.fetchone()
        print(f"  user_profiles role constraint: {constraint[0] if constraint else 'TIDAK ADA'}")

        cur.execute("SELECT COUNT(*) FROM latihan.lab_test_catalog")
        n = cur.fetchone()[0]
        print(f"  lab_test_catalog rows: {n}")

    con.close()
    print("\nSelesai. Supabase siap digunakan.")

except ImportError:
    print("ERROR: psycopg tidak terinstall. Jalankan: pip install psycopg[binary]")
except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
