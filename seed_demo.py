from app import create_app
from app.models import get_db


def seed_demo():
    app = create_app()
    if app.config["REMOTE_MODE"]:
        print("Seed lokal tidak dijalankan dalam mode Supabase. Jalankan db/05_supabase_dummy.sql.")
        return
    con = get_db(app.config["DATABASE"])
    con.execute("PRAGMA foreign_keys = ON")

    con.execute(
        """UPDATE obat SET harga_satuan=500 WHERE kode_obat='OB001'"""
    )
    con.execute(
        """UPDATE obat SET harga_satuan=1200 WHERE kode_obat='OB002'"""
    )
    con.execute(
        """UPDATE obat SET harga_satuan=1000 WHERE kode_obat='OB003'"""
    )
    con.execute(
        """UPDATE obat SET harga_satuan=800 WHERE kode_obat='OB004'"""
    )
    con.execute(
        """UPDATE obat SET harga_satuan=600 WHERE kode_obat='OB005'"""
    )

    con.executemany(
        """INSERT OR IGNORE INTO tenaga_kesehatan
        (id_nakes, nama, profesi, kode_poli, no_str)
        VALUES (?, ?, ?, ?, ?)""",
        [
            (1, "dr. Maya Pratiwi (Fiktif)", "Dokter", "UMU", "STR-DUMMY-001"),
            (2, "drg. Bima Putra (Fiktif)", "Dokter Gigi", "GIG", "STR-DUMMY-002"),
            (3, "dr. Nia Kusuma (Fiktif)", "Dokter", "KIA", "STR-DUMMY-003"),
            (4, "Ayu Lestari, S.Gz. (Fiktif)", "Nutrisionis", "GZI", "STR-DUMMY-004"),
            (5, "Petugas Pendaftaran (Fiktif)", "Perawat", "UMU", "STR-DUMMY-005"),
        ],
    )
    con.executemany(
        """INSERT OR IGNORE INTO jadwal_praktik
        (id_nakes, kode_poli, hari, jam_mulai, jam_selesai)
        VALUES (?, ?, ?, '08:00', '16:00')""",
        [
            (1, "UMU", "Senin"),
            (1, "UMU", "Selasa"),
            (1, "UMU", "Rabu"),
            (1, "UMU", "Kamis"),
            (1, "UMU", "Jumat"),
            (2, "GIG", "Senin"),
            (2, "GIG", "Rabu"),
            (2, "GIG", "Jumat"),
            (3, "KIA", "Selasa"),
            (3, "KIA", "Kamis"),
            (4, "GZI", "Senin"),
            (4, "GZI", "Rabu"),
            (4, "GZI", "Jumat"),
        ],
    )

    con.executemany(
        """INSERT OR IGNORE INTO pasien
        (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, no_bpjs, alamat)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            ("RM0000001", "9999010101800001", "Ahmad Fauzi (fiktif)", "1980-01-01", "LAKI-LAKI", "BPJS", "9999000000001", "Alamat sintetis"),
            ("RM0000002", "9999010101850002", "Siti Aminah (fiktif)", "1985-03-12", "PEREMPUAN", "BPJS", "9999000000002", "Alamat sintetis"),
            ("RM0000003", "9999010101900003", "Budi Santoso (fiktif)", "1990-07-21", "LAKI-LAKI", "UMUM", None, "Alamat sintetis"),
        ],
    )
    con.executemany(
        """INSERT INTO kunjungan
        (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
        SELECT p.id, ?, ?, ?, ?, ?, 'planned'
        FROM pasien p
        WHERE p.no_rm=?
          AND NOT EXISTS (
            SELECT 1 FROM kunjungan k
            WHERE k.pasien_id=p.id AND k.kode_poli=? AND k.tanggal=?
          )""",
        [
            ("UMU", "2026-12-07", "Kontrol tekanan darah", "dr. Maya Pratiwi (Fiktif)", 1, "RM0000001", "UMU", "2026-12-07"),
            ("KIA", "2026-12-07", "Konsultasi", "dr. Nia Kusuma (Fiktif)", 3, "RM0000002", "KIA", "2026-12-07"),
            ("GIG", "2026-12-07", "Keluhan gigi", "drg. Bima Putra (Fiktif)", 2, "RM0000003", "GIG", "2026-12-07"),
        ],
    )
    con.commit()
    con.close()
    print("Data sintetis SiRaJa-RME berhasil dipastikan tersedia.")


if __name__ == "__main__":
    seed_demo()
