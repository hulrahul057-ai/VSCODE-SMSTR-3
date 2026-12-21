"""
Jalankan: python check_supabase.py
Cek koneksi Supabase dan apakah tabel lab sudah ada.
"""
import os
from dotenv import load_dotenv

load_dotenv()

db_url = os.getenv("SUPABASE_DB_URL", "")
if not db_url:
    print("ERROR: SUPABASE_DB_URL tidak ada di .env")
    exit(1)

try:
    import psycopg
    from psycopg.rows import dict_row
    print("Connecting to Supabase...")
    con = psycopg.connect(db_url, row_factory=dict_row, sslmode="require")
    con.execute("SET search_path TO latihan, public")
    con.commit()
    print("Koneksi berhasil\n")

    checks = [
        ("lab_test_catalog",  "SELECT COUNT(*) AS n FROM latihan.lab_test_catalog"),
        ("lab_orders",        "SELECT COUNT(*) AS n FROM latihan.lab_orders"),
        ("lab_specimen",      "SELECT COUNT(*) AS n FROM latihan.lab_specimen"),
        ("user_profiles role lab_technician", 
         "SELECT COUNT(*) AS n FROM latihan.user_profiles WHERE role='lab_technician'"),
        ("lab_test_catalog aktif+verified",
         "SELECT COUNT(*) AS n FROM latihan.lab_test_catalog WHERE aktif=TRUE AND loinc_verified_at IS NOT NULL"),
        ("user_profiles constraint",
         "SELECT constraint_name FROM information_schema.table_constraints "
         "WHERE table_schema='latihan' AND table_name='user_profiles' "
         "AND constraint_type='CHECK' AND constraint_name LIKE '%role%'"),
    ]

    for label, sql in checks:
        try:
            row = con.execute(sql).fetchone()
            val = row["n"] if "n" in row else list(row.values())[0]
            print(f"  {'OK' if val is not None else 'FAIL'} {label}: {val}")
        except Exception as e:
            print(f"  FAIL {label}: ERROR - {e}")

    # Check columns on lab_test_catalog
    cols = con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema='latihan' AND table_name='lab_test_catalog' "
        "ORDER BY ordinal_position"
    ).fetchall()
    print(f"\n  Kolom lab_test_catalog: {[r['column_name'] for r in cols]}")

    con.close()
    print("\nSelesai.")

except ImportError:
    print("ERROR: psycopg tidak terinstall. Jalankan: pip install psycopg[binary]")
except Exception as e:
    print(f"ERROR koneksi: {e}")
