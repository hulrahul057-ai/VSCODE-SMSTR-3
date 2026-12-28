from contextlib import contextmanager
import json
import sqlite3
import threading
import weakref

from flask import current_app, g


_POOL_CLAIMS_LOCK = threading.Lock()
_POOL_CONNECTION_CLAIMS = weakref.WeakKeyDictionary()


def _get_cached_claims(connection):
    with _POOL_CLAIMS_LOCK:
        return _POOL_CONNECTION_CLAIMS.get(connection)


def _set_cached_claims(connection, claims_json):
    with _POOL_CLAIMS_LOCK:
        try:
            _POOL_CONNECTION_CLAIMS[connection] = claims_json
        except TypeError:
            pass


def _clear_cached_claims(connection):
    with _POOL_CLAIMS_LOCK:
        try:
            _POOL_CONNECTION_CLAIMS.pop(connection, None)
        except TypeError:
            pass


class PostgresConnection:
    def __init__(self, connection, pool=None):
        self.connection = connection
        self.pool = pool
        self.closed = False

    def execute(self, query, parameters=()):
        return self.connection.execute(query.replace("?", "%s"), parameters)

    def executemany(self, query, parameters):
        return self.connection.cursor().executemany(query.replace("?", "%s"), parameters)

    @contextmanager
    def pipeline(self):
        pipeline_method = getattr(self.connection, "pipeline", None)
        if callable(pipeline_method):
            with pipeline_method():
                yield
        else:
            yield

    def commit(self):
        self.connection.commit()

    def rollback(self):
        _clear_cached_claims(self.connection)
        self.connection.rollback()

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.pool:
            if hasattr(self.connection, "autocommit") and self.connection.autocommit:
                self.connection.autocommit = False
            self.pool.putconn(self.connection)
        else:
            self.connection.close()


@contextmanager
def db_pipeline(con):
    pipeline_method = getattr(con, "pipeline", None)
    if callable(pipeline_method):
        with pipeline_method():
            yield
    else:
        yield


def open_scoped_db(database, claims=None, autocommit=False):
    previous = getattr(g, "_db_autocommit", False)
    g._db_autocommit = autocommit
    try:
        return get_db(database, claims)
    finally:
        g._db_autocommit = previous


def configure_postgres_connection(connection, claims=None):
    claims_json = json.dumps(claims or {})
    connection.execute("SET ROLE authenticated")
    connection.execute("SET search_path TO latihan, public")
    connection.execute(
        "SELECT set_config('request.jwt.claims', %s, false)",
        (claims_json,),
    )
    connection.commit()
    _set_cached_claims(connection, claims_json)


def get_db(database, claims=None, autocommit=None):
    if database.startswith(("postgres://", "postgresql://")):
        if not claims:
            raise RuntimeError("Klaim autentikasi Supabase diperlukan untuk akses database.")
        import psycopg
        from psycopg.rows import dict_row

        if autocommit is None:
            try:
                autocommit = bool(getattr(g, "_db_autocommit", False))
            except RuntimeError:
                autocommit = False

        try:
            pool = current_app.extensions.get("postgres_pool")
        except RuntimeError:
            pool = None
        if pool:
            pool_lock = current_app.extensions["postgres_pool_lock"]
            with pool_lock:
                if pool.closed:
                    pool.open(wait=False)
            connection = pool.getconn(timeout=10)
            claims_json = json.dumps(claims)
            try:
                if autocommit and hasattr(connection, "autocommit"):
                    connection.autocommit = True
                if _get_cached_claims(connection) != claims_json:
                    connection.execute(
                        "SELECT set_config('request.jwt.claims', %s, false)",
                        (claims_json,),
                    )
                    if not (autocommit and hasattr(connection, "autocommit") and connection.autocommit):
                        connection.commit()
                    _set_cached_claims(connection, claims_json)
            except Exception:
                _clear_cached_claims(connection)
                if hasattr(connection, "autocommit") and connection.autocommit:
                    connection.autocommit = False
                pool.putconn(connection)
                raise
            return PostgresConnection(connection, pool)

        connection_kwargs = {
            "row_factory": dict_row,
            "sslmode": "require",
        }
        try:
            hostaddr = current_app.config.get("POSTGRES_HOSTADDR")
        except RuntimeError:
            hostaddr = None
        if hostaddr:
            connection_kwargs["hostaddr"] = hostaddr
        connection = psycopg.connect(database, **connection_kwargs)
        try:
            configure_postgres_connection(connection, claims)
            if autocommit and hasattr(connection, "autocommit"):
                connection.autocommit = True
        except Exception:
            connection.close()
            raise
        return PostgresConnection(connection)

    con = sqlite3.connect(database)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def store_fhir_resource(con, resource_type, resource):
    content = json.dumps(resource, ensure_ascii=False)
    if isinstance(con, PostgresConnection):
        con.execute(
            "INSERT INTO fhir_mentah (jenis_resource, isi) VALUES (?, ?::jsonb)",
            (resource_type, content),
        )
    else:
        con.execute(
            "INSERT INTO fhir_mentah (jenis_resource, isi) VALUES (?, ?)",
            (resource_type, content),
        )


def upsert_fhir_resource(con, resource_type, resource):
    content = json.dumps(resource, ensure_ascii=False)
    if isinstance(con, PostgresConnection):
        updated = con.execute(
            """UPDATE fhir_mentah SET isi=?::jsonb
               WHERE jenis_resource=? AND isi->>'id'=?""",
            (content, resource_type, resource["id"]),
        )
    else:
        updated = con.execute(
            """UPDATE fhir_mentah SET isi=?
               WHERE jenis_resource=? AND json_extract(isi, '$.id')=?""",
            (content, resource_type, resource["id"]),
        )
    if updated.rowcount == 0:
        store_fhir_resource(con, resource_type, resource)


def next_patient_identity(con):
    if isinstance(con, PostgresConnection):
        con.execute(
            "SELECT pg_advisory_xact_lock(hashtext('siraja.patient.no_rm'))"
        )
        patient_row = con.execute(
            """SELECT nextval(pg_get_serial_sequence('latihan.pasien', 'id'))
                      AS next_id"""
        ).fetchone()
        patient_id = int(patient_row["next_id"])
        rm_row = con.execute(
            """SELECT COALESCE(MAX(SUBSTRING(no_rm FROM 3)::bigint), 8) AS last_rm
               FROM pasien WHERE no_rm ~ '^RM[0-9]{7}$'"""
        ).fetchone()
        rm_number = max(9, int(rm_row["last_rm"]) + 1)
    else:
        con.execute("BEGIN IMMEDIATE")
        patient_row = con.execute(
            """SELECT MAX(
                         COALESCE((SELECT seq FROM sqlite_sequence
                                   WHERE name='pasien'), 0),
                         COALESCE((SELECT MAX(id) FROM pasien), 0)
                     ) + 1 AS next_id"""
        ).fetchone()
        patient_id = int(patient_row["next_id"])
        last_rm = con.execute(
            """SELECT no_rm FROM pasien
               WHERE no_rm GLOB 'RM[0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
               ORDER BY no_rm DESC
               LIMIT 1"""
        ).fetchone()
        rm_number = max(9, int(last_rm["no_rm"][2:]) + 1 if last_rm else 9)

    while True:
        no_rm = f"RM{rm_number:07d}"
        exists = con.execute(
            "SELECT 1 FROM pasien WHERE no_rm=?", (no_rm,)
        ).fetchone()
        if not exists:
            return patient_id, no_rm
        rm_number += 1


def init_db(database):
    if database.startswith(("postgres://", "postgresql://")):
        raise RuntimeError("Jalankan db/supabase_schema.sql untuk menyiapkan skema Supabase.")

    con = get_db(database)
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS pasien (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            no_rm TEXT NOT NULL UNIQUE,
            nik TEXT NOT NULL UNIQUE,
            nama TEXT NOT NULL,
            tempat_lahir TEXT NOT NULL DEFAULT '',
            tanggal_lahir TEXT NOT NULL,
            jenis_kelamin TEXT NOT NULL,
            cara_bayar TEXT NOT NULL,
            no_bpjs TEXT,
            alamat TEXT NOT NULL,
            no_telepon TEXT NOT NULL DEFAULT '',
            allergy_type TEXT NOT NULL DEFAULT 'unknown'
                CHECK (allergy_type IN ('drug', 'food', 'other', 'none', 'unknown')),
            allergy_details TEXT NOT NULL DEFAULT '',
            disease_history_status TEXT NOT NULL DEFAULT 'unknown'
                CHECK (disease_history_status IN ('yes', 'no', 'unknown')),
            disease_history_name TEXT NOT NULL DEFAULT '',
            disease_history_details TEXT NOT NULL DEFAULT '',
            CHECK (
                (allergy_type IN ('drug', 'food', 'other')
                    AND length(trim(allergy_details)) > 0)
                OR (allergy_type IN ('none', 'unknown')
                    AND length(trim(allergy_details)) = 0)
            ),
            CHECK (
                (disease_history_status = 'yes'
                    AND length(trim(disease_history_name)) > 0
                    AND length(trim(disease_history_details)) > 0)
                OR (disease_history_status IN ('no', 'unknown')
                    AND length(trim(disease_history_name)) = 0
                    AND length(trim(disease_history_details)) = 0)
            )
        );
        CREATE TABLE IF NOT EXISTS patient_external_identifier (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id INTEGER NOT NULL REFERENCES pasien(id) ON DELETE CASCADE,
            system TEXT NOT NULL,
            value TEXT NOT NULL,
            UNIQUE (system, value)
        );
        CREATE TABLE IF NOT EXISTS kunjungan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pasien_id INTEGER NOT NULL,
            kode_poli TEXT NOT NULL,
            tanggal TEXT NOT NULL,
            keluhan TEXT,
            doctor_name TEXT NOT NULL DEFAULT '',
            id_nakes INTEGER,
            nomor_antrean INTEGER,
            id_jadwal INTEGER,
            status TEXT NOT NULL DEFAULT 'planned',
            FOREIGN KEY (pasien_id) REFERENCES pasien(id)
        );
        CREATE TABLE IF NOT EXISTS pemeriksaan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kunjungan_id INTEGER NOT NULL UNIQUE,
            subjektif TEXT,
            objektif TEXT,
            assessment TEXT,
            plan TEXT,
            tanggal TEXT NOT NULL,
            tindakan TEXT NOT NULL DEFAULT '',
            dicatat_oleh TEXT NOT NULL DEFAULT '',
            dicatat_pada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (kunjungan_id) REFERENCES kunjungan(id)
        );
        CREATE TABLE IF NOT EXISTS diagnosis (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kunjungan_id INTEGER NOT NULL,
            kode_icd TEXT NOT NULL,
            nama_diagnosis TEXT NOT NULL,
            jenis TEXT NOT NULL DEFAULT 'primer',
            FOREIGN KEY (kunjungan_id) REFERENCES kunjungan(id)
        );
        CREATE TABLE IF NOT EXISTS pemeriksaan_observation (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kunjungan_id INTEGER NOT NULL,
            loinc_code TEXT NOT NULL,
            nama_pemeriksaan TEXT NOT NULL,
            nilai TEXT NOT NULL,
            satuan TEXT NOT NULL,
            FOREIGN KEY (kunjungan_id) REFERENCES kunjungan(id)
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pengguna TEXT NOT NULL,
            aksi TEXT NOT NULL,
            tabel_tujuan TEXT NOT NULL,
            nilai_lama TEXT,
            nilai_baru TEXT,
            waktu TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS obat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kode_obat TEXT NOT NULL UNIQUE,
            nama_obat TEXT NOT NULL,
            kekuatan TEXT NOT NULL,
            satuan TEXT NOT NULL,
            stok INTEGER NOT NULL DEFAULT 0 CHECK (stok >= 0),
            harga_satuan REAL NOT NULL DEFAULT 0 CHECK (harga_satuan >= 0)
        );
        CREATE TABLE IF NOT EXISTS resep (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nomor_resep TEXT NOT NULL UNIQUE,
            kunjungan_id INTEGER NOT NULL,
            tanggal TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'dikirim',
            dibuat_oleh TEXT NOT NULL DEFAULT '',
            dibuat_pada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (kunjungan_id) REFERENCES kunjungan(id)
        );
        CREATE TABLE IF NOT EXISTS detail_resep (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resep_id INTEGER NOT NULL,
            kode_obat TEXT NOT NULL,
            jumlah INTEGER NOT NULL CHECK (jumlah > 0),
            dosis TEXT NOT NULL DEFAULT '1',
            frekuensi INTEGER NOT NULL DEFAULT 3,
            aturan_pakai TEXT NOT NULL,
            FOREIGN KEY (resep_id) REFERENCES resep(id),
            FOREIGN KEY (kode_obat) REFERENCES obat(kode_obat)
        );
        CREATE TABLE IF NOT EXISTS tagihan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resep_id INTEGER NOT NULL UNIQUE,
            jumlah_tagihan REAL NOT NULL DEFAULT 0 CHECK (jumlah_tagihan >= 0),
            jumlah_bayar REAL NOT NULL DEFAULT 0 CHECK (jumlah_bayar >= 0),
            status TEXT NOT NULL DEFAULT 'belum_bayar'
                CHECK (status IN ('belum_bayar', 'lunas')),
            metode_pembayaran TEXT,
            waktu_bayar TEXT,
            FOREIGN KEY (resep_id) REFERENCES resep(id)
        );
        CREATE TABLE IF NOT EXISTS tarif_tindakan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kode_tindakan TEXT NOT NULL UNIQUE,
            nama_tindakan TEXT NOT NULL UNIQUE,
            tarif REAL CHECK (tarif IS NULL OR tarif >= 0),
            aktif INTEGER NOT NULL DEFAULT 1 CHECK (aktif IN (0, 1))
        );
        CREATE TABLE IF NOT EXISTS billing_invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kunjungan_id INTEGER NOT NULL UNIQUE REFERENCES kunjungan(id),
            total_tagihan REAL NOT NULL DEFAULT 0 CHECK (total_tagihan >= 0),
            total_bayar REAL NOT NULL DEFAULT 0 CHECK (total_bayar >= 0),
            status TEXT NOT NULL DEFAULT 'belum_bayar'
                CHECK (status IN ('belum_bayar', 'lunas')),
            metode_pembayaran TEXT,
            waktu_bayar TEXT,
            dibuat_pada TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS billing_invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL REFERENCES billing_invoices(id)
                ON DELETE CASCADE,
            jenis TEXT NOT NULL CHECK (jenis IN ('obat', 'laboratorium', 'tindakan')),
            sumber_id TEXT NOT NULL,
            deskripsi TEXT NOT NULL,
            jumlah REAL NOT NULL CHECK (jumlah > 0),
            harga_satuan REAL CHECK (harga_satuan IS NULL OR harga_satuan >= 0),
            subtotal REAL CHECK (subtotal IS NULL OR subtotal >= 0),
            UNIQUE (invoice_id, jenis, sumber_id)
        );
        CREATE TABLE IF NOT EXISTS billing_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            invoice_id INTEGER NOT NULL REFERENCES billing_invoices(id),
            jumlah REAL NOT NULL CHECK (jumlah > 0),
            metode TEXT NOT NULL,
            diterima_oleh TEXT NOT NULL DEFAULT '',
            diterima_pada TEXT NOT NULL,
            legacy_tagihan_id INTEGER UNIQUE REFERENCES tagihan(id)
        );
        CREATE TABLE IF NOT EXISTS clinic_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS lab_test_catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            loinc_code TEXT NOT NULL UNIQUE,
            loinc_source TEXT NOT NULL,
            nama_pemeriksaan TEXT NOT NULL,
            spesimen TEXT NOT NULL,
            metode TEXT NOT NULL,
            satuan TEXT NOT NULL DEFAULT '',
            nilai_rujukan TEXT NOT NULL DEFAULT '',
            tarif REAL CHECK (tarif IS NULL OR tarif >= 0),
            aktif INTEGER NOT NULL DEFAULT 1 CHECK (aktif IN (0, 1))
        );
        CREATE TABLE IF NOT EXISTS lab_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kunjungan_id INTEGER NOT NULL REFERENCES kunjungan(id),
            test_id INTEGER NOT NULL REFERENCES lab_test_catalog(id),
            requested_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'menunggu'
                CHECK (status IN ('menunggu', 'diproses', 'selesai')),
            requested_at TEXT NOT NULL,
            result_numeric REAL,
            result_text TEXT,
            unit TEXT NOT NULL DEFAULT '',
            reference_range TEXT NOT NULL DEFAULT '',
            performed_by TEXT NOT NULL DEFAULT '',
            performed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS lab_specimen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL UNIQUE REFERENCES lab_orders(id)
                ON DELETE CASCADE,
            specimen_type TEXT NOT NULL,
            identifier TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'belum_diambil',
            collected_at TEXT,
            collected_by TEXT
        );
        CREATE TABLE IF NOT EXISTS tenaga_kesehatan (
            id_nakes INTEGER PRIMARY KEY,
            nama TEXT NOT NULL,
            profesi TEXT NOT NULL,
            kode_poli TEXT,
            no_str TEXT UNIQUE,
            kode_dokter TEXT UNIQUE,
            FOREIGN KEY (kode_poli) REFERENCES poli(kode_poli)
        );
        CREATE TABLE IF NOT EXISTS jadwal_praktik (
            id_jadwal INTEGER PRIMARY KEY AUTOINCREMENT,
            id_nakes INTEGER NOT NULL,
            kode_poli TEXT NOT NULL,
            hari TEXT NOT NULL,
            jam_mulai TEXT NOT NULL,
            jam_selesai TEXT NOT NULL,
            FOREIGN KEY (id_nakes) REFERENCES tenaga_kesehatan(id_nakes),
            FOREIGN KEY (kode_poli) REFERENCES poli(kode_poli)
        );
        CREATE TABLE IF NOT EXISTS skrining_demo (
            no_rm TEXT NOT NULL,
            tgl_ukur TEXT NOT NULL,
            sistolik INTEGER NOT NULL,
            diastolik INTEGER NOT NULL,
            suhu REAL,
            berat_kg REAL,
            tinggi_cm INTEGER,
            merokok INTEGER,
            id_petugas INTEGER NOT NULL,
            FOREIGN KEY (id_petugas) REFERENCES tenaga_kesehatan(id_nakes)
        );
        CREATE TABLE IF NOT EXISTS fhir_mentah (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            jenis_resource TEXT NOT NULL,
            isi TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS trg_audit_pemeriksaan_update
        AFTER UPDATE ON pemeriksaan
        FOR EACH ROW
        BEGIN
            INSERT INTO audit_log
              (pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu)
            VALUES
              ('aplikasi', 'UPDATE', 'pemeriksaan',
               OLD.subjektif || '|' || OLD.assessment || '|' || OLD.plan,
               NEW.subjektif || '|' || NEW.assessment || '|' || NEW.plan,
               datetime('now'));
        END;
        """
    )
    examination_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(pemeriksaan)").fetchall()
    }
    if "tindakan" not in examination_columns:
        con.execute("ALTER TABLE pemeriksaan ADD COLUMN tindakan TEXT NOT NULL DEFAULT ''")
    if "dicatat_oleh" not in examination_columns:
        con.execute("ALTER TABLE pemeriksaan ADD COLUMN dicatat_oleh TEXT NOT NULL DEFAULT ''")
    if "dicatat_pada" not in examination_columns:
        con.execute("ALTER TABLE pemeriksaan ADD COLUMN dicatat_pada TEXT")
        con.execute(
            "UPDATE pemeriksaan SET dicatat_pada=CURRENT_TIMESTAMP WHERE dicatat_pada IS NULL"
        )
    prescription_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(resep)").fetchall()
    }
    if "dibuat_oleh" not in prescription_columns:
        con.execute("ALTER TABLE resep ADD COLUMN dibuat_oleh TEXT NOT NULL DEFAULT ''")
    if "dibuat_pada" not in prescription_columns:
        con.execute("ALTER TABLE resep ADD COLUMN dibuat_pada TEXT")
        con.execute(
            "UPDATE resep SET dibuat_pada=CURRENT_TIMESTAMP WHERE dibuat_pada IS NULL"
        )
    prescription_detail_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(detail_resep)").fetchall()
    }
    if "dosis" not in prescription_detail_columns:
        con.execute("ALTER TABLE detail_resep ADD COLUMN dosis TEXT NOT NULL DEFAULT '1'")
    if "frekuensi" not in prescription_detail_columns:
        con.execute(
            "ALTER TABLE detail_resep ADD COLUMN frekuensi INTEGER NOT NULL DEFAULT 3"
        )
    obat_columns = {row["name"] for row in con.execute("PRAGMA table_info(obat)").fetchall()}
    if "harga_satuan" not in obat_columns:
        con.execute("ALTER TABLE obat ADD COLUMN harga_satuan REAL NOT NULL DEFAULT 0")
    con.commit()
    con.execute(
        """CREATE TABLE IF NOT EXISTS poli (
            kode_poli TEXT PRIMARY KEY,
            nama_poli TEXT NOT NULL UNIQUE,
            kuota_harian INTEGER NOT NULL DEFAULT 30 CHECK (kuota_harian > 0)
        )"""
    )
    con.executemany(
        "INSERT OR IGNORE INTO poli (kode_poli, nama_poli, kuota_harian) VALUES (?, ?, ?)",
        [
            ("UMU", "Poli Umum", 40),
            ("GIG", "Poli Gigi", 15),
            ("KIA", "Poli KIA", 20),
            ("LAN", "Poli Lansia", 20),
            ("GZI", "Poli Gizi", 10),
        ],
    )
    staff_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(tenaga_kesehatan)").fetchall()
    }
    if "kode_dokter" not in staff_columns:
        con.execute("ALTER TABLE tenaga_kesehatan ADD COLUMN kode_dokter TEXT")
    con.executemany(
        "UPDATE tenaga_kesehatan SET kode_dokter=? WHERE id_nakes=?",
        [
            ("DR-UMU-001", 1),
            ("DR-GIG-001", 2),
            ("DR-KIA-001", 3),
        ],
    )
    con.execute(
        """INSERT OR IGNORE INTO obat
        (kode_obat, nama_obat, kekuatan, satuan, stok)
        VALUES
        ('OB001','Parasetamol','500 mg','tablet',500),
        ('OB002','Amoksisilin','500 mg','kapsul',300),
        ('OB003','Amlodipin','5 mg','tablet',200),
        ('OB004','Metformin','500 mg','tablet',250),
        ('OB005','Oralit','200 ml','sachet',100),
        ('OB006','Antasida','10 ml','tablet',150)"""
    )
    con.executemany(
        """INSERT OR IGNORE INTO lab_test_catalog
           (loinc_code, loinc_source, nama_pemeriksaan, spesimen, metode,
            satuan, nilai_rujukan, tarif)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            ("718-7", "https://loinc.org/718-7", "Hemoglobin [Mass/volume] in Blood", "Darah utuh", "Hematology analyzer", "g/dL", "12.0-16.0 g/dL", 25000),
            ("789-8", "https://loinc.org/789-8", "Erythrocytes [#/volume] in Blood", "Darah utuh", "Hematology analyzer", "10^6/uL", "4.0-5.5 10^6/uL", 25000),
            ("787-2", "https://loinc.org/787-2", "Leukocytes [#/volume] in Blood", "Darah utuh", "Hematology analyzer", "10^3/uL", "4.0-11.0 10^3/uL", 25000),
            ("4544-3", "https://loinc.org/4544-3", "Hematocrit [Volume Fraction] of Blood", "Darah utuh", "Hematology analyzer", "%", "36-46%", 25000),
            ("2160-0", "https://loinc.org/2160-0", "Creatinine [Mass/volume] in Serum or Plasma", "Serum", "Spectrophotometry", "mg/dL", "0.7-1.3 mg/dL", 25000),
            ("2345-7", "https://loinc.org/2345-7", "Glucose [Mass/volume] in Serum or Plasma", "Serum", "Spectrophotometry", "mg/dL", "70-99 mg/dL", 25000),
            ("2093-3", "https://loinc.org/2093-3", "Cholesterol [Mass/volume] in Serum or Plasma", "Serum", "Spectrophotometry", "mg/dL", "<200 mg/dL", 25000),
            ("2571-8", "https://loinc.org/2571-8", "Triglyceride [Mass/volume] in Serum or Plasma", "Serum", "Spectrophotometry", "mg/dL", "<150 mg/dL", 25000),
            ("94500-6", "https://loinc.org/94500-6", "SARS-CoV-2 RNA [Presence] in Respiratory specimen by NAA with probe detection", "Respiratory specimen", "NAA with probe detection", "Qualitative", "Negative", 25000),
            ("5778-6", "https://loinc.org/5778-6", "Color of Urine", "Urine", "Dipstick and microscopy", "Qualitative", "Negative", 25000),
        ],
    )
    con.executemany(
        """INSERT OR IGNORE INTO tarif_tindakan
           (kode_tindakan, nama_tindakan, tarif)
           VALUES (?, ?, ?)""",
        [
            ("89.31", "Pemeriksaan gigi", 50000),
            ("96.54", "Scaling dan polishing", 150000),
            ("23.2", "Penambalan gigi", 250000),
            ("23.70", "Perawatan saluran akar", 600000),
            ("23.01", "Pencabutan gigi sulung", 100000),
            ("23.09", "Pencabutan gigi lainnya", 150000),
            ("23.19", "Pencabutan gigi secara bedah", 400000),
            ("UMU-KONSUL", "Konsultasi dokter umum", 75000),
            ("KIA-KONSUL", "Konsultasi pelayanan KIA", 75000),
            ("GZI-KONSUL", "Konsultasi pelayanan gizi", 75000),
        ],
    )
    columns = {row["name"] for row in con.execute("PRAGMA table_info(pasien)").fetchall()}
    if "no_bpjs" not in columns:
        con.execute("ALTER TABLE pasien ADD COLUMN no_bpjs TEXT")
    patient_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(pasien)").fetchall()
    }
    patient_migrations = {
        "tempat_lahir": "TEXT NOT NULL DEFAULT ''",
        "no_telepon": "TEXT NOT NULL DEFAULT ''",
        "allergy_type": (
            "TEXT NOT NULL DEFAULT 'unknown' "
            "CHECK (allergy_type IN ('drug', 'food', 'other', 'none', 'unknown'))"
        ),
        "allergy_details": "TEXT NOT NULL DEFAULT ''",
        "disease_history_status": (
            "TEXT NOT NULL DEFAULT 'unknown' "
            "CHECK (disease_history_status IN ('yes', 'no', 'unknown'))"
        ),
        "disease_history_name": "TEXT NOT NULL DEFAULT ''",
        "disease_history_details": "TEXT NOT NULL DEFAULT ''",
    }
    for column, definition in patient_migrations.items():
        if column not in patient_columns:
            con.execute(f"ALTER TABLE pasien ADD COLUMN {column} {definition}")
    lab_catalog_columns = {
        row["name"] for row in con.execute(
            "PRAGMA table_info(lab_test_catalog)"
        ).fetchall()
    }
    if "tarif" not in lab_catalog_columns:
        con.execute(
            "ALTER TABLE lab_test_catalog ADD COLUMN tarif REAL "
            "CHECK (tarif IS NULL OR tarif >= 0)"
        )
    visit_columns = {row["name"] for row in con.execute("PRAGMA table_info(kunjungan)").fetchall()}
    if "doctor_name" not in visit_columns:
        con.execute("ALTER TABLE kunjungan ADD COLUMN doctor_name TEXT NOT NULL DEFAULT ''")
    if "id_nakes" not in visit_columns:
        con.execute("ALTER TABLE kunjungan ADD COLUMN id_nakes INTEGER")
    if "nomor_antrean" not in visit_columns:
        con.execute("ALTER TABLE kunjungan ADD COLUMN nomor_antrean INTEGER")
    if "id_jadwal" not in visit_columns:
        con.execute("ALTER TABLE kunjungan ADD COLUMN id_jadwal INTEGER")

    schedule_columns = {
        row["name"] for row in con.execute("PRAGMA table_info(jadwal_praktik)").fetchall()
    }
    schedule_migrations = {
        "jenis_dokter": "TEXT NOT NULL DEFAULT 'Dokter Umum'",
        "durasi_pelayanan": "INTEGER NOT NULL DEFAULT 15",
        "kuota_pasien": "INTEGER NOT NULL DEFAULT 40",
        "status": "TEXT NOT NULL DEFAULT 'Aktif'",
        "keterangan": "TEXT NOT NULL DEFAULT ''",
        "ruang_praktik": "TEXT NOT NULL DEFAULT ''",
        "updated_at": "TEXT",
    }
    for column, definition in schedule_migrations.items():
        if column not in schedule_columns:
            con.execute(
                f"ALTER TABLE jadwal_praktik ADD COLUMN {column} {definition}"
            )
    con.execute(
        """CREATE TABLE IF NOT EXISTS jadwal_perubahan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            id_jadwal INTEGER NOT NULL,
            tanggal TEXT NOT NULL,
            jenis TEXT NOT NULL DEFAULT 'Libur',
            jam_mulai TEXT,
            jam_selesai TEXT,
            keterangan TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (id_jadwal) REFERENCES jadwal_praktik(id_jadwal)
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS riwayat_jadwal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            id_jadwal INTEGER,
            aksi TEXT NOT NULL,
            nilai_lama TEXT,
            nilai_baru TEXT,
            dilakukan_oleh TEXT NOT NULL DEFAULT 'Admin',
            waktu TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    existing_queue_numbers = {
        (row["tanggal"], row["kode_poli"]): row["nomor_antrean"]
        for row in con.execute(
            """SELECT tanggal, kode_poli, MAX(nomor_antrean) AS nomor_antrean
               FROM kunjungan
               WHERE nomor_antrean IS NOT NULL
               GROUP BY tanggal, kode_poli"""
        ).fetchall()
    }
    missing_queue_numbers = con.execute(
        """SELECT id, tanggal, kode_poli FROM kunjungan
           WHERE nomor_antrean IS NULL
           ORDER BY tanggal, kode_poli, id"""
    ).fetchall()
    for visit in missing_queue_numbers:
        scope = (visit["tanggal"], visit["kode_poli"])
        queue_number = existing_queue_numbers.get(scope, 0) + 1
        existing_queue_numbers[scope] = queue_number
        con.execute(
            "UPDATE kunjungan SET nomor_antrean=? WHERE id=?",
            (queue_number, visit["id"]),
        )
    con.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS kunjungan_queue_scope_unique
           ON kunjungan (tanggal, kode_poli, nomor_antrean)"""
    )
    con.executemany(
        """INSERT OR IGNORE INTO tenaga_kesehatan
        (id_nakes, nama, profesi, kode_poli, no_str, kode_dokter)
        VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (1, "dr. Maya Pratiwi (Fiktif)", "Dokter", "UMU", "STR-FIKTIF-001", "DR-UMU-001"),
            (2, "drg. Bima Putra (Fiktif)", "Dokter Gigi", "GIG", "STR-FIKTIF-002", "DR-GIG-001"),
            (3, "dr. Nia Kusuma (Fiktif)", "Dokter", "KIA", "STR-FIKTIF-003", "DR-KIA-001"),
        ],
    )
    practice_days = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
    con.executemany(
        """INSERT OR IGNORE INTO jadwal_praktik
        (id_nakes, kode_poli, hari, jam_mulai, jam_selesai)
        VALUES (?, ?, ?, '08:00', '12:00')""",
        [
            (staff_id, clinic_code, day)
            for staff_id, clinic_code in ((1, "UMU"), (2, "GIG"), (3, "KIA"))
            for day in practice_days
        ],
    )
    con.commit()
    con.close()


def next_queue_number(con, visit_date, kode_poli):
    date_value = visit_date.isoformat() if hasattr(visit_date, "isoformat") else str(visit_date)
    if isinstance(con, PostgresConnection):
        con.execute(
            "SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))",
            (date_value, kode_poli),
        )
    else:
        con.execute("BEGIN IMMEDIATE")
    result = con.execute(
        """SELECT COALESCE(MAX(nomor_antrean), 0) + 1 AS next_number
           FROM kunjungan
           WHERE tanggal=? AND kode_poli=?""",
        (date_value, kode_poli),
    ).fetchone()
    return result["next_number"]
