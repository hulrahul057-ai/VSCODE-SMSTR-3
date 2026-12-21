"""
Perbaiki infinite recursion di RLS kunjungan_demo.
Jalankan: python fix_rls_recursion.py
"""
import os
from dotenv import load_dotenv

load_dotenv()

db_url = os.getenv("SUPABASE_DB_URL", "")
if not db_url:
    print("ERROR: SUPABASE_DB_URL tidak ada di .env")
    exit(1)

# Policy yang bermasalah:
# kunjungan_demo_lab_technician_update memakai subquery ke lab_orders
# yang JOIN ke kunjungan_demo → infinite recursion.
# Solusi: gunakan security definer function sebagai guard, atau
# sederhanakan policy UPDATE agar tidak subquery ke lab_orders saat UPDATE.
# Cara paling aman: hapus policy update lab_technician untuk kunjungan_demo,
# karena update status kunjungan dari awaiting_lab → waiting_doctor
# sudah dihandle oleh aplikasi (Flask) yang pakai koneksi DB langsung,
# bukan via RLS policy user.

FIX_SQL = """
-- Hapus policy yang menyebabkan recursion
DROP POLICY IF EXISTS kunjungan_demo_lab_technician_update ON latihan.kunjungan_demo;

-- Ganti dengan security definer function untuk update status kunjungan
-- setelah semua lab order selesai (dipanggil oleh lab_technician)
CREATE OR REPLACE FUNCTION latihan.complete_lab_visit(p_visit_id bigint)
RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = latihan, pg_temp
AS $$
DECLARE
  actor_role text := coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '');
  pending_count integer;
BEGIN
  IF actor_role <> 'lab_technician' THEN
    RAISE EXCEPTION 'Hanya petugas laboratorium yang dapat memperbarui status kunjungan lab'
      USING errcode = '42501';
  END IF;

  -- Cek apakah masih ada order yang belum selesai
  SELECT COUNT(*) INTO pending_count
  FROM latihan.lab_orders
  WHERE kunjungan_id = p_visit_id
    AND status <> 'selesai';

  IF pending_count > 0 THEN
    RETURN false;
  END IF;

  -- Update status kunjungan dari awaiting_lab ke waiting_doctor
  UPDATE latihan.kunjungan_demo
  SET status = 'waiting_doctor'
  WHERE id_kunjungan = p_visit_id
    AND status = 'awaiting_lab';

  RETURN FOUND;
END;
$$;
REVOKE ALL ON FUNCTION latihan.complete_lab_visit(bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION latihan.complete_lab_visit(bigint) TO authenticated;

-- Policy SELECT untuk lab_technician (tidak ada recursion - hanya cek lab_orders)
DROP POLICY IF EXISTS kunjungan_demo_lab_technician_read ON latihan.kunjungan_demo;
CREATE POLICY kunjungan_demo_lab_technician_read ON latihan.kunjungan_demo
  FOR SELECT TO authenticated
  USING (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'lab_technician'
    AND latihan.visit_has_lab_order(id_kunjungan)
  );

-- Verifikasi tidak ada recursion dengan query sederhana
SELECT COUNT(*) FROM latihan.kunjungan_demo WHERE FALSE;
"""

try:
    import psycopg
    print("Connecting to Supabase...")
    con = psycopg.connect(db_url, sslmode="require", autocommit=False)
    print("Terhubung\n")

    print("Memperbaiki RLS recursion...")
    with con.transaction():
        con.execute(FIX_SQL)
    print("Berhasil\n")

    # Verifikasi
    with con.cursor() as cur:
        cur.execute(
            "SELECT policyname FROM pg_policies "
            "WHERE schemaname='latihan' AND tablename='kunjungan_demo' "
            "ORDER BY policyname"
        )
        policies = [r[0] for r in cur.fetchall()]
        print(f"Policy kunjungan_demo sekarang: {policies}")

        # Test query yang sebelumnya recursion
        cur.execute("SET ROLE authenticated")
        cur.execute(
            "SELECT set_config('request.jwt.claims', "
            "'{\"role\":\"authenticated\",\"app_metadata\":{\"role\":\"doctor\","
            "\"doctor_name\":\"dr. Test\"}}', false)"
        )
        cur.execute("SELECT COUNT(*) FROM latihan.kunjungan_demo WHERE FALSE")
        print("Query kunjungan_demo tidak recursion lagi")

    con.close()
    print("\nSelesai. Restart server dan coba login kembali.")

except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
