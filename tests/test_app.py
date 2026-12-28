import json
import os
import re
import sqlite3
import tempfile
import threading
from datetime import date, datetime

import pytest

from app import create_app


@pytest.fixture
def client():
    fd, path = tempfile.mkstemp()
    os.close(fd)
    app = create_app({"TESTING": True, "DATABASE": path, "REMOTE_MODE": False})
    with app.test_client() as test_client:
        yield test_client
    os.unlink(path)


@pytest.fixture
def doctor_client(tmp_path):
    from flask import g

    app = create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "doctor.sqlite"),
        "REMOTE_MODE": False,
    })
    app.before_request(lambda: setattr(g, "user_role", "doctor"))
    with app.test_client() as test_client:
        yield test_client


def _remote_client_for_role(monkeypatch, role):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    app_metadata = {"role": role}
    if role == "doctor":
        app_metadata["doctor_name"] = "dr. Dokter Uji"
    user_id = (
        "00000000-0000-4000-8000-000000000001"
        if role == "admin"
        else f"{role}-user"
    )
    user = {
        "id": user_id,
        "email": "role@example.test",
        "user_metadata": {"full_name": "Petugas Uji"},
        "app_metadata": app_metadata,
    }

    def fake_sign_in(app, email, password):
        assert app.config["REMOTE_MODE"]
        assert email == "role@example.test"
        assert password == "not-a-real-password"
        return {
            "access_token": "private-access-token",
            "refresh_token": "private-refresh-token",
            "user": user,
        }

    def fake_get_auth_user(app, access_token):
        assert app.config["REMOTE_MODE"]
        assert access_token == "private-access-token"
        return user

    import app.auth
    monkeypatch.setattr(app.auth, "sign_in", fake_sign_in)
    monkeypatch.setattr(app.auth, "get_auth_user", fake_get_auth_user)
    client = create_app({"TESTING": True}).test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    response = client.post(
        "/login",
        base_url="https://localhost",
        data={
            "email": "role@example.test",
            "password": "not-a-real-password",
            "csrf_token": token,
        },
    )
    return client, response


def test_koneksi_supabase_mempertahankan_konteks_setelah_commit(monkeypatch):
    import psycopg
    from app.models import get_db

    calls = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            calls.append((query, parameters))

        def commit(self):
            calls.append(("COMMIT", ()))

        def close(self):
            calls.append(("CLOSE", ()))

    connection = FakeConnection()
    monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: connection)

    db = get_db(
        "postgresql://db.example.test/postgres",
        {"app_metadata": {"role": "doctor", "doctor_name": "Dokter Uji"}},
    )
    db.commit()

    assert calls[:3] == [
        ("SET ROLE authenticated", ()),
        ("SET search_path TO latihan, public", ()),
        (
            "SELECT set_config('request.jwt.claims', %s, false)",
            ('{"app_metadata": {"role": "doctor", "doctor_name": "Dokter Uji"}}',),
        ),
    ]
    assert calls.count(("COMMIT", ())) == 2


def test_koneksi_supabase_menggunakan_alamat_ipv4_terpilih(monkeypatch):
    from flask import Flask

    import psycopg
    from app.models import get_db

    calls = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            calls.append((query, parameters))

        def commit(self):
            pass

        def close(self):
            pass

    connection = FakeConnection()
    monkeypatch.setattr(
        psycopg,
        "connect",
        lambda *args, **kwargs: calls.append(("CONNECT", kwargs)) or connection,
    )
    flask_app = Flask(__name__)
    flask_app.config["POSTGRES_HOSTADDR"] = "192.0.2.10"

    with flask_app.app_context():
        db = get_db(
            "postgresql://db.example.test/postgres",
            {"sub": "doctor-user", "role": "authenticated"},
        )
        db.close()

    assert ("CONNECT", {
        "row_factory": psycopg.rows.dict_row,
        "sslmode": "require",
        "hostaddr": "192.0.2.10",
    }) in calls


def test_koneksi_pool_mengganti_klaim_sebelum_dipakai_role_berikutnya():
    from flask import Flask

    from app.models import get_db

    events = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            events.append(("EXECUTE", query, parameters))

        def commit(self):
            events.append(("COMMIT",))

        def close(self):
            events.append(("CLOSE",))

    class FakePool:
        closed = True

        def __init__(self):
            self.connection = FakeConnection()

        def open(self, wait=False):
            events.append(("OPEN", wait))
            self.closed = False

        def getconn(self, timeout=None):
            events.append(("GET", timeout))
            return self.connection

        def putconn(self, connection):
            events.append(("PUT", connection))

    app = Flask(__name__)
    pool = FakePool()
    app.extensions["postgres_pool"] = pool
    app.extensions["postgres_pool_lock"] = threading.Lock()
    first_claims = {"sub": "nurse-user", "app_metadata": {"role": "nurse"}}
    second_claims = {"sub": "doctor-user", "app_metadata": {"role": "doctor"}}

    with app.app_context():
        first = get_db("postgresql://db.example.test/postgres", first_claims)
        first.execute("SELECT patient_data")
        first.close()
        second = get_db("postgresql://db.example.test/postgres", second_claims)
        second.execute("SELECT patient_data")
        second.close()

    claim_updates = [
        event for event in events
        if event[0] == "EXECUTE" and "set_config('request.jwt.claims'" in event[1]
    ]
    patient_reads = [
        index for index, event in enumerate(events)
        if event[0] == "EXECUTE" and event[1] == "SELECT patient_data"
    ]
    assert [event[2] for event in claim_updates] == [
        (json.dumps(first_claims),),
        (json.dumps(second_claims),),
    ]
    assert len(patient_reads) == 2
    expected_claims = (first_claims, second_claims)
    for read_index, expected in zip(patient_reads, expected_claims):
        preceding_claims = [
            event for event in events[:read_index]
            if event[0] == "EXECUTE"
            and "set_config('request.jwt.claims'" in event[1]
        ]
        assert preceding_claims[-1][2] == (json.dumps(expected),)
    assert sum(event[0] == "GET" for event in events) == 2
    assert sum(event[0] == "PUT" for event in events) == 2


def test_koneksi_pool_tidak_mengirim_set_config_ulang_jika_klaim_sama():
    from flask import Flask

    from app.models import get_db

    events = []

    class FakeConnection:
        def __init__(self):
            self.autocommit = False

        def execute(self, query, parameters=()):
            events.append(("EXECUTE", query, parameters, self.autocommit))

        def commit(self):
            events.append(("COMMIT",))

        def close(self):
            events.append(("CLOSE",))

    class FakePool:
        closed = False

        def __init__(self):
            self.connection = FakeConnection()

        def open(self, wait=False):
            self.closed = False

        def getconn(self, timeout=None):
            return self.connection

        def putconn(self, connection):
            events.append(("PUT", connection.autocommit))

    app = Flask(__name__)
    app.extensions["postgres_pool"] = FakePool()
    app.extensions["postgres_pool_lock"] = threading.Lock()
    same_claims = {"sub": "billing-user", "app_metadata": {"role": "billing"}}

    with app.app_context():
        first = get_db("postgresql://db.example.test/postgres", same_claims, autocommit=True)
        first.execute("SELECT 1")
        first.close()

        second = get_db("postgresql://db.example.test/postgres", same_claims, autocommit=True)
        second.execute("SELECT 2")
        second.close()

    claim_updates = [
        e for e in events
        if e[0] == "EXECUTE" and "set_config('request.jwt.claims'" in e[1]
    ]
    assert len(claim_updates) == 1
    assert events[-1] == ("PUT", False)


def test_auth_cache_menghindari_panggilan_get_auth_user_berulang(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    auth_calls = []
    user = {
        "id": "billing-cache-user",
        "email": "billing@example.test",
        "user_metadata": {"full_name": "Kasir Cache"},
        "app_metadata": {"role": "billing"},
    }

    import app.auth
    import app.routes

    monkeypatch.setattr(app.auth, "sign_in", lambda *args: {
        "access_token": "tok",
        "refresh_token": "ref",
        "user": user,
    })

    def counting_get_auth_user(app_obj, token):
        auth_calls.append(token)
        return user

    monkeypatch.setattr(app.auth, "get_auth_user", counting_get_auth_user)

    class EmptyConn:
        def execute(self, query, params=()):
            class Res:
                def fetchone(self):
                    return {"total": 0, "paid": 0, "pending": 0, "billed_total": 0, "paid_total": 0, "outstanding": 0}
                def fetchall(self):
                    return []
            return Res()
        def commit(self):
            pass
        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args, **kwargs: EmptyConn())

    test_app = create_app({
        "TESTING": True,
        "AUTH_USER_CACHE_IN_TESTS": True,
        "AUTH_USER_CACHE_TTL_SECONDS": 60,
    })
    client = test_app.test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    assert client.post(
        "/login",
        base_url="https://localhost",
        data={"email": "billing@example.test", "password": "secret", "csrf_token": token},
    ).status_code == 302

    assert client.get("/", base_url="https://localhost").status_code == 200
    assert client.get("/billing", base_url="https://localhost").status_code == 200
    assert client.get("/billing", base_url="https://localhost").status_code == 200
    assert len(auth_calls) == 0


def test_pool_database_hanya_dibuat_untuk_koneksi_mode_sesi(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    session_app = create_app({
        "TESTING": False,
        "REMOTE_MODE": True,
        "DATABASE": "postgresql://user:pass@db.example.test:5432/postgres",
    })
    pool = session_app.extensions["postgres_pool"]
    assert pool.closed
    pool.close()

    transaction_app = create_app({
        "TESTING": False,
        "REMOTE_MODE": True,
        "DATABASE": "postgresql://user:pass@db.example.test:6543/postgres",
    })
    assert "postgres_pool" not in transaction_app.extensions


def test_resolusi_database_memilih_ipv4(monkeypatch):
    import socket

    import app as app_module

    def fake_getaddrinfo(host, port, family, socktype):
        assert host == "db.example.test"
        assert port == 5432
        assert family == socket.AF_INET
        assert socktype == socket.SOCK_STREAM
        return [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("192.0.2.10", port))
        ]

    monkeypatch.setattr(app_module.socket, "getaddrinfo", fake_getaddrinfo)

    assert app_module._resolve_postgres_hostaddr(
        "postgresql://db.example.test/postgres"
    ) == "192.0.2.10"


def _patch_user_management_audit_db(monkeypatch, doctor_names=()):
    import app.user_management

    audit_events = []

    class EmptyResult:
        def __init__(self, rows=()):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class AuditConnection:
        def execute(self, query, parameters=()):
            if "FROM tenaga_kesehatan" in query:
                return EmptyResult([{"nama": name} for name in doctor_names])
            if "INSERT INTO user_management_audit" in query:
                audit_events.append(parameters)
            return EmptyResult()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: AuditConnection()
    )
    return audit_events


def test_dashboard(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Ringkasan kunjungan" in response.data


def test_static_assets_bercache_dan_url_gambar_login_berversi(client):
    login_page = client.get("/login")
    asset = client.get("/static/app.js?v=20261228-2")

    assert login_page.status_code == 200
    assert b"si-raja-login-hd.webp?v=20261221-1" in login_page.data
    assert asset.status_code == 200
    assert "max-age=604800" in asset.headers["Cache-Control"]


def test_gzip_memperkecil_html_dan_aset_tanpa_mengubah_konten(client):
    import gzip

    con = sqlite3.connect(client.application.config["DATABASE"])
    con.executemany(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                f"RM-GZIP-{index:04d}",
                f"8888{index:012d}",
                f"Pasien Kompresi {index:04d}",
                "1980-01-01",
                "PEREMPUAN",
                "UMUM",
                f"Alamat Sintetis {index}",
            )
            for index in range(1, 101)
        ],
    )
    con.commit()
    con.close()

    plain_page = client.get("/pasien")
    compressed_page = client.get(
        "/pasien",
        headers={"Accept-Encoding": "gzip"},
    )
    plain_style = client.get("/static/style.css")
    compressed_style = client.get(
        "/static/style.css",
        headers={"Accept-Encoding": "gzip"},
    )

    assert compressed_page.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(compressed_page.data) == plain_page.data
    assert len(compressed_page.data) < len(plain_page.data)
    assert compressed_style.headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(compressed_style.data) == plain_style.data
    assert len(compressed_style.data) < len(plain_style.data)
    assert "Accept-Encoding" in compressed_style.headers["Vary"]

    revalidated_style = client.get(
        "/static/style.css",
        headers={
            "Accept-Encoding": "gzip",
            "If-None-Match": compressed_style.headers["ETag"],
        },
    )
    assert revalidated_style.status_code == 304


def test_standalone_html_memakai_gambar_webp_ringan_dan_tetap_mandiri():
    import base64
    from io import BytesIO
    from pathlib import Path
    from PIL import Image

    html_path = Path(__file__).parent.parent / "jalan.html"
    html = html_path.read_text(encoding="utf-8")
    image_match = re.search(r'data:image/webp;base64,([A-Za-z0-9+/=]+)', html)

    assert html_path.stat().st_size < 340_000
    assert image_match
    with Image.open(BytesIO(base64.b64decode(image_match.group(1)))) as image:
        assert image.format == "WEBP"
        assert image.size == (1409, 768)
        image.verify()


def test_standalone_login_preview_mengarahkan_ke_backend():
    from pathlib import Path

    html_path = Path(__file__).parent.parent / "jalan.html"
    html = html_path.read_text(encoding="utf-8")

    assert "Pratinjau ini tidak memproses login." in html
    assert "http://127.0.0.1:5000${path}" in html
    assert "Buka halaman login aplikasi" in html


def test_migrasi_database_lama_menambahkan_kode_dokter_sebelum_seed(tmp_path):
    database = tmp_path / "legacy.sqlite"
    con = sqlite3.connect(database)
    con.execute(
        """CREATE TABLE tenaga_kesehatan (
            id_nakes INTEGER PRIMARY KEY,
            nama TEXT NOT NULL,
            profesi TEXT NOT NULL,
            kode_poli TEXT,
            no_str TEXT UNIQUE
        )"""
    )
    con.close()

    from app.models import init_db
    init_db(str(database))

    con = sqlite3.connect(database)
    columns = {
        row[1] for row in con.execute("PRAGMA table_info(tenaga_kesehatan)")
    }
    doctor_code = con.execute(
        "SELECT kode_dokter FROM tenaga_kesehatan WHERE id_nakes=1"
    ).fetchone()
    con.close()

    assert "kode_dokter" in columns
    assert doctor_code == ("DR-UMU-001",)


def test_pendaftaran_pasien_valid(client):
    response = client.post("/pasien", data={
        "no_rm": "RM9999999",
        "nik": "9999010101800001",
        "nama": "Ahmad Fauzi (fiktif)",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Jalan Contoh",
    })
    assert response.status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    patient_rm = con.execute("SELECT no_rm FROM pasien").fetchone()[0]
    con.close()
    assert patient_rm == "RM0000009"


def test_nomor_rm_otomatis_berurutan_mulai_dari_sembilan(client):
    registration_data = {
        "nik": "9999010101800101",
        "nama": "Pasien Sembilan",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
    }
    assigned_numbers = []
    for index in range(3):
        data = dict(registration_data)
        data["nik"] = f"99990101018001{index + 1:02d}"
        data["nama"] = f"Pasien Baru {index + 1}"
        response = client.post("/pasien", data=data)
        assert response.status_code == 302
        con = sqlite3.connect(client.application.config["DATABASE"])
        assigned_numbers.append(
            con.execute(
                "SELECT no_rm FROM pasien WHERE nik=?", (data["nik"],)
            ).fetchone()[0]
        )
        con.close()

    assert assigned_numbers == ["RM0000009", "RM0000010", "RM0000011"]


def test_nomor_rm_mengikuti_terakhir_tanpa_mengubah_pasien_lama(client):
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat)
           VALUES ('RM0000012', '9999010101801212', 'Pasien Lama',
                   '1980-01-01', 'LAKI-LAKI', 'UMUM', 'Alamat Lama')"""
    )
    con.commit()
    con.close()

    response = client.post("/pasien", data={
        "nik": "9999010101801313",
        "nama": "Pasien Baru",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Baru",
    })
    assert response.status_code == 302

    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT no_rm FROM pasien WHERE nik='9999010101801212'"
    ).fetchone()[0] == "RM0000012"
    assert con.execute(
        "SELECT no_rm FROM pasien WHERE nik='9999010101801313'"
    ).fetchone()[0] == "RM0000013"
    con.close()


def test_data_pasien_hanya_menampilkan_direktori_baca_saja(client):
    page = client.get("/pasien")

    assert page.status_code == 200
    assert b"Tambah Pasien" not in page.data
    assert b'name="q"' not in page.data
    assert b'<dialog' not in page.data
    assert b"NIK" in page.data
    assert b"Nomor telepon" in page.data


def test_pendaftaran_menyediakan_modal_tambah_pasien_dan_pencarian(client):
    page = client.get("/kunjungan")

    assert page.status_code == 200
    assert b'data-registration-panel' in page.data
    assert b'class="appointment-grid"' not in page.data
    assert b"Pilih Poli &amp; Tanggal" not in page.data
    section_order = [
        page.data.index(b'data-patient-search'),
        page.data.index(b'id="schedule-filter"'),
        page.data.index(b'class="doctor-availability"'),
        page.data.index(b'id="visit-registration-form"'),
    ]
    assert section_order == sorted(section_order)
    assert b'data-dialog-open="add-patient-dialog"' in page.data
    assert b'<dialog class="user-dialog patient-dialog"' in page.data
    assert b'data-dialog-close aria-label="Tutup"' in page.data
    assert b'Simpan Pasien' in page.data
    assert b"Tempat lahir" in page.data
    assert b"Nomor telepon" in page.data
    assert b"Periksa ketersediaan dokter" not in page.data


def test_pencarian_pasien_pendaftaran_mendukung_nik_rm_dan_nama(client):
    _register_test_patient(client, "RM0000101", "9999010101800101")

    for query in ("9999010101800101", "RM0000101", "Pasien Uji"):
        response = client.get("/api/pasien/cari", query_string={"q": query})
        assert response.status_code == 200
        assert response.json["results"][0]["no_rm"] == "RM0000101"
        assert response.json["results"][0]["nik"] == "9999010101800101"
        assert response.json["results"][0]["nama"] == "Pasien Uji"


def test_tambah_pasien_dari_modal_membuat_rm_unik_dan_memilihnya(client):
    response = client.post("/kunjungan", data={
        "action": "create_patient",
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "nik": "9999010101800222",
        "nama": "Pasien Modal",
        "tempat_lahir": "Bandung",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Modal",
        "no_telepon": "081234567890",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    patient = con.execute(
        """SELECT id, no_rm, tempat_lahir, no_telepon
           FROM pasien WHERE nik='9999010101800222'"""
    ).fetchone()
    con.close()

    assert response.status_code == 302
    assert f"pasien_id={patient[0]}" in response.location
    assert patient[1:] == ("RM0000009", "Bandung", "081234567890")
    selected_page = client.get(response.location)
    assert b"Pasien Modal" in selected_page.data


def test_tambah_pasien_dari_modal_menolak_nik_duplikat(client):
    registration = {
        "action": "create_patient",
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "nik": "9999010101800223",
        "nama": "Pasien Modal",
        "tempat_lahir": "Bandung",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Modal",
        "no_telepon": "081234567890",
    }
    assert client.post("/kunjungan", data=registration).status_code == 302
    response = client.post("/kunjungan", data=registration)

    con = sqlite3.connect(client.application.config["DATABASE"])
    count = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE nik=?", (registration["nik"],)
    ).fetchone()[0]
    con.close()

    assert response.status_code == 200
    assert b"NIK sudah terdaftar" in response.data
    assert b'data-open-on-load="true"' in response.data
    assert count == 1


def test_dokter_melihat_triase_terstruktur_dan_pencarian_loinc_opsional(doctor_client):
    client = doctor_client
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    patient_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.execute(
        """UPDATE pasien
           SET allergy_type='food', allergy_details='Kacang menyebabkan gatal',
               disease_history_status='yes', disease_history_name='Asma',
               disease_history_details='Menggunakan inhaler bila kambuh'
           WHERE id=?""",
        (patient_id,),
    )
    visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'dr. Maya Pratiwi (Fiktif)', 1, 'in_progress')""",
        (patient_id, date.today().isoformat()),
    ).lastrowid
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, ?, ?, '', '', ?)""",
        (
            visit_id,
            "Batuk sejak kemarin",
            "Tekanan darah: 120/80 mmHg; Suhu: 36.7 C; Berat: 60 kg; "
            "Tinggi: 170 cm; Merokok: Tidak; Pemeriksaan fisik: Paru bersih",
            date.today().isoformat(),
        ),
    )
    con.commit()
    con.close()

    lab_id = _add_lab_catalog_test(
        client,
        loinc_code="718-7",
        name="Hemoglobin dalam darah",
        specimen="Whole blood",
        method="Automated",
        unit="g/dL",
        reference="Nilai rujukan laboratorium",
    )
    assert lab_id
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        """INSERT INTO lab_orders
           (kunjungan_id, test_id, requested_by, status, requested_at,
            result_numeric, unit, reference_range, performed_by, performed_at)
           VALUES (?, ?, 'dr. Maya Pratiwi (Fiktif)', 'selesai', ?, 13.2,
                   'g/dL', 'Nilai rujukan laboratorium', 'Petugas Lab Uji', ?)""",
        (
            visit_id,
            lab_id,
            datetime.now().astimezone().isoformat(),
            datetime.now().astimezone().isoformat(),
        ),
    )
    con.commit()
    con.close()

    page = client.get(f"/pemeriksaan?kunjungan_id={visit_id}")

    assert page.status_code == 200
    assert b"Informasi pasien dan triase perawat" in page.data
    assert b"Riwayat alergi" in page.data
    assert b"Kacang menyebabkan gatal" in page.data
    assert b"Asma" in page.data
    assert b"Tekanan darah" in page.data
    assert b"120/80 mmHg" in page.data
    assert b"Paru bersih" in page.data
    assert b'id="loinc-search-input" type="search"' in page.data
    assert b"718-7" in page.data
    assert b"Permintaan laboratorium kunjungan ini" in page.data
    assert b"13.2 g/dL" in page.data
    assert b'name="lab_test_ids" type="checkbox"' not in page.data
    assert b"Mulai Periksa" in page.data
    dialog_start = page.data.index(b'<dialog class="user-dialog doctor-exam-dialog"')
    dialog_end = page.data.index(b"</dialog>", dialog_start)
    dialog = page.data[dialog_start:dialog_end]
    visible_summary = page.data[:dialog_start]
    assert b'data-open-on-load="false"' in dialog
    assert b'name="assessment"' in dialog
    assert b'id="diagnosis-code-select"' in dialog
    assert b'id="loinc-search-input"' in dialog
    assert b"RM0000101" in dialog
    assert visible_summary.count(b"<h4>Hasil pemeriksaan perawat</h4>") == 1
    assert b"<strong>Hasil triase perawat</strong>" not in page.data
    search_control = re.search(rb'<input id="loinc-search-input"[^>]*>', page.data)
    assert search_control and b"required" not in search_control.group()


def _create_local_nurse_triage_visit(client):
    from flask import g

    client.application.before_request(lambda: setattr(g, "user_role", "nurse"))
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    patient_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    visit = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'Keluhan uji', 'dr. Maya Pratiwi (Fiktif)', 1,
                   'initial_exam')""",
        (patient_id, date.today().isoformat()),
    )
    visit_id = visit.lastrowid
    con.commit()
    con.close()
    with client.session_transaction() as nurse_session:
        nurse_session["user_role"] = "nurse"
        nurse_session["display_name"] = "Perawat Uji"
    return patient_id, visit_id


def test_riwayat_pemeriksaan_tidak_berganda_untuk_kunjungan_dengan_banyak_diagnosis(client):
    _, visit_id = _create_local_nurse_triage_visit(client)
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal,
            tindakan, dicatat_oleh, dicatat_pada)
           VALUES (?, 'Keluhan uji', 'Stabil', '', '', ?, 'Pemantauan',
                   'Perawat Uji', ?)""",
        (visit_id, date.today().isoformat(), "2026-01-01T10:00:00+00:00"),
    )
    con.executemany(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, ?, ?)""",
        [
            (visit_id, "J06.9", "Infeksi saluran napas akut"),
            (visit_id, "R50.9", "Demam"),
        ],
    )
    con.commit()
    con.close()

    response = client.get("/pemeriksaan")

    assert response.status_code == 200
    assert response.data.count(b'class="nurse-history-mrn"') == 1


def _local_nurse_triage_data(visit_id, **history):
    data = {
        "kunjungan_id": str(visit_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Keluhan demam",
        "objektif_fisik": "Kondisi umum stabil",
        "allergy_type": "none",
        "allergy_details": "",
        "disease_history_status": "no",
        "disease_history_name": "",
        "disease_history_details": "",
    }
    data.update(history)
    return data


def test_migrasi_riwayat_pasien_mempertahankan_data_lama(tmp_path):
    from app.models import init_db

    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    try:
        con.execute(
            """CREATE TABLE pasien (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                no_rm TEXT NOT NULL UNIQUE,
                nik TEXT NOT NULL UNIQUE,
                nama TEXT NOT NULL,
                tanggal_lahir TEXT NOT NULL,
                jenis_kelamin TEXT NOT NULL,
                cara_bayar TEXT NOT NULL,
                no_bpjs TEXT,
                alamat TEXT NOT NULL
            )"""
        )
        con.execute(
            """INSERT INTO pasien
               (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat)
               VALUES ('RM-LEGACY', '1234567890123456', 'Pasien Lama',
                       '1980-01-01', 'LAKI-LAKI', 'UMUM', 'Alamat Lama')"""
        )
        con.commit()
    finally:
        con.close()

    init_db(str(path))

    con = sqlite3.connect(path)
    try:
        patient = con.execute(
            """SELECT nama, tempat_lahir, no_telepon, allergy_type,
                      allergy_details, disease_history_status,
                      disease_history_name, disease_history_details
               FROM pasien WHERE no_rm='RM-LEGACY'"""
        ).fetchone()
    finally:
        con.close()

    assert patient == ("Pasien Lama", "", "", "unknown", "", "unknown", "", "")


def _register_test_patient(
    client, no_rm="RM0000101", nik="9999010101800101"
):
    data = {
        "nik": nik,
        "nama": "Pasien Uji",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
    }
    response = client.post("/pasien", data=data)
    if response.status_code == 302:
        con = sqlite3.connect(client.application.config["DATABASE"])
        con.execute("UPDATE pasien SET no_rm=? WHERE nik=?", (no_rm, nik))
        con.commit()
        con.close()
    return response


def test_perawat_mencatat_riwayat_pasien_dan_muncul_di_detail(client):
    patient_id, visit_id = _create_local_nurse_triage_visit(client)
    registration = client.get("/pasien")
    assert b'name="allergy_type"' not in registration.data

    triage_form = client.get(f"/pemeriksaan?kunjungan_id={visit_id}")
    assert b'name="allergy_type"' in triage_form.data
    assert b'name="disease_history_status"' in triage_form.data
    for section in (b"history", b"vitals", b"condition"):
        assert b'data-nurse-section="' + section + b'"' in triage_form.data
    assert triage_form.data.count(b'<details class="nurse-exam-section') == 3
    assert b"Triase Pemeriksaan" in triage_form.data
    assert b"nurse-step" not in triage_form.data
    assert b"Ringkasan pemeriksaan" in triage_form.data
    assert b'name="tindakan"' in triage_form.data
    assert b'name="kode_icd"' not in triage_form.data
    assert b'name="assessment"' not in triage_form.data
    assert b'Simpan Pemeriksaan' in triage_form.data

    response = client.post(
        "/pemeriksaan",
        data=_local_nurse_triage_data(
            visit_id,
            tindakan="Catatan pemantauan perawat",
            allergy_type="drug",
            allergy_details="Amoksisilin menyebabkan ruam",
            disease_history_status="yes",
            disease_history_name="Asma",
            disease_history_details="Menggunakan inhaler saat kambuh",
        ),
    )
    assert response.status_code == 200

    con = sqlite3.connect(client.application.config["DATABASE"])
    history = con.execute(
        """SELECT allergy_type, allergy_details, disease_history_status,
                  disease_history_name, disease_history_details
           FROM pasien WHERE id=?""",
        (patient_id,),
    ).fetchone()
    nurse_note = con.execute(
        "SELECT tindakan FROM pemeriksaan WHERE kunjungan_id=?",
        (visit_id,),
    ).fetchone()
    con.close()

    detail = client.get(f"/pasien/{patient_id}/riwayat")

    assert detail.status_code == 200
    assert history == (
        "drug",
        "Amoksisilin menyebabkan ruam",
        "yes",
        "Asma",
        "Menggunakan inhaler saat kambuh",
    )
    assert nurse_note == ("Catatan pemantauan perawat",)
    assert b"Obat: Amoksisilin menyebabkan ruam" in detail.data
    assert b"Asma: Menggunakan inhaler saat kambuh" in detail.data


@pytest.mark.parametrize(
    ("history", "message"),
    [
        ({"allergy_type": ""}, b"Pilih status alergi yang valid"),
        (
            {"allergy_type": "food", "allergy_details": ""},
            b"Keterangan alergi wajib diisi",
        ),
        (
            {"disease_history_status": ""},
            b"Pilih status riwayat penyakit yang valid",
        ),
        (
            {"disease_history_status": "yes", "disease_history_name": ""},
            b"Nama penyakit wajib diisi",
        ),
        (
            {
                "disease_history_status": "yes",
                "disease_history_name": "Asma",
                "disease_history_details": "",
            },
            b"Keterangan riwayat penyakit wajib diisi",
        ),
    ],
)
def test_perawat_mewajibkan_status_dan_keterangan_riwayat(
    client, history, message
):
    _, visit_id = _create_local_nurse_triage_visit(client)
    response = client.post(
        "/pemeriksaan",
        data=_local_nurse_triage_data(visit_id, **history),
    )

    assert response.status_code == 200
    assert message in response.data


@pytest.mark.parametrize("nik", ["1" * 15, "1" * 17])
def test_pendaftaran_menolak_nik_yang_bukan_16_digit(client, nik):
    response = client.post("/pasien", data={
        "no_rm": "RM0000101",
        "nik": nik,
        "nama": "Pasien Uji",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
    })

    assert response.status_code == 200
    assert b"NIK wajib 16 digit angka" in response.data


def test_pendaftaran_menolak_nik_duplikat(client):
    assert _register_test_patient(client).status_code == 302
    response = _register_test_patient(client, "RM0000102", "9999010101800101")

    con = sqlite3.connect(client.application.config["DATABASE"])
    patient_count = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE nik='9999010101800101'"
    ).fetchone()[0]
    con.close()

    assert response.status_code == 200
    assert b"NIK sudah terdaftar" in response.data
    assert patient_count == 1


def test_edit_pasien_mempertahankan_no_rm_lama(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.execute(
        """UPDATE pasien
           SET allergy_type='food', allergy_details='Kacang menyebabkan gatal',
               disease_history_status='yes', disease_history_name='Migrain',
               disease_history_details='Keluhan berulang sejak remaja'
           WHERE id=?""",
        (pasien_id,),
    )
    con.execute(
        """INSERT INTO skrining_demo
           (no_rm, tgl_ukur, sistolik, diastolik, id_petugas)
           VALUES (?, ?, ?, ?, ?)""",
        ("RM0000101", "2026-12-08", 120, 80, 1),
    )
    con.commit()
    con.close()

    response = client.post(f"/pasien/{pasien_id}/edit", data={
        "no_rm": "RM0000102",
        "nik": "9999010101800102",
        "nama": "Nama Sudah Dikoreksi",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
        "allergy_type": "drug",
        "allergy_details": "Nilai edit yang tidak boleh dipakai",
        "disease_history_status": "yes",
        "disease_history_name": "Nilai edit yang tidak boleh dipakai",
        "disease_history_details": "Nilai edit yang tidak boleh dipakai",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    updated = con.execute(
        """SELECT no_rm, nik, nama, allergy_type, allergy_details,
                  disease_history_status, disease_history_name, disease_history_details
           FROM pasien WHERE id=?""",
        (pasien_id,),
    ).fetchone()
    screening_rm = con.execute(
        "SELECT no_rm FROM skrining_demo WHERE id_petugas=1"
    ).fetchone()[0]
    con.close()

    assert response.status_code == 302
    assert updated == (
        "RM0000101", "9999010101800102", "Nama Sudah Dikoreksi",
        "food", "Kacang menyebabkan gatal", "yes", "Migrain",
        "Keluhan berulang sejak remaja",
    )
    assert screening_rm == "RM0000101"


def test_edit_pasien_menolak_nik_yang_sudah_dipakai(client):
    assert _register_test_patient(client).status_code == 302
    assert _register_test_patient(
        client, "RM0000102", "9999010101800102"
    ).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.close()

    response = client.post(f"/pasien/{pasien_id}/edit", data={
        "no_rm": "RM0000101",
        "nik": "9999010101800102",
        "nama": "Pasien Uji",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    nik_after = con.execute(
        "SELECT nik FROM pasien WHERE id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    assert response.status_code == 200
    assert b"NIK sudah terdaftar" in response.data
    assert nik_after == "9999010101800101"


def test_pasien_menampilkan_kolom_identitas_yang_diminta(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.executemany(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', ?, 'Kontrol')""",
        [(pasien_id, "2026-12-01"), (pasien_id, "2026-12-08")],
    )
    con.commit()
    con.close()

    response = client.get("/pasien")

    assert response.status_code == 200
    assert b"RM0000101" in response.data
    assert b"9999010101800101" in response.data
    assert b"Pasien Uji" in response.data
    assert b"Nomor telepon" in response.data
    assert b"Kunjungan terakhir" not in response.data


def test_riwayat_pasien_mencakup_kunjungan_obat_tagihan_dan_skrining(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, status)
           VALUES (?, 'UMU', '2026-12-08', 'Kontrol berkala', 'dr. Maya Pratiwi (Fiktif)', 'finished')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Pusing', 'Stabil', 'Kondisi membaik', 'Kontrol kembali', '2026-12-08')""",
        (kunjungan_id,),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'R51', 'Sakit kepala')""",
        (kunjungan_id,),
    )
    con.execute(
        """INSERT INTO pemeriksaan_observation
           (kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan)
           VALUES (?, '8480-6', 'Tekanan sistolik', '120', 'mmHg')""",
        (kunjungan_id,),
    )
    resep_id = con.execute(
        """INSERT INTO resep (nomor_resep, kunjungan_id, tanggal, status)
           VALUES ('RSP-HIST-1', ?, '2026-12-08', 'dikirim')
           RETURNING id""",
        (kunjungan_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO detail_resep (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'OB001', 10, '3 x 1 sesudah makan')""",
        (resep_id,),
    )
    con.execute(
        """INSERT INTO tagihan (resep_id, jumlah_tagihan, jumlah_bayar, status)
           VALUES (?, 2500, 1000, 'belum_bayar')""",
        (resep_id,),
    )
    con.execute(
        """INSERT INTO skrining_demo
           (no_rm, tgl_ukur, sistolik, diastolik, suhu, berat_kg, tinggi_cm, merokok, id_petugas)
           VALUES ('RM0000101', '2026-12-08', 120, 80, 36.5, 65, 170, 0, 1)"""
    )
    con.commit()
    con.close()

    response = client.get(f"/pasien/{pasien_id}/riwayat")

    assert response.status_code == 200
    assert b"Kontrol berkala" in response.data
    assert b"R51" in response.data
    assert b"Kondisi membaik" in response.data
    assert b"Parasetamol" in response.data
    assert b"3 x 1 sesudah makan" in response.data
    assert b"Rp2500" in response.data
    assert b"Riwayat skrining" in response.data


def test_kunjungan_belum_diproses_dapat_diedit_dari_riwayat(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', '2026-12-08', 'Keluhan awal', 'dr. Maya Pratiwi (Fiktif)', 1, 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    from app.models import store_fhir_resource
    store_fhir_resource(con, "Encounter", {
        "resourceType": "Encounter",
        "id": f"E-{kunjungan_id:04d}",
        "period": {"start": "2026-12-08"},
    })
    con.commit()
    con.close()

    history = client.get(f"/pasien/{pasien_id}/riwayat")
    response = client.post(f"/kunjungan/{kunjungan_id}/edit", data={
        "tanggal": "2026-12-09",
        "kode_poli": "UMU",
        "id_nakes": "1",
        "keluhan": "Keluhan sudah dikoreksi",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    updated = con.execute(
        """SELECT tanggal, keluhan, doctor_name, status
           FROM kunjungan WHERE id=?""",
        (kunjungan_id,),
    ).fetchone()
    audit_count = con.execute(
        "SELECT COUNT(*) FROM audit_log WHERE tabel_tujuan='kunjungan'"
    ).fetchone()[0]
    encounter_date = con.execute(
        """SELECT json_extract(isi, '$.period.start')
           FROM fhir_mentah WHERE json_extract(isi, '$.resourceType')='Encounter'
             AND json_extract(isi, '$.id')=?""",
        (f"E-{kunjungan_id:04d}",),
    ).fetchone()[0]
    con.close()

    assert b"Edit kunjungan" in history.data
    assert response.status_code == 302
    assert updated == (
        "2026-12-09",
        "Keluhan sudah dikoreksi",
        "dr. Maya Pratiwi (Fiktif)",
        "planned",
    )
    assert audit_count == 1
    assert encounter_date == "2026-12-09"


def test_kunjungan_selesai_dapat_diedit_dari_riwayat(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-08', 'Keluhan', 'finished')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.commit()
    con.close()

    response = client.get(f"/kunjungan/{kunjungan_id}/edit")

    assert response.status_code == 200
    assert b"Catatan SOAP" in response.data


def test_kunjungan_dengan_pemeriksaan_dapat_diedit_tanpa_mengubah_catatan(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-08', 'Keluhan', 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, '', '', '', '', '2026-12-08')""",
        (kunjungan_id,),
    )
    con.commit()
    con.close()

    response = client.get(f"/kunjungan/{kunjungan_id}/edit")
    update_response = client.post(f"/kunjungan/{kunjungan_id}/edit", data={
        "tanggal": "2026-12-09",
        "kode_poli": "UMU",
        "id_nakes": "1",
        "keluhan": "Keluhan telah dikoreksi",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    updated = con.execute(
        "SELECT tanggal, keluhan FROM kunjungan WHERE id=?",
        (kunjungan_id,),
    ).fetchone()
    note = con.execute(
        "SELECT subjektif, assessment FROM pemeriksaan WHERE kunjungan_id=?",
        (kunjungan_id,),
    ).fetchone()
    con.close()

    assert response.status_code == 200
    assert update_response.status_code == 302
    assert updated == ("2026-12-09", "Keluhan telah dikoreksi")
    assert note == ("", "")


def test_poli_kunjungan_klinis_tidak_dapat_diubah(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', '2026-12-08', 'Keluhan') RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'J00', 'Nasofaringitis akut')""",
        (kunjungan_id,),
    )
    con.commit()
    con.close()

    response = client.post(f"/kunjungan/{kunjungan_id}/edit", data={
        "tanggal": "2026-12-09",
        "kode_poli": "KIA",
        "id_nakes": "3",
        "keluhan": "Keluhan",
    })

    assert response.status_code == 200
    assert "Poli tidak dapat diubah" in response.get_data(as_text=True)


def test_hapus_kunjungan_menghapus_data_terkait_tanpa_mengubah_stok(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    visit_id = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', '2026-12-08', 'Keluhan') RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Subjektif', 'Objektif', 'Assessment', 'Plan', '2026-12-08')""",
        (visit_id,),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'J00', 'Nasofaringitis akut')""",
        (visit_id,),
    )
    con.execute(
        """INSERT INTO pemeriksaan_observation
           (kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan)
           VALUES (?, '8480-6', 'Tekanan sistolik', '120', 'mmHg')""",
        (visit_id,),
    )
    prescription_id = con.execute(
        """INSERT INTO resep (nomor_resep, kunjungan_id, tanggal)
           VALUES ('RSP-DELETE-VISIT', ?, '2026-12-08') RETURNING id""",
        (visit_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO detail_resep (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'OB001', 2, '1 x 1')""",
        (prescription_id,),
    )
    con.execute(
        """INSERT INTO tagihan (resep_id, jumlah_tagihan, jumlah_bayar, status)
           VALUES (?, 100, 0, 'belum_bayar')""",
        (prescription_id,),
    )
    con.execute(
        """INSERT INTO skrining_demo
           (no_rm, tgl_ukur, sistolik, diastolik, suhu, berat_kg, tinggi_cm, merokok, id_petugas)
           VALUES ('RM0000101', '2026-12-08', 120, 80, 36.5, 65, 170, 0, 1)"""
    )
    from app.models import store_fhir_resource
    encounter_reference = f"Encounter/E-{visit_id:04d}"
    store_fhir_resource(con, "Encounter", {
        "resourceType": "Encounter",
        "id": f"E-{visit_id:04d}",
    })
    store_fhir_resource(con, "Observation", {
        "resourceType": "Observation",
        "encounter": {"reference": encounter_reference},
    })
    store_fhir_resource(con, "MedicationRequest", {
        "resourceType": "MedicationRequest",
        "encounter": {"reference": encounter_reference},
    })
    stock_before = con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0]
    con.commit()
    con.close()

    history = client.get(f"/pasien/{pasien_id}/riwayat")
    response = client.post(f"/kunjungan/{visit_id}/hapus")

    con = sqlite3.connect(client.application.config["DATABASE"])
    remaining = {
        table: con.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {column}=?",
            (value,),
        ).fetchone()[0]
        for table, column, value in (
            ("kunjungan", "id", visit_id),
            ("pemeriksaan", "kunjungan_id", visit_id),
            ("diagnosis", "kunjungan_id", visit_id),
            ("pemeriksaan_observation", "kunjungan_id", visit_id),
            ("resep", "id", prescription_id),
            ("detail_resep", "resep_id", prescription_id),
            ("tagihan", "resep_id", prescription_id),
        )
    }
    remaining_screenings = con.execute(
        "SELECT COUNT(*) FROM skrining_demo WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    remaining_fhir = con.execute("SELECT COUNT(*) FROM fhir_mentah").fetchone()[0]
    stock_after = con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0]
    audit_entries = con.execute(
        """SELECT COUNT(*) FROM audit_log
           WHERE tabel_tujuan='kunjungan' AND aksi='DELETE' AND nilai_lama=?""",
        (str(visit_id),),
    ).fetchone()[0]
    patient_still_exists = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    assert b"Hapus" in history.data
    assert response.status_code == 302
    assert all(count == 0 for count in remaining.values())
    assert remaining_screenings == 1
    assert remaining_fhir == 0
    assert stock_after == stock_before
    assert audit_entries == 1
    assert patient_still_exists == 1


@pytest.mark.parametrize(
    ("role", "patient_scope", "scope_parameters"),
    [
        ("doctor", "scoped_visit.doctor_name=?", ("dr. Dokter Uji",)),
        ("nutritionist", "scoped_visit.kode_poli='GZI'", ()),
    ],
)
def test_riwayat_pasien_membatasi_cakupan_peran(
    monkeypatch, role, patient_scope, scope_parameters
):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    class FakeResult:
        def __init__(self, row=None, rows=None):
            self.row = row
            self.rows = rows or []

        def fetchone(self):
            return self.row

        def fetchall(self):
            return self.rows

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "SELECT p.id, p.no_rm, p.nama, p.tanggal_lahir" in query:
                assert patient_scope in query
                assert parameters[1:] == scope_parameters
                if parameters[0] == 1:
                    return FakeResult({
                        "id": 1,
                        "no_rm": "RM0000101",
                        "nama": "Pasien Uji",
                        "tanggal_lahir": "1980-01-01",
                        "jenis_kelamin": "LAKI-LAKI",
                        "cara_bayar": "UMUM",
                    })
                return FakeResult()
            if "SELECT k.id, k.tanggal" in query:
                expected_visit_scope = (
                    "AND k.doctor_name=?"
                    if role == "doctor"
                    else "AND k.kode_poli='GZI'"
                )
                assert expected_visit_scope in query
                assert parameters == (1, *scope_parameters)
            return FakeResult(rows=[])

        def close(self):
            return None

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda database, claims=None: FakeConnection())

    response = client.get("/pasien/1/riwayat", base_url="https://localhost")
    hidden_patient_response = client.get(
        "/pasien/2/riwayat", base_url="https://localhost"
    )

    assert response.status_code == 200
    assert hidden_patient_response.status_code == 404


def test_direktori_pasien_dokter_tetap_dalam_cakupan_tugas(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    queries = []

    class EmptyResult:
        def fetchall(self):
            return []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            return EmptyResult()

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/pasien", base_url="https://localhost")

    assert response.status_code == 200
    assert b"pasien dengan kunjungan yang ditugaskan" in response.data
    assert "scoped_visit.doctor_name=?" in queries[0][0]
    assert "ILIKE" not in queries[0][0]
    assert queries[0][1] == ("dr. Dokter Uji",)


def test_direktori_pasien_menampilkan_data_supabase_dan_tautan_detail(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    queries = []
    patient = {
        "id": 21,
        "no_rm": "RM-SUPABASE-21",
        "nik": "3201000101800021",
        "nama": "Pasien Supabase",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "LAKI-LAKI",
        "alamat": "Jl. Contoh 21",
        "no_telepon": "081234567821",
    }

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            return _FakeResult([patient])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/pasien", base_url="https://localhost")

    assert response.status_code == 200
    assert "FROM pasien p" in queries[0][0]
    assert "ORDER BY p.id DESC" in queries[0][0]
    assert queries[0][1] == ()
    for value in patient.values():
        if value != patient["id"]:
            assert str(value).encode() in response.data
    assert b'href="/pasien/21/riwayat"' in response.data


def test_pasien_tanpa_kunjungan_dapat_dihapus(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.close()

    response = client.post(f"/pasien/{pasien_id}/hapus")

    con = sqlite3.connect(client.application.config["DATABASE"])
    remaining = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    assert response.status_code == 302
    assert remaining == 0


def test_pasien_dengan_kunjungan_dapat_dihapus(client):
    assert _register_test_patient(client).status_code == 302
    client.get("/pasien")
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', '2026-12-08', 'Kontrol')""",
        (pasien_id,),
    )
    con.commit()
    con.close()

    response = client.post(f"/pasien/{pasien_id}/hapus")

    con = sqlite3.connect(client.application.config["DATABASE"])
    remaining = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE id=?", (pasien_id,)
    ).fetchone()[0]
    visit_count = con.execute(
        "SELECT COUNT(*) FROM kunjungan WHERE pasien_id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    assert response.status_code == 302
    assert remaining == 0
    assert visit_count == 0
    with client.session_transaction() as browser_session:
        assert "berhasil dihapus permanen" in browser_session["_flashes"][-1][1].lower()


def test_penghapusan_pasien_menghapus_semua_data_terkait_tanpa_mengubah_stok(client):
    assert _register_test_patient(client).status_code == 302
    client.get("/pasien")
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    visit_id = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', '2026-12-08', 'Kontrol') RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Keluhan', 'Temuan', 'Diagnosis', 'Terapi', '2026-12-08')""",
        (visit_id,),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'J06.9', 'ISPA, tidak spesifik')""",
        (visit_id,),
    )
    con.execute(
        """INSERT INTO pemeriksaan_observation
           (kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan)
           VALUES (?, '8480-6', 'Tekanan sistolik', '120', 'mmHg')""",
        (visit_id,),
    )
    con.execute(
        """INSERT INTO skrining_demo
           (no_rm, tgl_ukur, sistolik, diastolik, suhu, berat_kg,
            tinggi_cm, merokok, id_petugas)
           VALUES ('RM0000101', '2026-12-08', 120, 80, 36.7, 60, 170, 0, 1)"""
    )
    prescription_id = con.execute(
        """INSERT INTO resep (nomor_resep, kunjungan_id, tanggal)
           VALUES ('RSP-DELETE-TEST', ?, '2026-12-08') RETURNING id""",
        (visit_id,),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, dosis, frekuensi, aturan_pakai)
           VALUES (?, 'OB001', 2, '1', 1, '1 x 1')""",
        (prescription_id,),
    )
    con.execute(
        """INSERT INTO tagihan (resep_id, jumlah_tagihan, jumlah_bayar, status)
           VALUES (?, 100, 0, 'belum_bayar')""",
        (prescription_id,),
    )
    from app.models import store_fhir_resource
    patient_reference = f"Patient/{pasien_id}"
    encounter_reference = f"Encounter/E-{visit_id:04d}"
    store_fhir_resource(con, "Patient", {
        "resourceType": "Patient", "id": str(pasien_id),
    })
    store_fhir_resource(con, "Encounter", {
        "resourceType": "Encounter", "id": f"E-{visit_id:04d}",
        "subject": {"reference": patient_reference},
    })
    store_fhir_resource(con, "Observation", {
        "resourceType": "Observation",
        "subject": {"reference": patient_reference},
        "encounter": {"reference": encounter_reference},
    })
    store_fhir_resource(con, "MedicationRequest", {
        "resourceType": "MedicationRequest",
        "subject": {"reference": patient_reference},
        "encounter": {"reference": encounter_reference},
    })
    stock_before = con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0]
    con.commit()
    con.close()

    response = client.post(f"/pasien/{pasien_id}/hapus")

    con = sqlite3.connect(client.application.config["DATABASE"])
    remaining = con.execute(
        "SELECT COUNT(*) FROM pasien WHERE id=?", (pasien_id,)
    ).fetchone()[0]
    remaining_visits = con.execute(
        "SELECT COUNT(*) FROM kunjungan WHERE pasien_id=?", (pasien_id,)
    ).fetchone()[0]
    remaining_prescriptions = con.execute(
        "SELECT COUNT(*) FROM resep WHERE id=?", (prescription_id,)
    ).fetchone()[0]
    remaining_clinical = sum(
        con.execute(
            f"SELECT COUNT(*) FROM {table} WHERE kunjungan_id=?",
            (visit_id,),
        ).fetchone()[0]
        for table in ("pemeriksaan", "diagnosis", "pemeriksaan_observation")
    )
    remaining_screenings = con.execute(
        "SELECT COUNT(*) FROM skrining_demo WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    remaining_fhir = con.execute(
        "SELECT COUNT(*) FROM fhir_mentah"
    ).fetchone()[0]
    remaining_details = con.execute(
        "SELECT COUNT(*) FROM detail_resep WHERE resep_id=?", (prescription_id,)
    ).fetchone()[0]
    remaining_invoices = con.execute(
        "SELECT COUNT(*) FROM tagihan WHERE resep_id=?", (prescription_id,)
    ).fetchone()[0]
    stock_after = con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0]
    audit_entries = con.execute(
        """SELECT COUNT(*) FROM audit_log
           WHERE tabel_tujuan='pasien' AND aksi='DELETE' AND nilai_lama=?""",
        (str(pasien_id),),
    ).fetchone()[0]
    con.close()

    assert response.status_code == 302
    assert remaining == 0
    assert remaining_visits == 0
    assert remaining_prescriptions == 0
    assert remaining_clinical == 0
    assert remaining_screenings == 0
    assert remaining_fhir == 0
    assert remaining_details == 0
    assert remaining_invoices == 0
    assert stock_after == stock_before
    assert audit_entries == 1
    with client.session_transaction() as browser_session:
        assert "berhasil dihapus permanen" in browser_session["_flashes"][-1][1].lower()


def test_penghapusan_pasien_supabase_memanggil_purge_atomik(
    monkeypatch,
):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    queries = []

    class FakeResult:
        def __init__(self, row):
            self.row = row

        def fetchone(self):
            return self.row

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "FROM pasien" in query:
                return FakeResult({"id": 17, "no_rm": "RM0000101"})
            if "hard_delete_patient" in query:
                return FakeResult({"deleted": True})
            return FakeResult(None)

        def close(self):
            pass

        def rollback(self):
            pass

        def commit(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    with client.session_transaction(base_url="https://localhost") as browser_session:
        csrf_token = browser_session["csrf_token"]
    response = client.post(
        "/pasien/17/hapus",
        base_url="https://localhost",
        data={"csrf_token": csrf_token},
    )

    assert response.status_code == 302
    assert any("latihan.hard_delete_patient" in query for query, _ in queries)
    assert (
        "SELECT latihan.hard_delete_patient(?::bigint) AS deleted",
        (17,),
    ) in queries


def test_penghapusan_kunjungan_supabase_memanggil_purge_atomik(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    queries = []

    class FakeResult:
        def __init__(self, row):
            self.row = row

        def fetchone(self):
            return self.row

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "FROM kunjungan" in query:
                return FakeResult({
                    "id": 27,
                    "pasien_id": 17,
                    "tanggal": date(2026, 12, 8),
                })
            if "hard_delete_visit" in query:
                return FakeResult({"deleted": True})
            return FakeResult(None)

        def close(self):
            pass

        def rollback(self):
            pass

        def commit(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    with client.session_transaction(base_url="https://localhost") as browser_session:
        csrf_token = browser_session["csrf_token"]
    response = client.post(
        "/kunjungan/27/hapus",
        base_url="https://localhost",
        data={"csrf_token": csrf_token},
    )

    assert response.status_code == 302
    assert any("latihan.hard_delete_visit" in query for query, _ in queries)
    assert (
        "SELECT latihan.hard_delete_visit(?::bigint) AS deleted",
        (27,),
    ) in queries


def test_penghapusan_pasien_supabase_yang_gagal_dilaporkan(
    monkeypatch,
):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302

    class FakeResult:
        def __init__(self, row=None, rowcount=0):
            self.row = row
            self.rowcount = rowcount

        def fetchone(self):
            return self.row

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "FROM pasien" in query:
                return FakeResult({"id": 17, "no_rm": "RM0000101"})
            if "hard_delete_patient" in query:
                return FakeResult({"deleted": False})
            return FakeResult()

        def close(self):
            pass

        def rollback(self):
            pass

        def commit(self):
            raise AssertionError("Tidak boleh commit bila tidak ada baris terhapus")

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    with client.session_transaction(base_url="https://localhost") as browser_session:
        csrf_token = browser_session["csrf_token"]
    response = client.post(
        "/pasien/17/hapus",
        base_url="https://localhost",
        data={"csrf_token": csrf_token},
    )

    assert response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as browser_session:
        assert "penghapusan permanen pasien gagal" in browser_session["_flashes"][-1][1].lower()


def test_pendaftaran_nik_invalid(client):
    response = client.post("/pasien", data={
        "no_rm": "RM0000002",
        "nik": "123456789012345X",
        "nama": "Pasien Fiktif",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "PEREMPUAN",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Jalan Contoh",
    })
    assert b"NIK wajib 16 digit angka" in response.data
    assert b'name="nik"' not in response.data


def test_pendaftaran_nik_kosong_ditolak(client):
    response = client.post("/pasien", data={
        "no_rm": "RM0000002",
        "nama": "Pasien Fiktif",
        "tanggal_lahir": "1980-01-01",
        "jenis_kelamin": "PEREMPUAN",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Alamat Uji",
    })

    assert response.status_code == 200
    assert b"NIK wajib 16 digit angka" in response.data


def test_api_patient(client):
    response = client.post("/api/patients", json={
        "identifier": {"system": "https://example.test/rm", "value": "RM0000001"},
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    resource = con.execute(
        "SELECT jenis_resource FROM fhir_mentah WHERE jenis_resource='Patient'"
    ).fetchone()
    con.close()

    assert response.status_code == 201
    assert resource == ("Patient",)


def test_pendaftaran_bpjs_disimpan(client):
    client.post("/pasien", data={
        "no_rm": "RM0000002",
        "nik": "9999010101850002",
        "nama": "Siti Aminah (fiktif)",
        "tanggal_lahir": "1985-03-12",
        "jenis_kelamin": "PEREMPUAN",
        "cara_bayar": "BPJS",
        "bpjs": "9999000000002",
        "alamat": "Alamat Uji",
        "allergy_type": "unknown",
        "allergy_details": "",
        "disease_history_status": "unknown",
        "disease_history_name": "",
        "disease_history_details": "",
    })
    app_db = client.application.config["DATABASE"]
    con = sqlite3.connect(app_db)
    no_bpjs = con.execute(
        "SELECT no_bpjs FROM pasien WHERE nik='9999010101850002'"
    ).fetchone()[0]
    con.close()
    assert no_bpjs == "9999000000002"


def test_pasien_bpjs_tanpa_nomor_ditolak(client):
    response = client.post("/pasien", data={
        "no_rm": "RM0000003",
        "nik": "9999010101900003",
        "nama": "Pasien BPJS Fiktif",
        "tanggal_lahir": "1990-07-21",
        "jenis_kelamin": "LAKI-LAKI",
        "cara_bayar": "BPJS",
        "bpjs": "",
        "alamat": "Alamat Uji",
    })
    assert b"wajib memiliki nomor BPJS" in response.data


def test_kunjungan_menyimpan_dokter_dari_jadwal(client):
    _register_test_patient(client, "RM0000004", "9999010101800004")
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE nik='9999010101800004'"
    ).fetchone()[0]
    con.close()

    response = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "keluhan": "Pemeriksaan",
        "id_nakes": "1",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    doctor = con.execute(
        """SELECT doctor_name, id_nakes, nomor_antrean
           FROM kunjungan WHERE pasien_id=?""",
        (pasien_id,),
    ).fetchone()
    resource = con.execute(
        "SELECT jenis_resource FROM fhir_mentah WHERE jenis_resource='Encounter'"
    ).fetchone()
    con.close()

    assert response.status_code == 302
    assert doctor == ("dr. Maya Pratiwi (Fiktif)", 1, 1)
    assert resource == ("Encounter",)
    assert "panggil=" not in response.location


def test_pendaftaran_menampilkan_jam_praktik_dokter(client):
    response = client.get("/kunjungan?kode_poli=UMU&tanggal=2026-12-10")

    assert response.status_code == 200
    assert b"08:00-12:00" in response.data
    assert b"No. STR STR-FIKTIF-001" in response.data
    assert b"Lihat jadwal dokter" in response.data
    assert b"data-queue-call" not in response.data


def test_pendaftaran_memuat_jadwal_dokter_tanpa_query_per_jadwal(
    client, monkeypatch
):
    import app.routes as routes

    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    for doctor_id in range(100, 112):
        con.execute(
            """INSERT INTO tenaga_kesehatan (id_nakes, nama, profesi, kode_poli)
               VALUES (?, ?, 'Dokter', 'UMU')""",
            (doctor_id, f"Dokter Uji {doctor_id}"),
        )
        con.execute(
            """INSERT INTO jadwal_praktik
               (id_nakes, kode_poli, hari, jam_mulai, jam_selesai)
               VALUES (?, 'UMU', 'Senin', '09:00', '12:00')""",
            (doctor_id,),
        )
    con.commit()
    con.close()

    real_get_db = routes.get_db
    relevant_queries = []

    class TracedConnection:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, query, parameters=()):
            normalized = " ".join(query.lower().split())
            if any(
                marker in normalized
                for marker in (
                    "join jadwal_praktik j",
                    "from jadwal_perubahan",
                    "from kunjungan where tanggal=?",
                )
            ):
                relevant_queries.append(normalized)
            return self.connection.execute(query, parameters)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(
        routes,
        "get_db",
        lambda path, claims=None: TracedConnection(real_get_db(path, claims)),
    )

    response = client.get("/kunjungan?kode_poli=UMU&tanggal=2026-12-21")

    assert response.status_code == 200
    assert b"dr. Maya Pratiwi (Fiktif)" in response.data
    assert len(relevant_queries) == 1


def test_nomor_antrean_diurutkan_per_poli_dan_tanggal(client):
    assert _register_test_patient(client).status_code == 302
    assert _register_test_patient(
        client, "RM0000102", "9999010101800102"
    ).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id, pasien_id_lain = con.execute(
        """SELECT
             MAX(CASE WHEN no_rm='RM0000101' THEN id END),
             MAX(CASE WHEN no_rm='RM0000102' THEN id END)
           FROM pasien"""
    ).fetchone()
    con.close()

    appointments = [
        ("UMU", "2026-12-07", pasien_id),
        ("UMU", "2026-12-07", pasien_id_lain),
        ("GIG", "2026-12-07", pasien_id),
        ("UMU", "2026-12-08", pasien_id),
    ]
    for clinic_code, visit_date, patient_id in appointments:
        response = client.post("/kunjungan", data={
            "pasien_id": str(patient_id),
            "kode_poli": clinic_code,
            "tanggal": visit_date,
            "keluhan": "Pemeriksaan",
        })
        assert response.status_code == 302

    con = sqlite3.connect(client.application.config["DATABASE"])
    queue_numbers = con.execute(
        """SELECT kode_poli, tanggal, nomor_antrean
           FROM kunjungan
           ORDER BY tanggal, kode_poli, nomor_antrean"""
    ).fetchall()
    con.close()

    assert queue_numbers == [
        ("GIG", "2026-12-07", 1),
        ("UMU", "2026-12-07", 1),
        ("UMU", "2026-12-07", 2),
        ("UMU", "2026-12-08", 1),
    ]
    response = client.get("/kunjungan")
    assert b"UMU-002" in response.data


def test_kunjungan_menolak_pendaftaran_ganda_pasien_pada_hari_yang_sama(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.close()

    for _ in range(2):
        response = client.post("/kunjungan", data={
            "pasien_id": str(pasien_id),
            "kode_poli": "UMU",
            "tanggal": "2026-12-07",
            "keluhan": "Pemeriksaan",
        })
    con = sqlite3.connect(client.application.config["DATABASE"])
    visits = con.execute(
        """SELECT COUNT(*) FROM kunjungan
           WHERE pasien_id=? AND kode_poli='UMU' AND tanggal='2026-12-07'""",
        (pasien_id,),
    ).fetchone()[0]
    con.close()

    assert response.status_code == 200
    assert b"Pasien sudah terdaftar" in response.data
    assert visits == 1


def test_mengubah_poli_kunjungan_memindahkan_nomor_antrean(client):
    assert _register_test_patient(client).status_code == 302
    assert _register_test_patient(
        client, "RM0000102", "9999010101800102"
    ).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id, pasien_id_lain = con.execute(
        """SELECT
             MAX(CASE WHEN no_rm='RM0000101' THEN id END),
             MAX(CASE WHEN no_rm='RM0000102' THEN id END)
           FROM pasien"""
    ).fetchone()
    con.close()

    response = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "keluhan": "Pemeriksaan",
    })
    response = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id_lain),
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "keluhan": "Pemeriksaan",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    visit_id = con.execute(
        "SELECT MAX(id) FROM kunjungan WHERE pasien_id=?", (pasien_id_lain,)
    ).fetchone()[0]
    con.close()
    response = client.post(f"/kunjungan/{visit_id}/edit", data={
        "tanggal": "2026-12-07",
        "kode_poli": "GIG",
        "id_nakes": "2",
        "keluhan": "Pemeriksaan",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    queue = con.execute(
        "SELECT kode_poli, nomor_antrean FROM kunjungan WHERE id=?",
        (visit_id,),
    ).fetchone()
    con.close()

    assert response.status_code == 302
    assert queue == ("GIG", 1)


def test_pendaftaran_menampilkan_sisa_kuota_dan_menghitung_otomatis(client):
    response = client.get("/kunjungan?kode_poli=UMU&tanggal=2026-12-10")

    assert response.status_code == 200
    assert b"dr. Maya Pratiwi (Fiktif)" in response.data
    assert b"Sisa kuota 40" in response.data


def test_pendaftaran_memberi_notifikasi_jika_tidak_ada_dokter(client):
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        "UPDATE jadwal_praktik SET status='Nonaktif' WHERE kode_poli='UMU'"
    )
    con.commit()
    con.close()

    response = client.get("/kunjungan?kode_poli=UMU&tanggal=2026-12-10")

    assert response.status_code == 200
    assert b'role="alert">Tidak ada dokter tersedia' in response.data
    assert b'Simpan pendaftaran</button>' in response.data
    assert b'disabled>Simpan pendaftaran</button>' in response.data


def test_kunjungan_menolak_dokter_di_luar_jadwal(client):
    _register_test_patient(client, "RM0000005", "9999010101800005")
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE nik='9999010101800005'"
    ).fetchone()[0]
    con.close()

    response = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "GIG",
        "tanggal": "2026-12-07",
        "keluhan": "Pemeriksaan",
        "id_nakes": "1",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    assigned = con.execute(
        "SELECT id_nakes FROM kunjungan WHERE pasien_id=?", (pasien_id,)
    ).fetchone()
    con.close()

    assert response.status_code == 302
    assert assigned == (2,)


def test_pendaftaran_memilih_dokter_dengan_kuota_paling_longgar(client):
    _register_test_patient(client, "RM0000007", "9999010101800007")
    _register_test_patient(client, "RM0000008", "9999010101800008")
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        """INSERT INTO tenaga_kesehatan (id_nakes, nama, profesi, kode_poli)
           VALUES (4, 'dr. Dokter Cadangan (Fiktif)', 'Dokter', 'UMU')"""
    )
    con.execute(
        """INSERT INTO jadwal_praktik
           (id_nakes, kode_poli, hari, jam_mulai, jam_selesai)
           VALUES (4, 'UMU', 'Senin', '09:00', '12:00')"""
    )
    patient_ids = [
        row[0] for row in con.execute(
            "SELECT id FROM pasien WHERE nik IN (?, ?) ORDER BY nik",
            ("9999010101800007", "9999010101800008"),
        ).fetchall()
    ]
    con.commit()
    con.close()

    for patient_id in patient_ids:
        response = client.post("/kunjungan", data={
            "pasien_id": str(patient_id),
            "kode_poli": "UMU",
            "tanggal": "2026-12-07",
            "keluhan": "Pemeriksaan",
        })
        assert response.status_code == 302

    con = sqlite3.connect(client.application.config["DATABASE"])
    assignments = con.execute(
        """SELECT id_nakes FROM kunjungan
           WHERE pasien_id IN (?, ?) ORDER BY id""",
        patient_ids,
    ).fetchall()
    con.close()

    assert assignments == [(1,), (4,)]


def test_admin_dapat_menambahkan_jadwal_dokter(client):
    response = client.get("/admin/schedules")
    assert response.status_code == 200
    assert b"Jadwal Dokter" in response.data
    assert b"dr. Maya Pratiwi (Fiktif)" in response.data

    response = client.post("/admin/schedules", data={
        "id_nakes": "1",
        "kode_poli": "UMU",
        "hari": "Senin",
        "jam_mulai": "13:00",
        "jam_selesai": "14:00",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    schedule = con.execute(
        """SELECT jam_mulai, jam_selesai FROM jadwal_praktik
           WHERE id_nakes=1 AND kode_poli='UMU' AND hari='Senin'
             AND jam_mulai='13:00:00'"""
    ).fetchone()
    con.close()

    assert response.status_code == 302
    assert schedule == ("13:00:00", "14:00:00")


def test_admin_dapat_mengedit_jadwal_postgres_dengan_waktu_di_riwayat(
    client, monkeypatch
):
    import json
    from datetime import time

    import app.schedule_management
    from app.models import PostgresConnection

    columns = (
        "id_jadwal", "id_nakes", "kode_poli", "hari", "jam_mulai",
        "jam_selesai", "jenis_dokter", "durasi_pelayanan", "kuota_pasien",
        "status", "keterangan", "ruang_praktik", "updated_at",
    )
    old_schedule = {
        "id_jadwal": 5,
        "id_nakes": 1,
        "kode_poli": "UMU",
        "hari": "Senin",
        "jam_mulai": time(8, 0),
        "jam_selesai": time(12, 0),
        "jenis_dokter": "Dokter Umum",
        "durasi_pelayanan": 15,
        "kuota_pasien": 40,
        "status": "Aktif",
        "keterangan": "",
        "ruang_praktik": "",
        "updated_at": None,
    }
    history_rows = []

    class Result:
        def __init__(self, rows):
            self.rows = rows
            self.rowcount = 1

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def fetchall(self):
            return self.rows

    class FakeDatabase:
        def execute(self, query, parameters=()):
            normalized = " ".join(query.lower().split())
            if "information_schema.columns" in normalized:
                return Result([{"column_name": column} for column in columns])
            if "information_schema.tables" in normalized:
                return Result([{"exists": 1}])
            if "from tenaga_kesehatan" in normalized:
                return Result([{"id_nakes": 1}])
            if "from poli" in normalized:
                return Result([{"exists": 1}])
            if normalized.startswith("select 1 from jadwal_praktik"):
                return Result([])
            if normalized.startswith("select * from jadwal_praktik"):
                return Result([old_schedule])
            if normalized.startswith("update jadwal_praktik"):
                return Result([])
            if normalized.startswith("insert into riwayat_jadwal"):
                history_rows.append(parameters)
                return Result([])
            raise AssertionError(query)

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(
        app.schedule_management,
        "get_db",
        lambda *args: PostgresConnection(FakeDatabase()),
    )
    response = client.post(
        "/admin/schedules/5/edit",
        data={
            "id_nakes": "1",
            "kode_poli": "UMU",
            "hari": "Senin",
            "jam_mulai": "13:00",
            "jam_selesai": "14:00",
            "jenis_dokter": "Dokter Umum",
            "durasi_pelayanan": "15",
            "kuota_pasien": "40",
            "status": "Aktif",
        },
    )

    assert response.status_code == 302
    assert len(history_rows) == 1
    new_values = json.loads(history_rows[0][2])
    assert new_values["jam_mulai"] == "13:00:00"
    assert new_values["jam_selesai"] == "14:00:00"


def test_pendaftaran_menolak_kunjungan_ketika_kuota_jadwal_habis(client):
    assert _register_test_patient(client).status_code == 302
    assert _register_test_patient(
        client, "RM0000102", "9999010101800102"
    ).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id, pasien_id_lain = con.execute(
        """SELECT
             MAX(CASE WHEN no_rm='RM0000101' THEN id END),
             MAX(CASE WHEN no_rm='RM0000102' THEN id END)
           FROM pasien"""
    ).fetchone()
    con.execute(
        "UPDATE jadwal_praktik SET kuota_pasien=1 WHERE id_nakes=1 AND hari='Senin'"
    )
    con.commit()
    con.close()

    first = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "UMU",
        "tanggal": "2026-12-14",
        "keluhan": "Pemeriksaan",
        "id_nakes": "1",
    })
    second = client.post("/kunjungan", data={
        "pasien_id": str(pasien_id_lain),
        "kode_poli": "UMU",
        "tanggal": "2026-12-14",
        "keluhan": "Kontrol",
        "id_nakes": "1",
    })

    assert first.status_code == 302
    assert second.status_code == 200
    assert b"Kuota penuh" in second.data


def test_admin_menolak_jadwal_dokter_yang_tumpang_tindih(client):
    response = client.post("/admin/schedules", data={
        "id_nakes": "1",
        "kode_poli": "UMU",
        "hari": "Senin",
        "jam_mulai": "11:00",
        "jam_selesai": "13:00",
    })

    assert response.status_code == 400
    assert b"bertabrakan" in response.data


def test_dokter_tidak_dapat_membuka_halaman_jadwal(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302

    response = client.get("/admin/schedules", base_url="https://localhost")

    assert response.status_code == 403


def test_petugas_pendaftaran_dapat_melihat_jadwal_tanpa_mengelolanya(
    client, monkeypatch
):
    import app.schedule_management

    database = client.application.config["DATABASE"]

    def open_test_db(_database, _claims):
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    monkeypatch.setattr(app.schedule_management, "get_db", open_test_db)
    remote_client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302

    response = remote_client.get("/admin/schedules", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Jadwal Praktik Terdaftar" in response.data
    assert b"dr. Maya Pratiwi (Fiktif)" in response.data
    assert b">Jadwal Dokter</span>" in response.data
    assert b"Halaman ini hanya untuk melihat jadwal" in response.data
    assert b"name=\"jam_mulai\"" not in response.data

    with remote_client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]
    response = remote_client.post(
        "/admin/schedules",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "id_nakes": "1",
            "kode_poli": "UMU",
            "hari": "Kamis",
            "jam_mulai": "13:00",
            "jam_selesai": "14:00",
        },
    )

    assert response.status_code == 403


def test_pemeriksaan_menyimpan_skrining_dan_observation_fhir(client):
    _register_test_patient(client, "RM0000006", "9999010101800006")
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE nik='9999010101800006'"
    ).fetchone()[0]
    con.close()
    client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "UMU",
        "tanggal": "2026-12-07",
        "keluhan": "Pemeriksaan",
        "id_nakes": "1",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    kunjungan_id = con.execute(
        "SELECT id FROM kunjungan WHERE pasien_id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    response = client.post("/pemeriksaan", data={
        "kunjungan_id": str(kunjungan_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Keluhan ringan",
        "objektif_fisik": "Tidak ada temuan bermakna",
        "kode_icd": "J06.9",
        "nama_diagnosis": "ISPA, tidak spesifik",
        "assessment": "Kondisi stabil",
        "plan": "Istirahat",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    screening = con.execute(
        """SELECT sistolik, diastolik, tinggi_cm, merokok, id_petugas
           FROM skrining_demo WHERE no_rm='RM0000006'"""
    ).fetchone()
    observation_count = con.execute(
        "SELECT COUNT(*) FROM fhir_mentah WHERE jenis_resource='Observation'"
    ).fetchone()[0]
    con.close()

    assert response.status_code == 200
    assert screening == (120, 80, 170, 0, 1)
    assert observation_count == 5


def test_pemeriksaan_menolak_catatan_soap_yang_tidak_lengkap(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-09', 'Kontrol', 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.commit()
    con.close()

    response = client.post("/pemeriksaan", data={
        "kunjungan_id": str(kunjungan_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Keluhan",
        "assessment": "Stabil",
        "plan": "Kontrol ulang",
        "kode_icd": "J06.9",
        "nama_diagnosis": "ISPA, tidak spesifik",
    })

    assert response.status_code == 200
    assert b"Hasil pemeriksaan fisik" in response.data
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT COUNT(*) FROM pemeriksaan WHERE kunjungan_id=?",
        (kunjungan_id,),
    ).fetchone()[0] == 0
    con.close()


def test_pemeriksaan_dapat_memproses_kunjungan_dokter_legacy(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    cursor = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, status)
           VALUES (?, 'UMU', '2026-12-14', 'Kontrol', ?, 'planned')""",
        (pasien_id, "dr. Maya Pratiwi (Fiktif)"),
    )
    kunjungan_id = cursor.lastrowid
    con.commit()
    con.close()

    response = client.get("/pemeriksaan?kunjungan_id={}".format(kunjungan_id))
    assert response.status_code == 200
    assert b"RM0000101 - Pasien Uji" in response.data

    response = client.post("/pemeriksaan", data={
        "kunjungan_id": str(kunjungan_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Kontrol",
        "objektif_fisik": "Pemeriksaan dalam batas wajar",
        "kode_icd": "J06.9",
        "nama_diagnosis": "ISPA, tidak spesifik",
        "assessment": "Stabil",
        "plan": "Kontrol ulang",
    })

    con = sqlite3.connect(client.application.config["DATABASE"])
    screening = con.execute(
        "SELECT id_petugas FROM skrining_demo WHERE no_rm='RM0000101'"
    ).fetchone()
    visit_status = con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (kunjungan_id,)
    ).fetchone()
    con.close()

    assert response.status_code == 200
    assert b"Pemeriksaan SOAP, diagnosis, dan tindakan berhasil disimpan." in response.data
    assert screening == (1,)
    assert visit_status == ("finished",)


def test_poli_gigi_menggunakan_kode_diagnosis_icd10(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.close()
    client.post("/kunjungan", data={
        "pasien_id": str(pasien_id),
        "kode_poli": "GIG",
        "tanggal": "2026-12-07",
        "keluhan": "Sakit gigi",
        "id_nakes": "2",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    kunjungan_id = con.execute(
        "SELECT id FROM kunjungan WHERE pasien_id=?", (pasien_id,)
    ).fetchone()[0]
    con.close()

    examination = {
        "kunjungan_id": str(kunjungan_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Sakit gigi",
        "objektif_fisik": "Karies pada gigi geraham",
        "assessment": "Pemeriksaan gigi",
        "plan": "Tindak lanjut",
    }
    response = client.post("/pemeriksaan", data={
        **examination,
        "kode_icd": "23.2",
        "nama_diagnosis": "Penambalan gigi",
    })
    assert response.status_code == 200
    assert b"Pilih kode diagnosis ICD-10 dari master" in response.data

    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT COUNT(*) FROM pemeriksaan WHERE kunjungan_id=?",
        (kunjungan_id,),
    ).fetchone()[0] == 0
    con.close()

    response = client.post("/pemeriksaan", data={
        **examination,
        "kode_icd": "K02.1",
        "nama_diagnosis": "Karies dentin",
    })
    con = sqlite3.connect(client.application.config["DATABASE"])
    diagnosis = con.execute(
        "SELECT kode_icd, nama_diagnosis FROM diagnosis WHERE kunjungan_id=?",
        (kunjungan_id,),
    ).fetchone()
    con.close()

    assert response.status_code == 200
    assert diagnosis == ("K02.1", "Karies dentin")


def test_katalog_diagnosis_lengkap_tersedia_di_semua_poli(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kia_visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, id_nakes, nomor_antrean, status)
           VALUES (?, 'KIA', '2026-12-09', 'Kontrol', 1, 1, 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    umum_visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, id_nakes, nomor_antrean, status)
           VALUES (?, 'UMU', '2026-12-09', 'Kontrol', 1, 1, 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.commit()
    con.close()

    def examination(visit_id, code, name):
        return client.post("/pemeriksaan", data={
            "kunjungan_id": str(visit_id),
            "tekanan_sistolik": "120",
            "tekanan_diastolik": "80",
            "suhu": "36.7",
            "berat": "60",
            "tinggi": "170",
            "merokok": "0",
            "subjektif": "Keluhan",
            "objektif_fisik": "Pemeriksaan dalam batas wajar",
            "kode_icd": code,
            "nama_diagnosis": name,
            "assessment": "Stabil",
            "plan": "Kontrol",
        })

    kia_page = client.get(f"/pemeriksaan?kunjungan_id={kia_visit_id}")
    kia_select = re.search(
        rb'<select name="kode_icd".*?</select>', kia_page.data, re.DOTALL
    ).group()
    assert b'value="J06.9"' in kia_select
    assert b'value="I50.0"' not in kia_select
    assert b'value="K02.1"' not in kia_select
    assert b"Poli KIA (KIA)" in kia_page.data
    assert b"Antrean KIA-001" in kia_page.data
    assert b"Master diagnosis: Poli KIA \xc2\xb7 35 kode tersedia." in kia_page.data

    umum_page = client.get(f"/pemeriksaan?kunjungan_id={umum_visit_id}")
    umum_select = re.search(
        rb'<select name="kode_icd".*?</select>', umum_page.data, re.DOTALL
    ).group()
    assert b'value="I50.0"' in umum_select
    assert b"Master diagnosis: Poli Umum \xc2\xb7 41 kode tersedia." in umum_page.data
    assert b'value="K02.1"' not in umum_select
    assert b'value="K02.9"' in umum_select

    kia_response = examination(
        kia_visit_id, "I50.0", "Gagal jantung kongestif"
    )
    assert b"Pilih kode diagnosis ICD-10 dari master" in kia_response.data
    assert examination(
        kia_visit_id, "J06.9", "Karies gigi"
    ).status_code == 200
    con = sqlite3.connect(client.application.config["DATABASE"])
    kia_diagnosis = con.execute(
        "SELECT kode_icd, nama_diagnosis FROM diagnosis WHERE kunjungan_id=?",
        (kia_visit_id,),
    ).fetchone()
    con.close()
    assert kia_diagnosis == ("J06.9", "ISPA")
    assert examination(
        umum_visit_id, "I50.0", "Gagal jantung kongestif"
    ).status_code == 200


def test_api_encounter_dan_observation(client):
    client.post("/api/patients", json={
        "identifier": {"system": "https://example.test/rm", "value": "RM0000004"},
    })
    encounter = client.get("/api/encounters")
    observation = client.get("/api/observations")
    assert encounter.status_code == 200
    assert observation.status_code == 200


def test_halaman_resep_dan_api_condition(client):
    response_resep = client.get("/resep")
    response_condition = client.get("/api/conditions")
    assert response_resep.status_code == 200
    assert b"Resep dan Penyerahan Obat" in response_resep.data
    assert response_condition.status_code == 200


def test_dokter_dapat_membuat_resep_dengan_hasil_postgres_dict(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    class FakeResult:
        def __init__(self, row=None):
            self.row = row
            self.rowcount = 1

        def fetchone(self):
            return self.row

        def fetchall(self):
            return []

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "FROM kunjungan k" in query:
                return FakeResult({
                    "id": 1,
                    "status": "finished",
                    "doctor_name": "dr. Dokter Uji",
                    "pasien_id": 41,
                    "cara_bayar": "UMUM",
                    "has_examination": True,
                    "has_diagnosis": True,
                })
            if "FROM resep" in query and "LIMIT 1" in query:
                return FakeResult()
            if "SELECT kode_obat, stok, harga_satuan" in query:
                return FakeResult({
                    "kode_obat": "OB001",
                    "stok": 100,
                    "harga_satuan": 500,
                    "nama_obat": "Parasetamol",
                    "kekuatan": "500 mg",
                    "satuan": "tablet",
                })
            if "SELECT COUNT(*)+1 AS next_number" in query:
                return FakeResult({"next_number": 1})
            if "INSERT INTO resep" in query:
                return FakeResult({"id": 1})
            if "INSERT INTO detail_resep" in query:
                return FakeResult({"id": 1})
            if "AS total" in query:
                return FakeResult({"total": 5000})
            return FakeResult()

        def commit(self):
            pass

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/resep",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "kunjungan_id": "1",
            "kode_obat": "OB001",
            "jumlah": "10",
            "aturan_pakai": "3 x 1 sesudah makan",
        },
    )

    assert response.status_code == 302


def test_resep_hanya_menampilkan_kunjungan_yang_lengkap(client):
    assert _register_test_patient(client).status_code == 302
    assert _register_test_patient(
        client, "RM0000102", "9999010101800102"
    ).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.execute(
        "UPDATE pasien SET nama='Pasien Terjadwal' WHERE no_rm='RM0000101'"
    )
    con.execute(
        "UPDATE pasien SET nama='Pasien Selesai' WHERE no_rm='RM0000102'"
    )
    pasien_terjadwal = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    pasien_selesai = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000102'"
    ).fetchone()[0]
    con.executemany(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', ?, 'Kontrol', ?)""",
        [
            (pasien_terjadwal, "2026-12-09", "planned"),
            (pasien_selesai, "2026-12-08", "finished"),
        ],
    )
    finished_visit = con.execute(
        "SELECT id FROM kunjungan WHERE pasien_id=?", (pasien_selesai,)
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Keluhan', 'Stabil', 'Diagnosis klinis', 'Terapi', '2026-12-08')""",
        (finished_visit,),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'R51', 'Sakit kepala')""",
        (finished_visit,),
    )
    con.commit()
    planned_visit = con.execute(
        "SELECT id FROM kunjungan WHERE pasien_id=?", (pasien_terjadwal,)
    ).fetchone()[0]
    con.close()

    blocked_response = client.post("/resep", data={
        "kunjungan_id": str(planned_visit),
        "kode_obat": "OB001",
        "jumlah": "1",
        "aturan_pakai": "1 x 1",
    })
    assert b"Selesaikan pemeriksaan sebelum membuat resep." in blocked_response.data

    response = client.get("/resep")

    assert response.status_code == 200
    assert b"Pasien Selesai" in response.data
    assert b"Pasien Terjadwal" not in response.data
    assert b"2026-12-08" in response.data


def test_resep_mengurangi_stok_dan_farmasi_menambah_stok(client):
    assert _register_test_patient(client).status_code == 302
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    cursor = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-09', 'Demam', 'finished')""",
        (pasien_id,),
    )
    kunjungan_id = cursor.lastrowid
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Demam', 'Stabil', 'Demam', 'Istirahat', '2026-12-09')""",
        (kunjungan_id,),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'R50.9', 'Demam, tidak spesifik')""",
        (kunjungan_id,),
    )
    con.execute(
        "UPDATE obat SET stok=100, harga_satuan=1250 WHERE kode_obat='OB001'"
    )
    con.execute(
        "UPDATE obat SET stok=100, harga_satuan=300 WHERE kode_obat='OB002'"
    )
    con.commit()
    con.close()


    response = client.post("/resep", data={
        "kunjungan_id": str(kunjungan_id),
        "kode_obat": ["OB001", "OB002"],
        "jumlah": ["10", "5"],
        "dosis": ["1", "1"],
        "frekuensi": ["3", "2"],
        "aturan_pakai": ["3 x 1 sesudah makan", "2 x 1 sesudah makan"],
    })
    assert response.status_code == 302

    con = sqlite3.connect(database)
    assert con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0] == 90
    assert con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB002'"
    ).fetchone()[0] == 95
    resep_id = con.execute(
        "SELECT id FROM resep WHERE kunjungan_id=?", (kunjungan_id,)
    ).fetchone()[0]
    assert con.execute(
        "SELECT COUNT(*) FROM detail_resep WHERE resep_id=?", (resep_id,)
    ).fetchone()[0] == 2
    assert con.execute(
        "SELECT jumlah_tagihan FROM tagihan WHERE resep_id=?", (resep_id,)
    ).fetchone()[0] == 14000
    con.close()

    medication_request = client.get("/api/medication-requests").get_json()
    assert len(medication_request["entry"]) == 2
    request_resource = next(
        entry["resource"] for entry in medication_request["entry"]
        if entry["resource"]["medicationCodeableConcept"]["coding"][0]["code"] == "OB001"
    )
    assert request_resource["resourceType"] == "MedicationRequest"
    assert request_resource["status"] == "active"
    assert request_resource["subject"]["reference"].startswith("Patient/")
    assert request_resource["encounter"]["reference"] == f"Encounter/E-{kunjungan_id:04d}"
    assert request_resource["dosageInstruction"][0]["timing"]["repeat"]["frequency"] == 3
    assert request_resource["dispenseRequest"]["quantity"]["value"] == 10

    client.post(f"/resep/{resep_id}/serahkan")
    con = sqlite3.connect(database)
    assert con.execute("SELECT status FROM resep WHERE id=?", (resep_id,)).fetchone()[0] == "sedang_disiapkan"
    con.execute(
        "UPDATE tagihan SET status='lunas', jumlah_bayar=14000 WHERE resep_id=?",
        (resep_id,),
    )
    con.commit()
    con.close()
    client.post(f"/resep/{resep_id}/serahkan")
    con = sqlite3.connect(database)
    assert con.execute("SELECT status FROM resep WHERE id=?", (resep_id,)).fetchone()[0] == "diserahkan"
    con.close()
    medication_request = client.get("/api/medication-requests").get_json()
    assert medication_request["entry"][0]["resource"]["status"] == "completed"

    response = client.post(
        "/obat/OB001/tambah-stok",
        data={"jumlah_tambah": "25"},
    )
    assert response.status_code == 302

    con = sqlite3.connect(database)
    assert con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()[0] == 115
    con.close()


def test_farmasi_dapat_mencetak_resep_dengan_semua_obat(client):
    assert _register_test_patient(client).status_code == 302
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, doctor_name, status)
           VALUES (?, 'UMU', '2026-12-09', 'dr. Dokter Uji', 'finished')""",
        (pasien_id,),
    ).lastrowid
    resep_id = con.execute(
        """INSERT INTO resep
           (nomor_resep, kunjungan_id, tanggal, status, dibuat_oleh)
           VALUES ('RSP-CETAK-001', ?, '2026-12-09', 'dikirim', 'dr. Dokter Uji')""",
        (visit_id,),
    ).lastrowid
    con.executemany(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, dosis, frekuensi, aturan_pakai)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (resep_id, "OB001", 10, "1", 3, "3 x 1 sesudah makan"),
            (resep_id, "OB002", 5, "1", 2, "2 x 1 sesudah makan"),
        ],
    )
    con.execute(
        "INSERT INTO clinic_settings (key, value) VALUES ('nama', 'Klinik Uji')"
    )
    con.commit()
    con.close()

    response = client.get(f"/resep/{resep_id}/cetak")
    assert response.status_code == 200
    assert b"Klinik Uji" in response.data
    assert b"RSP-CETAK-001" in response.data
    assert b"Parasetamol" in response.data
    assert b"Amoksisilin" in response.data

    pharmacy_page = client.get("/resep")
    assert b"Cetak resep" in pharmacy_page.data
    assert f"/resep/{resep_id}/cetak".encode() in pharmacy_page.data


def test_resep_berikutnya_menggunakan_nomor_yang_sama_dalam_kunjungan(client):
    assert _register_test_patient(
        client, "RM0000210", "9999010101800210"
    ).status_code == 302
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000210'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', ?, 'Demam', 'finished') RETURNING id""",
        (pasien_id, date.today().isoformat()),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Demam', 'Stabil', 'Demam', 'Istirahat', ?)""",
        (kunjungan_id, date.today().isoformat()),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'R50.9', 'Demam')""",
        (kunjungan_id,),
    )
    con.execute(
        "UPDATE obat SET stok=20, harga_satuan=1250 WHERE kode_obat='OB001'"
    )
    con.execute(
        "UPDATE obat SET stok=20, harga_satuan=300 WHERE kode_obat='OB002'"
    )
    con.commit()
    con.close()

    for code, quantity in (("OB001", "2"), ("OB002", "3")):
        response = client.post("/resep", data={
            "kunjungan_id": str(kunjungan_id),
            "kode_obat": code,
            "jumlah": quantity,
            "aturan_pakai": "1 x 1",
        })
        assert response.status_code == 302

    con = sqlite3.connect(database)
    prescriptions = con.execute(
        "SELECT id, nomor_resep FROM resep WHERE kunjungan_id=?",
        (kunjungan_id,),
    ).fetchall()
    details = con.execute(
        """SELECT COUNT(*), SUM(jumlah) FROM detail_resep
           WHERE resep_id=?""",
        (prescriptions[0][0],),
    ).fetchone()
    invoice_total = con.execute(
        "SELECT jumlah_tagihan FROM tagihan WHERE resep_id=?",
        (prescriptions[0][0],),
    ).fetchone()[0]
    fhir_ids = [
        row[0] for row in con.execute(
            """SELECT json_extract(isi, '$.id') FROM fhir_mentah
               WHERE jenis_resource='MedicationRequest'"""
        ).fetchall()
    ]
    con.close()

    assert len(prescriptions) == 1
    assert details == (2, 5)
    assert invoice_total == 3400
    assert len(fhir_ids) == len(set(fhir_ids)) == 2


def test_resep_bpjs_otomatis_ditanggung_tanpa_tagihan_kasir(client):
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    pasien_id = con.execute(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar,
            no_bpjs, alamat)
           VALUES ('RM0000300', '9999010101800300', 'Pasien BPJS',
                   '1980-01-01', 'LAKI-LAKI', 'BPJS', '1234567890123', 'Alamat')
           RETURNING id"""
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', ?, 'Demam', 'finished') RETURNING id""",
        (pasien_id, date.today().isoformat()),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal)
           VALUES (?, 'Demam', 'Stabil', 'Demam', 'Istirahat', ?)""",
        (kunjungan_id, date.today().isoformat()),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'R50.9', 'Demam')""",
        (kunjungan_id,),
    )
    con.execute(
        "UPDATE obat SET stok=10, harga_satuan=2500 WHERE kode_obat='OB001'"
    )
    con.commit()
    con.close()

    response = client.post("/resep", data={
        "kunjungan_id": str(kunjungan_id),
        "kode_obat": "OB001",
        "jumlah": "2",
        "aturan_pakai": "1 x 1",
    })

    con = sqlite3.connect(database)
    invoice = con.execute(
        """SELECT t.status, t.jumlah_bayar, t.metode_pembayaran
           FROM tagihan t JOIN resep r ON r.id=t.resep_id
           WHERE r.kunjungan_id=?""",
        (kunjungan_id,),
    ).fetchone()
    resep_id = con.execute(
        "SELECT id FROM resep WHERE kunjungan_id=?", (kunjungan_id,)
    ).fetchone()[0]
    con.close()
    assert response.status_code == 302
    assert invoice == ("lunas", 0.0, "BPJS")
    billing_page = client.get("/billing")
    assert b"RSP-" not in billing_page.data

    client.post(f"/resep/{resep_id}/serahkan")
    client.post(f"/resep/{resep_id}/serahkan")
    con = sqlite3.connect(database)
    assert con.execute(
        "SELECT status FROM resep WHERE id=?", (resep_id,)
    ).fetchone()[0] == "diserahkan"
    con.close()


def test_status_kunjungan_mengikuti_tahapan_pemeriksaan(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-09', 'Kontrol', 'planned')
           RETURNING id""",
        (pasien_id,),
    ).fetchone()[0]
    con.commit()
    con.close()

    response = client.post(
        f"/kunjungan/{kunjungan_id}/status",
        data={"action": "start_initial_exam"},
    )
    assert response.status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (kunjungan_id,)
    ).fetchone()[0] == "initial_exam"
    con.close()

    client.post(
        f"/kunjungan/{kunjungan_id}/status",
        data={"action": "start_exam"},
    )
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (kunjungan_id,)
    ).fetchone()[0] == "initial_exam"
    con.execute(
        "UPDATE kunjungan SET status='waiting_doctor' WHERE id=?",
        (kunjungan_id,),
    )
    con.commit()
    con.close()

    response = client.post(
        f"/kunjungan/{kunjungan_id}/status",
        data={"action": "start_exam"},
    )
    assert response.status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (kunjungan_id,)
    ).fetchone()[0] == "in_progress"
    con.close()


def test_dokter_memulai_kunjungan_terjadwal_dalam_cakupan_akun(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if query.startswith("SELECT id, status FROM kunjungan"):
                return _FakeResult([{"id": 41, "status": "waiting_doctor"}])
            result = _FakeResult([])
            result.rowcount = 1
            return result

        def commit(self):
            pass

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/kunjungan/41/status",
        base_url="https://localhost",
        data={"csrf_token": csrf, "action": "start_exam"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith(
        "/pemeriksaan?kunjungan_id=41&open_exam=1"
    )
    assert queries[0][1] == (41, "dr. Dokter Uji")
    assert "doctor_name=?" in queries[0][0]
    assert "UPDATE kunjungan SET status=?" in queries[1][0]
    assert queries[1][1] == ("in_progress", 41, "waiting_doctor")


def test_dokter_dapat_melanjutkan_kunjungan_status_lama(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            return _FakeResult([{"id": 41, "status": "sedang diperiksa"}])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/kunjungan/41/status",
        base_url="https://localhost",
        data={"csrf_token": csrf, "action": "start_exam"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith(
        "/pemeriksaan?kunjungan_id=41&open_exam=1"
    )
    assert len(queries) == 1


def test_dokter_diberi_tahu_triase_perawat_harus_selesai_dulu(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if query.startswith("SELECT id, status FROM kunjungan"):
                return _FakeResult([{"id": 41, "status": "planned"}])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/kunjungan/41/status",
        base_url="https://localhost",
        data={"csrf_token": csrf, "action": "start_exam"},
    )
    with client.session_transaction(base_url="https://localhost") as login_session:
        flashes = login_session.get("_flashes", [])

    assert response.status_code == 302
    assert any("Perawat harus menyimpan triase" in message for _, message in flashes)
    assert not any("UPDATE kunjungan SET status=?" in query for query, _ in queries)


def test_pemeriksaan_dokter_menampilkan_kunjungan_baru_dan_tombol_mulai(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "SELECT k.id, TRIM(k.kode_poli)" in query:
                assert parameters[-1] == "dr. Dokter Uji"
                return _FakeResult([{
                    "id": 41,
                    "kode_poli": "KIA",
                    "status": "Menunggu",
                    "nomor_antrean": 2,
                    "nama_poli": "Poli KIA",
                    "no_rm": "RM0000041",
                    "nama": "Pasien Uji",
                }])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/pemeriksaan", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Pasien Uji" in response.data
    assert b"Mulai Periksa" in response.data
    assert b'name="tekanan_sistolik"' not in response.data
    assert b'data-poli="KIA"' in response.data
    assert "waiting_doctor" in queries[0][1]


def test_pemeriksaan_dokter_menampilkan_alergi_dan_riwayat_penyakit(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "SELECT k.id, TRIM(k.kode_poli)" in query:
                return _FakeResult([{
                    "id": 41,
                    "kode_poli": "UMU",
                    "status": "in_progress",
                    "nomor_antrean": 2,
                    "nama_poli": "Poli Umum",
                    "no_rm": "RM0000041",
                    "nama": "Pasien Uji",
                    "triage_subjektif": "Keluhan triase",
                    "triage_objektif": "Hasil triase",
                    "allergy_type": "food",
                    "allergy_details": "Kacang menyebabkan gatal",
                    "disease_history_status": "yes",
                    "disease_history_name": "Asma",
                    "disease_history_details": "Menggunakan inhaler",
                }])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/pemeriksaan", base_url="https://localhost")

    assert response.status_code == 200
    assert b"<h4>Riwayat alergi</h4>" in response.data
    assert b"Makanan" in response.data
    assert b"Kacang menyebabkan gatal" in response.data
    assert b"Ada" in response.data
    assert b"Asma" in response.data
    assert b"Menggunakan inhaler" in response.data


def test_dokter_dapat_memulai_kunjungan_baru_dan_mengirim_resep_ke_farmasi_dan_billing(client):
    assert _register_test_patient(client).status_code == 302
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    kunjungan_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, status)
           VALUES (?, 'UMU', ?, 'Demam', 'dr. Maya Pratiwi (Fiktif)', 'Menunggu')
           RETURNING id""",
        (pasien_id, date.today().isoformat()),
    ).fetchone()[0]
    con.execute(
        "UPDATE obat SET stok=20, harga_satuan=1250 WHERE kode_obat='OB001'"
    )
    con.commit()
    con.close()

    start_response = client.post(
        f"/kunjungan/{kunjungan_id}/status",
        data={"action": "start_exam"},
    )
    assert start_response.status_code == 302
    con = sqlite3.connect(database)
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (kunjungan_id,)
    ).fetchone()[0] == "in_progress"
    con.close()

    examination_response = client.post("/pemeriksaan", data={
        "kunjungan_id": str(kunjungan_id),
        "tekanan_sistolik": "120",
        "tekanan_diastolik": "80",
        "suhu": "36.7",
        "berat": "60",
        "tinggi": "170",
        "merokok": "0",
        "subjektif": "Demam sejak kemarin",
        "objektif_fisik": "Kondisi umum stabil",
        "kode_icd": "R50.9",
        "nama_diagnosis": "Demam, tidak spesifik",
        "assessment": "Demam akut",
        "plan": "Terapi simptomatik",
    })
    assert examination_response.status_code == 200
    assert b"Pemeriksaan SOAP, diagnosis, dan tindakan berhasil disimpan." in examination_response.data

    prescription_response = client.post("/resep", data={
        "kunjungan_id": str(kunjungan_id),
        "kode_obat": "OB001",
        "jumlah": "2",
        "aturan_pakai": "1 x 1 sesudah makan",
    })
    assert prescription_response.status_code == 302

    con = sqlite3.connect(database)
    con.row_factory = sqlite3.Row
    prescription = con.execute(
        """SELECT r.id, r.status AS status_resep,
                  t.jumlah_tagihan, t.status AS status_tagihan
           FROM resep r JOIN tagihan t ON t.resep_id=r.id
           WHERE r.kunjungan_id=?""",
        (kunjungan_id,),
    ).fetchone()
    remaining_stock = con.execute(
        "SELECT stok FROM obat WHERE kode_obat='OB001'"
    ).fetchone()["stok"]
    con.close()

    assert prescription["status_resep"] == "dikirim"
    assert prescription["status_tagihan"] == "belum_bayar"
    assert prescription["jumlah_tagihan"] == 2500
    resep_id = prescription["id"]
    assert remaining_stock == 18

    pharmacy_response = client.get("/resep")
    billing_response = client.get("/billing")
    assert pharmacy_response.status_code == 200
    assert b"RSP-" in pharmacy_response.data
    assert billing_response.status_code == 200
    assert b"Belum dibayar" in billing_response.data
    client.post(f"/resep/{resep_id}/serahkan")
    con = sqlite3.connect(database)
    assert con.execute(
        "SELECT status FROM resep WHERE id=?", (resep_id,)
    ).fetchone()[0] == "sedang_disiapkan"
    con.close()


def test_billing_resep_mencatat_pembayaran(client):
    database = client.application.config["DATABASE"]
    con = sqlite3.connect(database)
    con.execute(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        ("RM0000200", "9999010101800200", "Pasien Billing",
         "1980-01-01", "LAKI-LAKI", "UMUM", "Alamat Uji"),
    )
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000200'"
    ).fetchone()[0]
    cursor = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, status)
           VALUES (?, 'UMU', '2026-12-08', 'Demam', 'finished')""",
        (pasien_id,),
    )
    kunjungan_id = cursor.lastrowid
    con.execute(
        """INSERT INTO obat
           (kode_obat, nama_obat, kekuatan, satuan, stok, harga_satuan)
           VALUES ('OB-BILL', 'Obat Uji', '500 mg', 'tablet', 10, 2500)"""
    )
    cursor = con.execute(
        """INSERT INTO resep (nomor_resep, kunjungan_id, tanggal, status)
           VALUES ('RSP-BILL-1', ?, '2026-12-08', 'dikirim')""",
        (kunjungan_id,),
    )
    resep_id = cursor.lastrowid
    con.execute(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'OB-BILL', 2, '2 x 1')""",
        (resep_id,),
    )
    con.execute(
        """INSERT INTO tagihan
           (resep_id, jumlah_tagihan, jumlah_bayar, status)
           VALUES (?, 5000, 0, 'belum_bayar')""",
        (resep_id,),
    )
    con.commit()
    con.close()

    underpaid = client.post(
        f"/resep/{resep_id}/bayar",
        data={"jumlah_bayar": "4999", "metode_pembayaran": "Tunai"},
    )
    assert underpaid.status_code == 302

    con = sqlite3.connect(database)
    pending = con.execute(
        "SELECT status, jumlah_bayar FROM tagihan WHERE resep_id=?",
        (resep_id,),
    ).fetchone()
    con.close()
    assert pending == ("belum_bayar", 0)

    response = client.post(
        f"/resep/{resep_id}/bayar",
        data={"jumlah_bayar": "5000", "metode_pembayaran": "Tunai"},
    )
    assert response.status_code == 302

    con = sqlite3.connect(database)
    tagihan = con.execute(
        """SELECT jumlah_tagihan, jumlah_bayar, status, metode_pembayaran
           FROM tagihan WHERE resep_id=?""",
        (resep_id,),
    ).fetchone()
    con.close()
    assert tagihan == (5000, 5000, "lunas", "Tunai")


def test_halaman_audit(client):
    response = client.get("/audit")
    assert response.status_code == 200
    assert b"Audit Trail" in response.data


def test_laporan_filter_dan_ekspor_csv(client):
    database = client.application.config["DATABASE"]
    tanggal = date.today().isoformat()
    con = sqlite3.connect(database)
    con.execute(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        ("RM0000100", "9999010101800100", "Pasien Laporan", "1980-01-01",
         "LAKI-LAKI", "UMUM", "Alamat Uji"),
    )
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000100'"
    ).fetchone()[0]
    cursor = con.execute(
        """INSERT INTO kunjungan (pasien_id, kode_poli, tanggal, keluhan)
           VALUES (?, 'UMU', ?, 'Kontrol')""",
        (pasien_id, tanggal),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, 'J06.9', 'Infeksi saluran napas akut')""",
        (cursor.lastrowid,),
    )
    con.execute(
        "INSERT OR REPLACE INTO clinic_settings (key, value) VALUES ('nama', 'Klinik Laporan Uji')"
    )
    con.commit()
    con.close()

    params = {"mulai": tanggal, "sampai": tanggal}
    page = client.get("/laporan", query_string=params)
    export = client.get("/laporan", query_string={**params, "format": "csv"})

    assert page.status_code == 200
    assert b"Laporan Klinik Rawat Jalan" in page.data
    assert b"Klinik Laporan Uji" in page.data
    assert b"Poli Umum" in page.data
    assert export.status_code == 200
    assert export.mimetype == "text/csv"
    assert b"Klinik Laporan Uji" in export.data
    assert b"Poli Umum" in export.data

    svg_export = client.get("/laporan", query_string={**params, "format": "svg"})
    jpg_export = client.get("/laporan", query_string={**params, "format": "jpg"})
    png_export = client.get("/laporan", query_string={**params, "format": "png"})
    doc_export = client.get("/laporan", query_string={**params, "format": "doc"})
    pdf_export = client.get("/laporan", query_string={**params, "format": "pdf"})

    assert svg_export.status_code == 200
    assert svg_export.mimetype == "image/svg+xml"
    assert b"<svg" in svg_export.data
    assert b"Klinik Laporan Uji" in svg_export.data
    assert jpg_export.status_code == 200
    assert jpg_export.mimetype == "image/jpeg"
    assert jpg_export.data.startswith(b"\xff\xd8\xff")
    assert "filename=\"laporan-kunjungan-" in jpg_export.headers["Content-Disposition"]
    assert jpg_export.headers["Content-Disposition"].endswith(".jpg\"")
    assert png_export.status_code == 200
    assert png_export.mimetype == "image/png"
    assert png_export.data.startswith(b"\x89PNG\r\n\x1a\n")
    assert doc_export.status_code == 200
    assert doc_export.mimetype.startswith("application/vnd.openxmlformats")
    assert pdf_export.status_code == 200
    assert pdf_export.mimetype == "application/pdf"


def test_laporan_menolak_rentang_tanggal_terbalik(client):
    response = client.get("/laporan?mulai=2026-12-08&sampai=2026-12-07")

    assert response.status_code == 400
    assert b"Rentang tanggal tidak valid" in response.data


def test_supabase_mode_requires_login(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")
    app = create_app({"TESTING": True})
    client = app.test_client()

    assert client.get("/").status_code == 302
    login_response = client.get("/login")
    assert login_response.status_code == 200
    assert b'name="csrf_token"' in login_response.data
    assert b"Email atau username" in login_response.data
    assert b'id="login-password" type="password"' in login_response.data
    assert b'data-password-toggle="login-password"' in login_response.data
    assert b'type="button" data-password-toggle="login-password"' in login_response.data
    assert b'aria-controls="login-password"' in login_response.data
    assert b'data-eye-open hidden' in login_response.data
    assert b'data-eye-closed hidden' not in login_response.data
    assert b'data-theme-toggle' in login_response.data
    assert b'href="/forgot-password"' in login_response.data
    assert b'class="auth-login-shell"' in login_response.data
    assert b'class="auth-login-hero"' in login_response.data
    assert b'class="auth-login-main"' in login_response.data
    assert b'class="auth-layout"' not in login_response.data
    assert b"style.css?v=20261228-3" in login_response.data
    assert b"SELAMAT DATANG DI" in login_response.data
    assert b"SiRaJa-RME</h1>" in login_response.data
    assert b"Sistem Informasi Rawat Jalan" in login_response.data
    assert b"Solusi digital untuk membantu pengelolaan pelayanan pasien menjadi lebih mudah, terstruktur, dan efisien." in login_response.data
    assert b"Digitalisasi Pelayanan Kesehatan" in login_response.data
    assert b'<picture class="auth-hero-media">' in login_response.data
    assert b'si-raja-login-hd.webp' in login_response.data
    assert b'si-raja-login-mobile.webp' in login_response.data
    assert re.search(
        rb'width="1409"\s+height="768"\s+fetchpriority="high"\s+loading="eager"',
        login_response.data,
    )
    assert login_response.data.count(b'fetchpriority="high"') == 3
    assert b'loading="lazy"' not in login_response.data
    for hero_asset in (
        "si-raja-login-hd.webp",
        "si-raja-login-mobile.webp",
    ):
        image_response = client.get(f"/static/{hero_asset}")
        assert image_response.status_code == 200
        assert image_response.mimetype == "image/webp"
        assert image_response.data.startswith(b"RIFF")
        assert image_response.data[8:12] == b"WEBP"
    fallback_image = client.get("/static/si-raja-login-hd.jpg")
    assert fallback_image.status_code == 200
    assert fallback_image.mimetype == "image/jpeg"
    assert fallback_image.data.startswith(b"\xff\xd8\xff")
    assert b'<select name="role"' not in login_response.data
    assert b'name="role"' not in login_response.data
    assert client.get("/api/patients").status_code == 401
    palette_css = client.get("/static/style.css")
    assert palette_css.status_code == 200
    for color in (b"#153C3A", b"#287C68", b"#A8C8B5", b"#F3F5F0", b"#263A39"):
        assert color in palette_css.data
    assert b'html[data-theme="dark"]' in palette_css.data
    assert b"login-hero-ken-burns" not in palette_css.data
    assert b"login-overlay-breathe" not in palette_css.data


def test_lupa_sandi_mengirim_tautan_ke_email(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    reset_requests = []

    import app.auth as auth_module
    monkeypatch.setattr(
        auth_module,
        "send_password_reset",
        lambda app, email: reset_requests.append(email),
    )

    page = client.get("/forgot-password", base_url="https://localhost")
    assert page.status_code == 200
    with client.session_transaction(base_url="https://localhost") as browser_session:
        csrf = browser_session["csrf_token"]
    response = client.post(
        "/forgot-password",
        base_url="https://localhost",
        data={"csrf_token": csrf, "email": "pasien@example.test"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    assert reset_requests == ["pasien@example.test"]
    with client.session_transaction(base_url="https://localhost") as browser_session:
        assert "Jika email tersebut terdaftar" in browser_session["_flashes"][-1][1]


def test_lupa_sandi_mewajibkan_email_dan_csrf(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    page = client.get("/forgot-password", base_url="https://localhost")
    assert page.status_code == 200
    with client.session_transaction(base_url="https://localhost") as browser_session:
        csrf = browser_session["csrf_token"]

    invalid_email = client.post(
        "/forgot-password",
        base_url="https://localhost",
        data={"csrf_token": csrf, "email": "bukan-email"},
    )
    missing_csrf = client.post(
        "/forgot-password",
        base_url="https://localhost",
        data={"email": "pasien@example.test"},
    )

    assert invalid_email.status_code == 400
    assert b"alamat email akun yang valid" in invalid_email.data
    assert missing_csrf.status_code == 400


@pytest.mark.parametrize(
    ("role", "destination"),
    [
        ("admin", "/"),
        ("clinic_staff", "/"),
        ("nurse", "/"),
        ("doctor", "/"),
        ("pharmacist", "/"),
        ("billing", "/"),
        ("medical_records", "/"),
        ("nutritionist", "/"),
        ("patient", "/portal-pasien"),
    ],
)
def test_login_mengarahkan_sesuai_peran(monkeypatch, role, destination):
    _, response = _remote_client_for_role(monkeypatch, role)

    assert response.status_code == 302
    assert response.headers["Location"].endswith(destination)


def test_login_dapat_menyelesaikan_username_melalui_supabase_admin_api(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://db.example.test/postgres")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")
    flask_app = create_app({"TESTING": True})

    import app.auth as auth_module

    def fake_admin_api_request(app, path, method="GET", body=None):
        assert path == "admin/users?page=1&per_page=1000"
        return {
            "users": [
                {
                    "email": "budi@example.test",
                    "user_metadata": {"username": "budi.uji"},
                }
            ]
        }

    auth_requests = []

    def fake_auth_request(app, path, method="GET", body=None, **kwargs):
        auth_requests.append((path, body))
        return {"access_token": "test-token"}

    monkeypatch.setattr(auth_module, "admin_api_request", fake_admin_api_request)
    monkeypatch.setattr(auth_module, "_auth_request", fake_auth_request)

    auth_module.sign_in(flask_app, "BUDI.UJI", "not-a-real-password")

    assert auth_requests == [
        (
            "token?grant_type=password",
            {"email": "budi@example.test", "password": "not-a-real-password"},
        )
    ]


def test_supabase_auth_mengutamakan_ipv4(monkeypatch):
    import socket

    from app.auth import _IPv4PreferredHTTPSConnection

    connected_addresses = []

    class FakeSocket:
        def settimeout(self, timeout):
            pass

        def connect(self, address):
            connected_addresses.append(address)

        def setsockopt(self, *args):
            pass

        def close(self):
            pass

    def fake_getaddrinfo(host, port, family, socktype):
        assert family == socket.AF_INET
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("192.0.2.10", port),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket, "socket", lambda *args: FakeSocket())

    connection = _IPv4PreferredHTTPSConnection("auth.example.test", timeout=10)
    connected_socket = connection._new_conn()

    assert connected_addresses == [("192.0.2.10", 443)]
    assert isinstance(connected_socket, FakeSocket)


def test_supabase_auth_logs_upstream_status_without_response_body(monkeypatch, caplog):
    import logging
    from types import SimpleNamespace

    import app.auth as auth_module

    class ErrorResponse:
        status_code = 502
        content = b'{"message":"sensitive upstream detail"}'

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

    class FakeAuthAdapter:
        def send(self, prepared_request, timeout=None, **settings):
            return ErrorResponse()

    logger = logging.getLogger("siraja-auth-test")
    app = SimpleNamespace(
        config={
            "SUPABASE_URL": "https://auth.example.test",
            "SUPABASE_ANON_KEY": "test-key",
        },
        logger=logger,
    )
    monkeypatch.setattr(auth_module, "_auth_http_adapter", FakeAuthAdapter())

    with caplog.at_level(logging.WARNING, logger=logger.name):
        with pytest.raises(auth_module.SupabaseAuthError):
            auth_module._auth_request(
                app, "token?grant_type=password", method="POST"
            )

    assert "HTTP 502 for token" in caplog.text
    assert "sensitive upstream detail" not in caplog.text


def test_supabase_auth_logs_transport_error_type(monkeypatch, caplog):
    import logging
    from types import SimpleNamespace

    import app.auth as auth_module

    class FakeAuthAdapter:
        def send(self, prepared_request, timeout=None, **settings):
            raise auth_module.requests.ConnectionError("details must not be logged")

    logger = logging.getLogger("siraja-auth-transport-test")
    app = SimpleNamespace(
        config={
            "SUPABASE_URL": "https://auth.example.test",
            "SUPABASE_ANON_KEY": "test-key",
        },
        logger=logger,
    )
    monkeypatch.setattr(auth_module, "_auth_http_adapter", FakeAuthAdapter())

    with caplog.at_level(logging.WARNING, logger=logger.name):
        with pytest.raises(auth_module.SupabaseAuthError):
            auth_module._auth_request(
                app, "token?grant_type=password", method="POST"
            )

    assert "transport failed for token (ConnectionError)" in caplog.text
    assert "details must not be logged" not in caplog.text


def test_supabase_auth_reuses_http_connection_without_caching_responses():
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from types import SimpleNamespace

    from app.auth import _auth_http_adapter, _auth_request

    client_ports = []

    class AuthHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            client_ports.append(self.client_address[1])
            payload = json.dumps({"id": "test-user"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format_string, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), AuthHandler)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    app = SimpleNamespace(config={
        "SUPABASE_URL": f"http://127.0.0.1:{server.server_port}",
        "SUPABASE_ANON_KEY": "test-anon-key",
    })
    responses = []
    errors = []

    def request_auth_user():
        try:
            responses.append(
                _auth_request(app, "user", access_token="fresh-token")
            )
        except Exception as exc:
            errors.append(exc)

    try:
        for _ in range(2):
            request_thread = threading.Thread(target=request_auth_user)
            request_thread.start()
            request_thread.join()
        assert not errors
        assert responses == [{"id": "test-user"}, {"id": "test-user"}]
        assert len(client_ports) == 2
        assert client_ports[0] == client_ports[1]
    finally:
        server.shutdown()
        server.server_close()
        _auth_http_adapter.close()


def test_non_admin_tidak_dapat_membuka_manajemen_pengguna(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302

    response = client.get("/admin/users", base_url="https://localhost")

    assert response.status_code == 403


def test_supabase_memvalidasi_sesi_untuk_setiap_navigasi_menu(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    auth_user_calls = []
    user = {
        "id": "clinic_staff-user",
        "user_metadata": {"full_name": "Petugas Uji"},
        "app_metadata": {"role": "clinic_staff"},
    }

    import app.auth as auth_module

    def fake_get_auth_user(app, access_token):
        auth_user_calls.append(access_token)
        return user

    monkeypatch.setattr(auth_module, "get_auth_user", fake_get_auth_user)
    first = client.get("/admin/users", base_url="https://localhost")
    second = client.get("/admin/users", base_url="https://localhost")

    assert first.status_code == 403
    assert second.status_code == 403
    assert auth_user_calls == ["private-access-token", "private-access-token"]


@pytest.mark.parametrize("role", ["doctor", "nurse", "pharmacist", "billing"])
def test_role_non_admin_tidak_dapat_membuka_manajemen_pengguna(monkeypatch, role):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    response = client.get("/admin/users", base_url="https://localhost")

    assert response.status_code == 403


def test_admin_dapat_membuka_manajemen_pengguna(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302

    class EmptyResult:
        def fetchall(self):
            return []

    class EmptyConnection:
        def execute(self, query, parameters=()):
            return EmptyResult()

        def close(self):
            pass

    import app.user_management
    monkeypatch.setattr(app.user_management, "get_db", lambda *args: EmptyConnection())

    response = client.get("/admin/users", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Manajemen Pengguna" in response.data
    assert b"Tambah Pengguna" in response.data
    assert b"server-only-test-key" not in response.data


def test_halaman_admin_menampilkan_profil_username_telepon_dan_tanggal(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302

    import app.user_management

    class UserResult:
        def fetchall(self):
            return [{
                "user_id": "00000000-0000-4000-8000-000000000088",
                "email": "dokter@example.test",
                "username": "dokter.uji",
                "phone": "+628123456789",
                "display_name": "Dokter Uji",
                "role": "doctor",
                "unit": "Poli Umum",
                "doctor_name": "dr. Dokter Uji",
                "is_active": True,
                "created_at": date(2026, 12, 1),
            }]

    class EmptyResult:
        def fetchall(self):
            return []

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "FROM tenaga_kesehatan" in query:
                return EmptyResult()
            return UserResult()

        def close(self):
            pass

    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )

    response = client.get("/admin/users", base_url="https://localhost")

    assert response.status_code == 200
    assert b"dokter.uji" in response.data
    assert b"+628123456789" in response.data
    assert b"01 Dec 2026" in response.data
    assert b"Peran dan hak akses" in response.data
    assert b'value="patient"' not in response.data


def test_admin_tidak_dapat_membuat_akun_pasien(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    import app.user_management

    class EmptyResult:
        def fetchall(self):
            return []

    class EmptyConnection:
        def execute(self, query, parameters=()):
            return EmptyResult()

        def close(self):
            pass

    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: EmptyConnection()
    )
    api_calls = []
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda *args, **kwargs: api_calls.append((args, kwargs)),
    )

    response = client.post(
        "/admin/users",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "display_name": "Pasien Uji",
            "username": "pasien.uji",
            "email": "pasien@example.test",
            "password": "temporary-password",
            "role": "patient",
        },
    )

    assert response.status_code == 400
    assert b"Peran pengguna tidak valid" in response.data
    assert api_calls == []


def test_admin_create_akun_meneruskan_role_ke_auth_admin_api(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    audit_events = _patch_user_management_audit_db(
        monkeypatch, doctor_names=("dr. Dokter Uji",)
    )
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    calls = []

    def fake_admin_api_request(app, path, method="GET", body=None):
        calls.append((path, method, body))
        return {"id": "00000000-0000-4000-8000-000000000032"}

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "admin_api_request", fake_admin_api_request
    )
    response = client.post(
        "/admin/users",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "display_name": "Dokter Uji",
            "username": "dokter faizah",
            "email": "dokter@example.test",
            "phone": "+628123456789",
            "password": "temporary-password",
            "role": "doctor",
            "doctor_name": "dr. Dokter Uji",
        },
    )

    assert response.status_code == 302
    assert calls == [
        (
            "admin/users",
            "POST",
            {
                "email": "dokter@example.test",
                "password": "temporary-password",
                "email_confirm": True,
                "user_metadata": {
                    "full_name": "Dokter Uji",
                    "username": "dokter faizah",
                    "phone": "+628123456789",
                    "unit": "",
                },
                "app_metadata": {
                    "role": "doctor",
                    "doctor_name": "dr. Dokter Uji",
                },
            },
        )
    ]
    assert audit_events[0][2:4] == ("user_created", "dokter@example.test")
    assert "password" not in audit_events[0][4]


def test_admin_dapat_menghubungkan_akun_dokter_kia(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]
    doctor_queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "FROM tenaga_kesehatan" in query:
                doctor_queries.append(query)
                if "'Dokter KIA'" in query:
                    return _FakeResult([{"nama": "dr. Dokter KIA"}])
            return _FakeResult([])

        def commit(self):
            pass

        def close(self):
            pass

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda *args, **kwargs: {"id": "00000000-0000-4000-8000-000000000033"},
    )

    response = client.post(
        "/admin/users",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "display_name": "Dokter KIA",
            "username": "dokter.kia",
            "email": "dokter.kia@example.test",
            "password": "temporary-password",
            "role": "doctor",
            "doctor_name": "dr. Dokter KIA",
        },
    )

    assert response.status_code == 302
    assert len(doctor_queries) == 1
    assert "'Dokter KIA'" in doctor_queries[0]


def test_login_menjelaskan_akun_dokter_yang_belum_ditautkan(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    import app.auth
    monkeypatch.setattr(
        app.auth,
        "sign_in",
        lambda *args: {
            "access_token": "private-access-token",
            "refresh_token": "private-refresh-token",
            "user": {
                "id": "doctor-user",
                "app_metadata": {"role": "doctor"},
            },
        },
    )
    client = create_app({"TESTING": True}).test_client()
    login_page = client.get("/login", base_url="https://localhost")
    csrf = re.search(
        rb'name="csrf_token" value="([^"]+)"', login_page.data
    ).group(1).decode()

    response = client.post(
        "/login",
        base_url="https://localhost",
        data={
            "email": "doctor@example.test",
            "password": "not-a-real-password",
            "csrf_token": csrf,
        },
    )

    assert response.status_code == 403
    assert b"belum ditautkan ke data tenaga kesehatan" in response.data


def test_admin_menolak_nama_dokter_yang_tidak_ada_di_master(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    audit_events = _patch_user_management_audit_db(
        monkeypatch, doctor_names=("dr. Dokter Master",)
    )
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    import app.user_management
    api_calls = []
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda *args, **kwargs: api_calls.append((args, kwargs)),
    )

    response = client.post(
        "/admin/users",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "display_name": "Dokter Uji",
            "username": "dokter.uji",
            "email": "dokter@example.test",
            "password": "temporary-password",
            "role": "doctor",
            "doctor_name": "dr. Nama Salah",
        },
    )

    assert response.status_code == 400
    assert b"terdaftar pada data tenaga kesehatan" in response.data
    assert api_calls == []
    assert audit_events == []


def test_admin_membuat_akun_nonaktif_dan_langsung_memblokir_login(monkeypatch):
    _patch_user_management_audit_db(monkeypatch)
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    calls = []

    def fake_admin_api_request(app, path, method="GET", body=None):
        calls.append((path, method, body))
        if method == "POST":
            return {"id": "00000000-0000-4000-8000-000000000033"}
        return {}

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "admin_api_request", fake_admin_api_request
    )
    response = client.post(
        "/admin/users",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "display_name": "Staf Nonaktif",
            "username": "staf.nonaktif",
            "email": "nonaktif@example.test",
            "phone": "",
            "password": "temporary-password",
            "role": "clinic_staff",
            "unit": "Pendaftaran",
            "status": "inactive",
        },
    )

    assert response.status_code == 302
    assert calls[0][0:2] == ("admin/users", "POST")
    assert calls[0][2]["user_metadata"] == {
        "full_name": "Staf Nonaktif",
        "username": "staf.nonaktif",
        "phone": "",
        "unit": "Pendaftaran",
    }
    assert calls[1] == (
        "admin/users/00000000-0000-4000-8000-000000000033",
        "PUT",
        {"ban_duration": "876000h"},
    )


def test_admin_mengubah_email_role_unit_dan_status_pengguna(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    target_user_id = "00000000-0000-4000-8000-000000000044"
    api_calls = []
    audit_events = []

    class QueryResult:
        def fetchone(self):
            return {
                "user_id": target_user_id,
                "email": "old@example.test",
                "username": "old.username",
                "phone": "",
                "role": "nurse",
                "is_active": True,
            }

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "INSERT INTO user_management_audit" in query:
                audit_events.append(parameters)
            return QueryResult()

        def close(self):
            pass

        def commit(self):
            pass

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda app, path, method="GET", body=None: api_calls.append(
            (path, method, body)
        ) or {},
    )

    response = client.post(
        f"/admin/users/{target_user_id}/update",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "email": "updated@example.test",
            "username": "updated.username",
            "phone": "+628123456789",
            "display_name": "Staf Diperbarui",
            "role": "medical_records",
            "unit": "Rekam Medis",
            "status": "inactive",
            "new_password": "updated-temporary-password",
            "confirm_password": "updated-temporary-password",
        },
    )

    assert response.status_code == 302
    assert api_calls == [
        (
            f"admin/users/{target_user_id}",
            "PUT",
            {
                "email": "updated@example.test",
                "email_confirm": True,
                "password": "updated-temporary-password",
                "user_metadata": {
                    "full_name": "Staf Diperbarui",
                    "username": "updated.username",
                    "phone": "+628123456789",
                    "unit": "Rekam Medis",
                },
                "app_metadata": {"role": "medical_records"},
                "ban_duration": "876000h",
            },
        )
    ]
    assert audit_events
    assert "password_changed" in audit_events[0][4]
    assert "updated-temporary-password" not in audit_events[0][4]


def test_admin_menolak_password_baru_yang_tidak_cocok(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    target_user_id = "00000000-0000-4000-8000-000000000045"

    class UserResult:
        def fetchone(self):
            return {
                "user_id": target_user_id,
                "email": "user@example.test",
                "role": "nurse",
                "is_active": True,
            }

        def fetchall(self):
            return []

    class FakeConnection:
        def execute(self, query, parameters=()):
            return UserResult()

        def close(self):
            pass

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda *args, **kwargs: pytest.fail("Password tidak cocok tidak boleh disimpan"),
    )

    response = client.post(
        f"/admin/users/{target_user_id}/update",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "email": "user@example.test",
            "username": "user.uji",
            "display_name": "Pengguna Uji",
            "role": "nurse",
            "status": "active",
            "new_password": "new-secret-password",
            "confirm_password": "different-secret-password",
        },
    )

    assert response.status_code == 400
    assert b"Konfirmasi password baru tidak cocok" in response.data
    assert b"new-secret-password" not in response.data


def test_admin_mengirim_tautan_reset_password(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    target_user_id = "00000000-0000-4000-8000-000000000022"
    reset_calls = []

    class QueryResult:
        def fetchone(self):
            return {
                "user_id": target_user_id,
                "email": "user@example.test",
                "is_active": True,
            }

    class FakeConnection:
        def execute(self, query, parameters=()):
            return QueryResult()

        def close(self):
            pass

        def commit(self):
            pass

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )
    monkeypatch.setattr(
        app.user_management,
        "send_password_reset",
        lambda app, email: reset_calls.append(email),
    )

    response = client.post(
        f"/admin/users/{target_user_id}/reset-password",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )

    assert response.status_code == 302
    assert reset_calls == ["user@example.test"]


def test_akun_nonaktif_dikeluarkan_dari_sesi_yang_sudah_berjalan(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302

    import app.auth as auth_module

    def banned_user(flask_app, access_token):
        raise auth_module.SupabaseAuthError("Akun dinonaktifkan.", 403)

    monkeypatch.setattr(
        auth_module, "get_auth_user", banned_user
    )

    response = client.get("/", base_url="https://localhost")

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")


def test_sesi_login_tidak_bergantung_pada_tabel_profil(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    import app.auth as auth_module
    monkeypatch.setattr(auth_module, "sign_out", lambda app, token: {})

    response = client.post(
        "/logout",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_admin_api_mengirim_service_key_hanya_dari_server(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://db.example.test/postgres")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")
    flask_app = create_app({"TESTING": True})

    class EmptyResponse:
        status_code = 200
        content = b"{}"

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

    class FakeAuthAdapter:
        def send(self, prepared_request, timeout=None, **settings):
            requests.append((
                prepared_request.method,
                prepared_request.url,
                prepared_request.body,
                prepared_request.headers,
                timeout,
            ))
            return EmptyResponse()

    requests = []

    from app import auth as auth_module
    monkeypatch.setattr(auth_module, "_auth_http_adapter", FakeAuthAdapter())

    result = auth_module.admin_api_request(flask_app, "admin/users", method="GET")

    method, url, _, headers, timeout = requests[0]
    assert result == {}
    assert method == "GET"
    assert url == "https://example.supabase.co/auth/v1/admin/users"
    assert headers["apikey"] == "server-only-test-key"
    assert headers["Authorization"] == "Bearer server-only-test-key"
    assert timeout == 10


def test_admin_tidak_dapat_menghapus_admin_terakhir(monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "server-only-test-key")
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    other_admin_id = "00000000-0000-4000-8000-000000000002"

    class QueryResult:
        def __init__(self, row):
            self.row = row

        def fetchone(self):
            return self.row

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "COUNT(*)" in query:
                return QueryResult({"total": 1})
            return QueryResult({
                "user_id": other_admin_id,
                "role": "admin",
                "is_active": True,
            })

        def close(self):
            pass

    import app.user_management
    monkeypatch.setattr(
        app.user_management, "get_db", lambda *args: FakeConnection()
    )
    monkeypatch.setattr(
        app.user_management,
        "admin_api_request",
        lambda *args, **kwargs: pytest.fail("Admin terakhir tidak boleh dihapus"),
    )

    response = client.post(
        f"/admin/users/{other_admin_id}/delete",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )

    assert response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        assert ("error", "Tidak dapat menghapus Admin terakhir.") in login_session["_flashes"]


@pytest.mark.parametrize(
    ("role", "path"),
    [
        ("admin", "/kunjungan"),
        ("clinic_staff", "/pemeriksaan"),
        ("clinic_staff", "/resep"),
        ("nurse", "/kunjungan"),
        ("doctor", "/kunjungan"),
        ("billing", "/pemeriksaan"),
        ("billing", "/resep"),
        ("doctor", "/billing"),
        ("nutritionist", "/resep"),
        ("pharmacist", "/pemeriksaan"),
        ("medical_records", "/kunjungan"),
    ],
)
def test_halaman_dibatasi_berdasarkan_peran(monkeypatch, role, path):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    response = client.get(path, base_url="https://localhost")

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("role", "dashboard_title"),
    [
        ("nurse", "Dashboard Perawat"),
        ("pharmacist", "Dashboard Farmasi"),
        ("billing", "Dashboard Billing"),
    ],
)
def test_peran_baru_diarahkan_ke_dashboard(monkeypatch, role, dashboard_title):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    import app.routes

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "SELECT k.id" in query and "FROM kunjungan k" in query:
                return _FakeResult([])
            if "COUNT(*) AS total" in query and "FROM billing_invoices bi" in query:
                return _FakeResult([{
                    "total": 3,
                    "pending": 1,
                    "paid": 2,
                    "billed_total": 300,
                    "paid_total": 200,
                    "outstanding": 100,
                }])
            if "SELECT bi.id" in query and "FROM billing_invoices bi" in query:
                return _FakeResult([])
            if "FROM tagihan" in query and "JOIN resep" in query:
                return _FakeResult([])
            if "SELECT k.id, k.tanggal, k.status, k.kode_poli" in query:
                return _FakeResult([])
            if "FROM kunjungan WHERE tanggal=?" in query:
                return _FakeResult([{
                    "total": 2,
                    "pending": 1,
                    "completed": 4,
                }])
            if "FROM kunjungan" in query:
                return _FakeResult([{"total": 2, "pending": 1}])
            if "FROM pemeriksaan" in query:
                return _FakeResult([{"total": 4}])
            return _FakeResult([{"total": 5, "pending": 3, "dispensed": 2}])

        def close(self):
            pass

        def commit(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/", base_url="https://localhost")
    billing_page = client.get("/billing", base_url="https://localhost")

    assert response.status_code == 200
    assert dashboard_title.encode() in response.data
    if role == "billing":
        assert billing_page.status_code == 200
        assert b"Daftar Tagihan" in billing_page.data
    else:
        assert billing_page.status_code == 403


def test_admin_mendapatkan_dashboard_dan_dapat_membuka_modul_lain(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "admin")
    assert login_response.status_code == 302

    import app.routes

    dashboard_queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "FROM user_profiles" in query:
                dashboard_queries.append(query)
                return _FakeResult([{
                    "total": 4,
                    "active": 3,
                    "schedules": 2,
                }])
            if "FROM audit_log" in query:
                return _FakeResult([])
            if "FROM tagihan" in query and "JOIN resep" in query:
                return _FakeResult([])
            if "FROM tagihan" in query:
                return _FakeResult([{
                    "total": 3,
                    "pending": 1,
                    "paid": 2,
                    "billed_total": 300,
                    "paid_total": 200,
                }])
            if "FROM pasien p" in query:
                return _FakeResult([])
            return _FakeResult([{"total": 4}])

        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    dashboard = client.get("/", base_url="https://localhost")
    patient_page = client.get("/pasien", base_url="https://localhost")
    audit = client.get("/audit", base_url="https://localhost")
    billing_page = client.get("/billing", base_url="https://localhost")

    assert dashboard.status_code == 200
    assert b"Dashboard Admin" in dashboard.data
    assert b'href="/pasien"' in dashboard.data
    assert b">Data Pasien</a>" in dashboard.data
    assert patient_page.status_code == 200
    assert b"Data pasien terdaftar" in patient_page.data
    assert b'data-theme-toggle' in dashboard.data
    environment_position = dashboard.data.index(b'class="environment-badge"')
    theme_position = dashboard.data.index(b'data-theme-toggle')
    user_menu_position = dashboard.data.index(b'<details class="topbar-user-menu">')
    assert environment_position < theme_position < user_menu_position
    assert b">Masuk</a>" in dashboard.data
    assert b">Keluar</button>" in dashboard.data
    assert b'class="topbar-user-logout" method="post" action="/logout"' in dashboard.data
    assert len(dashboard_queries) == 1
    assert audit.status_code == 200
    assert billing_page.status_code == 403


def test_billing_dapat_mencatat_pembayaran_dan_kembali_ke_dashboard(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "billing")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    import app.routes

    class QueryResult:
        def fetchone(self):
            return {"jumlah_tagihan": 100, "status": "belum_bayar"}

    class FakeConnection:
        def execute(self, query, parameters=()):
            return QueryResult()

        def commit(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())
    response = client.post(
        "/resep/1/bayar",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "jumlah_bayar": "100",
            "metode_pembayaran": "Tunai",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/billing")


def test_petugas_pendaftaran_pakai_billing_tanpa_akses_resep(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "clinic_staff")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    import app.routes

    class QueryResult:
        def fetchone(self):
            return {
                "total": 0,
                "pending": 0,
                "paid": 0,
                "billed_total": 0,
                "paid_total": 0,
            }

        def fetchall(self):
            return []

    class FakeConnection:
        def execute(self, query, parameters=()):
            return QueryResult()

        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    billing_page = client.get("/billing", base_url="https://localhost")
    prescription_page = client.get("/resep", base_url="https://localhost")
    create_prescription = client.post(
        "/resep",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )
    dispense_prescription = client.post(
        "/resep/1/serahkan",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )

    assert billing_page.status_code == 403
    assert prescription_page.status_code == 403
    assert create_prescription.status_code == 403
    assert dispense_prescription.status_code == 403


def test_dashboard_rekam_medis_menampilkan_ringkasan_baca_saja(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "medical_records")
    assert login_response.status_code == 302

    import app.routes

    dashboard_queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            dashboard_queries.append(query)
            return _FakeResult([{
                "patients": 3,
                "visits": 4,
                "examinations": 5,
                "diagnoses": 6,
            }])

        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Dashboard Rekam Medis" in response.data
    assert b"Role Rekam Medis memiliki akses baca ke data pasien" in response.data
    assert len(dashboard_queries) == 1


def test_rekam_medis_tidak_dapat_menambah_pasien(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "medical_records")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]

    response = client.post(
        "/pasien",
        base_url="https://localhost",
        data={"csrf_token": csrf},
    )

    assert response.status_code == 403


def test_farmasi_dapat_melihat_resep_tanpa_akses_resep_baru(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "pharmacist")
    assert login_response.status_code == 302

    class RowsResult:
        def __init__(self, rows=()):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class EmptyConnection:
        def execute(self, query, parameters=()):
            if "SELECT r.*" in query:
                common = {
                    "dibuat_oleh": "Dokter Uji",
                    "dibuat_pada": "2026-12-14",
                    "no_rm": "RM0000101",
                    "nama_obat": "Obat Uji",
                    "kekuatan": "500 mg",
                    "dosis": 1,
                    "satuan": "tablet",
                    "frekuensi": 3,
                    "jumlah": 10,
                    "aturan_pakai": "3 x 1",
                    "jumlah_tagihan": 1000,
                    "jumlah_bayar": 0,
                    "status_pembayaran": "lunas",
                }
                return RowsResult([
                    {
                        **common,
                        "id": 1,
                        "nomor_resep": "RSP-001",
                        "status": "sedang_disiapkan",
                        "nama": "Pasien Siap",
                    },
                    {
                        **common,
                        "id": 2,
                        "nomor_resep": "RSP-002",
                        "status": "dikirim",
                        "nama": "Pasien Menunggu",
                    },
                ])
            return RowsResult()

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: EmptyConnection())

    response = client.get("/resep", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Daftar Resep" in response.data
    assert b"Tambah Obat ke Resep" not in response.data
    assert b"Tagihan" not in response.data
    assert response.data.count(b"data-pharmacy-call") == 1
    assert b"Panggil ambil obat" in response.data
    assert b'aria-label="Panggil Pasien Siap untuk mengambil obat"' in response.data
    assert b'data-patient-name="Pasien Siap"' in response.data
    assert b'data-patient-name="Pasien Menunggu"' not in response.data


def test_perawat_dapat_mengisi_soap_tanpa_mengubah_diagnosis(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "nurse")
    assert login_response.status_code == 302
    queries = []

    class EmptyResult:
        def fetchall(self):
            return []

    class VisitResult:
        def fetchall(self):
            return [{
                "id": 41,
                "kode_poli": "UMU",
                "status": "initial_exam",
                "nomor_antrean": 3,
                "nama_poli": "Umum",
                "no_rm": "RM0000041",
                "nama": "Pasien Triase",
                "triage_subjektif": None,
                "triage_objektif": None,
                "allergy_type": "food",
                "allergy_details": "Kacang",
                "disease_history_status": "no",
                "disease_history_name": None,
                "disease_history_details": None,
            }]

    class EmptyConnection:
        def execute(self, query, parameters=()):
            queries.append(query)
            if "FROM kunjungan k JOIN pasien p" in query:
                return VisitResult()
            return EmptyResult()

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: EmptyConnection())

    response = client.get("/pemeriksaan", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Pasien Triase" in response.data
    assert b"Mulai Periksa" in response.data
    assert b'id="nurse-triage-dialog"' in response.data
    assert b'data-nurse-open-on-load="false"' in response.data
    assert b"Tekanan sistolik" in response.data
    assert b'name="allergy_type"' in response.data
    assert b'name="disease_history_status"' in response.data
    assert b"Kode diagnosis ICD-10" not in response.data
    assert b'name="assessment"' not in response.data
    assert b'name="plan"' not in response.data
    assert response.data.count(b'<details class="nurse-exam-section') == 3
    assert (
        b'<details class="nurse-exam-section full-span" '
        b'data-nurse-section="history" open' not in response.data
    )
    assert b"Triase Pemeriksaan" in response.data
    assert b"nurse-step" not in response.data
    form_start = response.data.index(
        b'<form method="post" class="grid nurse-exam-form"'
    )
    form_end = response.data.index(b"</form>", form_start)
    nurse_form = response.data[form_start:form_end]
    condition_start = nurse_form.index(b'data-nurse-section="condition"')
    condition_end = nurse_form.index(b"</details>", condition_start)
    for field in (
        b"kunjungan_id",
        b"allergy_type",
        b"disease_history_status",
        b"tekanan_sistolik",
        b"tekanan_diastolik",
        b"suhu",
        b"berat",
        b"tinggi",
        b"merokok",
        b"subjektif",
        b"objektif_fisik",
    ):
        assert b'name="' + field + b'"' in nurse_form
    assert condition_start < nurse_form.index(b"data-triage-subjective") < condition_end
    assert condition_start < nurse_form.index(b'name="tindakan"') < condition_end
    assert any(
        "FROM lab_test_catalog" in query and "WHERE aktif=TRUE" in query
        for query in queries
    )
    opened_response = client.get(
        "/pemeriksaan?kunjungan_id=41",
        base_url="https://localhost",
    )
    assert b'data-nurse-open-on-load="true"' in opened_response.data


def test_perawat_dashboard_memiliki_pemanggilan_antrean(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "nurse")
    assert login_response.status_code == 302
    future_date = date.fromordinal(date.today().toordinal() + 1).isoformat()
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append(query)
            if "COUNT(*) AS total" in query:
                return _FakeResult([{
                    "total": 1,
                    "pending": 1,
                    "completed": 0,
                }])
            if "SELECT k.id, k.tanggal, k.status, k.kode_poli" in query:
                return _FakeResult([
                    {
                        "id": 8,
                        "tanggal": date.today().isoformat(),
                        "status": "planned",
                        "kode_poli": "UMU",
                        "nomor_antrean": 3,
                        "nama_poli": "Poli Umum",
                        "no_rm": "RM0000008",
                        "nama": "Pasien Antrean",
                    },
                    {
                        "id": 9,
                        "tanggal": future_date,
                        "status": "planned",
                        "kode_poli": "UMU",
                        "nomor_antrean": 4,
                        "nama_poli": "Poli Umum",
                        "no_rm": "RM0000009",
                        "nama": "Pasien Mendatang",
                    },
                ])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/", base_url="https://localhost")

    assert response.status_code == 200
    assert b"data-queue-call" in response.data
    assert b"data-patient-name=\"Pasien Antrean\"" in response.data
    assert b"Jadwal mendatang" in response.data
    assert b"Pasien Mendatang" in response.data
    assert b'data-patient-name="Pasien Mendatang"' not in response.data
    assert len(queries) == 2


def test_perawat_menyimpan_triase_tanpa_diagnosis_dokter(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "nurse")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "WHERE k.id=?" in query:
                return _FakeResult([{
                    "id_nakes": 7,
                    "kode_poli": "UMU",
                    "status": "initial_exam",
                    "doctor_name": "dr. Dokter Uji",
                    "pasien_id": 41,
                    "no_rm": "RM0000041",
                }])
            result = _FakeResult([])
            result.rowcount = 0
            return result

        def commit(self):
            pass

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/pemeriksaan",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "kunjungan_id": "41",
            "tekanan_sistolik": "120",
            "tekanan_diastolik": "80",
            "suhu": "36.7",
            "berat": "60",
            "tinggi": "170",
            "merokok": "0",
            "subjektif": "Keluhan demam",
            "objektif_fisik": "Kondisi umum stabil",
            "allergy_type": "food",
            "allergy_details": "Kacang menyebabkan gatal",
            "disease_history_status": "yes",
            "disease_history_name": "Asma",
            "disease_history_details": "Menggunakan inhaler",
        },
    )

    assert response.status_code == 200
    assert b"Pemeriksaan awal tersimpan" in response.data
    assert any(
        "UPDATE kunjungan SET status=?" in query
        and parameters[0] == "waiting_doctor"
        for query, parameters in queries
    )
    assert any(
        "record_patient_health_history" in query
        and parameters == (
            41,
            "food",
            "Kacang menyebabkan gatal",
            "yes",
            "Asma",
            "Menggunakan inhaler",
        )
        for query, parameters in queries
    )
    assert not any("INSERT INTO diagnosis" in query for query, _ in queries)


def test_farmasi_tidak_dapat_membuat_resep_atau_mencatat_pembayaran(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "pharmacist")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        token = login_session["csrf_token"]

    create_response = client.post(
        "/resep",
        base_url="https://localhost",
        data={"csrf_token": token},
    )
    payment_response = client.post(
        "/resep/1/bayar",
        base_url="https://localhost",
        data={"csrf_token": token},
    )

    assert create_response.status_code == 403
    assert payment_response.status_code == 403


@pytest.mark.parametrize("role", ["doctor", "nutritionist"])
def test_hanya_petugas_dapat_mengedit_pasien_di_supabase(monkeypatch, role):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    response = client.get(
        "/pasien/1/edit", base_url="https://localhost"
    )

    assert response.status_code == 403


@pytest.mark.parametrize("role", ["doctor", "nutritionist"])
def test_hanya_petugas_dapat_mengedit_kunjungan_di_supabase(monkeypatch, role):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302

    response = client.get(
        "/kunjungan/1/edit", base_url="https://localhost"
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    ("role", "expected_scope", "expected_parameters"),
    [
        ("doctor", "k.doctor_name=?", ("dr. Dokter Uji",)),
        ("nutritionist", "k.kode_poli='GZI'", ()),
    ],
)
def test_pemeriksaan_dibatasi_ke_penugasan_peran(
    monkeypatch, role, expected_scope, expected_parameters
):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            return _FakeResult([])

        def rollback(self):
            pass

        def close(self):
            pass

    import app.routes

    def fake_get_db(database, claims):
        assert database.startswith("postgresql://")
        assert claims["app_metadata"]["role"] == role
        return FakeConnection()

    monkeypatch.setattr(app.routes, "get_db", fake_get_db)

    response = client.get("/pemeriksaan", base_url="https://localhost")

    assert response.status_code == 200
    visit_queries = [
        (query, parameters)
        for query, parameters in queries
        if "FROM kunjungan" in query or "FROM pemeriksaan" in query
    ]
    assert len(visit_queries) == 2
    assert all(
        expected_scope in query
        and (
            parameters[-len(expected_parameters):] == expected_parameters
            if expected_parameters else True
        )
        for query, parameters in visit_queries
    )
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]
    response = client.post(
        "/pemeriksaan",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "kunjungan_id": "1",
            "tekanan_sistolik": "120",
            "tekanan_diastolik": "80",
            "suhu": "36.7",
            "berat": "60",
            "tinggi": "170",
            "merokok": "0",
            "subjektif": "Keluhan uji",
            "objektif_fisik": "Pemeriksaan dalam batas wajar",
            "kode_icd": "J06.9",
            "nama_diagnosis": "ISPA, tidak spesifik",
            "assessment": "Stabil",
            "plan": "Kontrol",
        },
    )

    assert response.status_code == 200
    detail_queries = [
        (query, parameters)
        for query, parameters in queries
        if "FROM kunjungan" in query and "WHERE k.id=?" in query
    ]
    assert len(detail_queries) == 1
    assert expected_scope in detail_queries[0][0]
    assert detail_queries[0][1] == (1, *expected_parameters)


@pytest.mark.parametrize(
    ("role", "expected_scope", "expected_parameters"),
    [
        ("doctor", "k.doctor_name=?", ("dr. Dokter Uji",)),
        ("nutritionist", "UPPER(TRIM(k.kode_poli))='GZI'", ()),
    ],
)
def test_pemetaan_satusehat_dibatasi_ke_cakupan_peran(
    monkeypatch, role, expected_scope, expected_parameters
):
    client, login_response = _remote_client_for_role(monkeypatch, role)
    assert login_response.status_code == 302
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            return _FakeResult([])

        def close(self):
            pass

    import app.routes

    monkeypatch.setattr(
        app.routes, "get_db", lambda *args: FakeConnection()
    )
    response = client.get("/satusehat", base_url="https://localhost")

    assert response.status_code == 200
    visit_query = next(query for query, _ in queries if "FROM kunjungan k" in query)
    visit_parameters = next(
        parameters for query, parameters in queries if "FROM kunjungan k" in query
    )
    assert expected_scope in visit_query
    assert visit_parameters == expected_parameters


@pytest.mark.parametrize("visit_status", ["in_progress", "sedang diperiksa"])
def test_dokter_dapat_menyimpan_pemeriksaan_kunjungan_tugas(
    monkeypatch, visit_status
):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as login_session:
        csrf = login_session["csrf_token"]
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "WHERE k.id=?" in query:
                return _FakeResult([{
                    "id_nakes": 7,
                    "kode_poli": "UMU",
                    "status": visit_status,
                    "doctor_name": "dr. Dokter Uji",
                    "pasien_id": 41,
                    "has_examination": True,
                    "has_diagnosis": True,
                    "no_rm": "RM0000041",
                    "triage_subjektif": "Keluhan sebelumnya",
                    "triage_objektif": "Tekanan darah: 120/80 mmHg",
                }])
            return _FakeResult([])

        def executemany(self, query, parameters):
            queries.append((query, parameters))

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.post(
        "/pemeriksaan",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "kunjungan_id": "41",
            "kode_icd": "J06.9",
            "nama_diagnosis": "ISPA, tidak spesifik",
            "assessment": "Stabil",
            "plan": "Kontrol",
        },
    )

    assert response.status_code == 200
    assert b"Pemeriksaan SOAP, diagnosis, dan tindakan berhasil disimpan." in response.data
    assert "AND k.doctor_name=?" in queries[0][0]
    assert queries[0][1] == (41, "dr. Dokter Uji")
    examination = next(
        parameters for query, parameters in queries
        if "INSERT INTO pemeriksaan" in query
    )
    assert examination[1:3] == (
        "Keluhan sebelumnya",
        "Tekanan darah: 120/80 mmHg",
    )
    assert any(
        "UPDATE kunjungan SET status=?" in query and parameters[0] == "finished"
        for query, parameters in queries
    )


def test_dokter_dapat_input_pada_kunjungan_sedang_diperiksa_legacy(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "SELECT k.id, TRIM(k.kode_poli)" in query:
                return _FakeResult([{
                    "id": 41,
                    "kode_poli": "UMU",
                    "status": "sedang diperiksa",
                    "nomor_antrean": 2,
                    "nama_poli": "Poli Umum",
                    "no_rm": "RM0000041",
                    "nama": "Pasien Uji",
                    "triage_subjektif": "Keluhan triase",
                    "triage_objektif": "Hasil triase",
                }])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes
    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    response = client.get("/pemeriksaan", base_url="https://localhost")

    assert response.status_code == 200
    assert b'name="assessment"' in response.data
    assert b"Keluhan triase" in response.data
    assert b"Hasil triase" in response.data
    assert b"Tidak ada kunjungan siap" not in response.data
    assert not any("UPDATE kunjungan SET status=?" in query for query, _ in queries)


def test_dashboard_ahli_gizi_hanya_mengambil_data_poli_gizi(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "nutritionist")
    assert login_response.status_code == 302
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append(query)
            if "COUNT(*) AS total" in query:
                assert parameters == (date.today(),)
                return _FakeResult([{"total": 0, "waiting": 0, "today": 0}])
            assert not parameters
            if "SELECT k.id, k.tanggal, k.status, k.kode_poli" in query:
                return _FakeResult([{
                    "id": 8,
                    "tanggal": date.today().isoformat(),
                    "status": "waiting_doctor",
                    "kode_poli": "GZI",
                    "nomor_antrean": 3,
                    "no_rm": "RM0000008",
                    "nama": "Pasien Gizi",
                }])
            return _FakeResult([])

        def close(self):
            pass

    import app.routes

    def fake_get_db(database, claims):
        assert database.startswith("postgresql://")
        assert claims["app_metadata"]["role"] == "nutritionist"
        return FakeConnection()

    monkeypatch.setattr(app.routes, "get_db", fake_get_db)

    response = client.get("/", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Dashboard Nutrision / Ahli Gizi" in response.data
    assert b"data-queue-call" not in response.data
    assert b"GZI-003" in response.data
    assert "k.kode_poli='GZI'" in queries[0]
    assert "k.kode_poli='GZI'" in queries[1]
    assert "k.kode_poli='GZI'" in queries[2]


def test_doctor_cannot_register_patient_in_supabase_mode(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    def fake_sign_in(app, email, password):
        return {
            "access_token": "private-access-token",
            "refresh_token": "private-refresh-token",
            "user": {
                "id": "doctor-user",
                "app_metadata": {"role": "doctor", "doctor_name": "dr. Dokter"},
            },
        }

    def fake_get_auth_user(app, access_token):
        assert access_token == "private-access-token"
        return {
            "id": "doctor-user",
            "app_metadata": {"role": "doctor", "doctor_name": "dr. Dokter"},
        }

    import app.auth
    monkeypatch.setattr(app.auth, "sign_in", fake_sign_in)
    monkeypatch.setattr(app.auth, "get_auth_user", fake_get_auth_user)
    client = create_app({"TESTING": True}).test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    login_response = client.post(
        "/login",
        base_url="https://localhost",
        data={"email": "doctor@example.test", "password": "not-a-real-password", "csrf_token": token},
    )

    assert login_response.status_code == 302
    assert "private-access-token" not in login_response.headers.get("Set-Cookie", "")
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]
    response = client.post(
        "/api/patients",
        base_url="https://localhost",
        json={},
        headers={"X-CSRF-Token": csrf},
    )
    assert response.status_code == 403


def _patient_remote_client(monkeypatch, database_connection):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    def fake_sign_in(app, email, password):
        return {
            "access_token": "private-patient-access-token",
            "refresh_token": "private-patient-refresh-token",
            "user": {
                "id": "patient-user",
                "app_metadata": {"role": "patient"},
            },
        }

    def fake_get_auth_user(app, access_token):
        assert access_token == "private-patient-access-token"
        return {
            "id": "patient-user",
            "app_metadata": {"role": "patient"},
        }

    import app.auth
    import app.routes
    monkeypatch.setattr(app.auth, "sign_in", fake_sign_in)
    monkeypatch.setattr(app.auth, "get_auth_user", fake_get_auth_user)
    monkeypatch.setattr(
        app.routes,
        "get_db",
        lambda database, claims: database_connection(claims),
    )
    client = create_app({"TESTING": True}).test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    response = client.post(
        "/login",
        base_url="https://localhost",
        data={
            "email": "patient@example.test",
            "password": "not-a-real-password",
            "csrf_token": token,
        },
    )
    return client, response


class _FakeResult:
    def __init__(self, rows):
        self.rows = rows
        self.rowcount = 0

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


def test_portal_pasien_hanya_menampilkan_data_akun_tertaut(monkeypatch):
    queries = []
    patient = {"id": 41,     "no_rm": "RM0000041",
    "triage_subjektif": "Keluhan sebelumnya",
    "triage_objektif": "Tekanan darah: 120/80 mmHg", "nama": "Ayu Fiktif"}

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append((query, parameters))
            if "FROM pasien_auth pa" in query:
                assert parameters == ("patient-user",)
                return _FakeResult([patient])
            assert parameters == (41,)
            if "FROM diagnosis d" in query:
                return _FakeResult([{
                    "kode_icd": "J06.9",
                    "nama_diagnosis": "Diagnosis uji",
                    "tanggal": "2026-12-01",
                    "nama_poli": "Poli Umum",
                }])
            if "FROM resep r" in query:
                return _FakeResult([{
                    "nomor_resep": "RSP-UJI",
                    "tanggal": "2026-12-01",
                    "status": "dikirim",
                    "nama_obat": "Parasetamol",
                    "kekuatan": "500 mg",
                    "jumlah": 10,
                    "aturan_pakai": "3x sehari",
                }])
            if "FROM kunjungan k" in query:
                return _FakeResult([{
                    "id": 13,
                    "tanggal": "2026-12-01",
                    "status": "finished",
                    "nama_poli": "Poli Umum",
                    "doctor_name": "dr. Maya Fiktif",
                }])
            pytest.fail(f"Query portal pasien tidak dikenali: {query}")

        def close(self):
            pass

    def fake_get_db(claims):
        assert claims["sub"] == "patient-user"
        assert claims["app_metadata"]["role"] == "patient"
        return FakeConnection()

    client, login_response = _patient_remote_client(monkeypatch, fake_get_db)
    assert login_response.status_code == 302
    assert login_response.headers["Location"].endswith("/portal-pasien")

    restricted_page = client.get("/pasien", base_url="https://localhost")
    assert restricted_page.status_code == 302
    assert restricted_page.headers["Location"].endswith("/portal-pasien")
    assert not queries

    response = client.get("/portal-pasien", base_url="https://localhost")
    assert response.status_code == 200
    assert b"Ayu Fiktif" in response.data
    assert b"RM0000041" in response.data
    assert b"Diagnosis uji" in response.data
    assert b"Parasetamol" in response.data
    assert len(queries) == 4


def test_portal_pasien_meminta_pemetaan_manual(monkeypatch):
    class FakeConnection:
        def execute(self, query, parameters=()):
            assert "FROM pasien_auth pa" in query
            assert parameters == ("patient-user",)
            return _FakeResult([])

        def close(self):
            pass

    client, login_response = _patient_remote_client(
        monkeypatch, lambda claims: FakeConnection()
    )
    assert login_response.status_code == 302

    response = client.get("/portal-pasien", base_url="https://localhost")

    assert response.status_code == 200
    assert b"Akun belum terhubung ke rekam medis" in response.data
    assert b"RM0000041" not in response.data


def test_portal_pasien_tidak_tersedia_di_mode_sqlite(client):
    response = client.get("/portal-pasien")

    assert response.status_code == 404


def test_dashboard_dokter_membatasi_ringkasan_ke_penugasan(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    def fake_sign_in(app, email, password):
        return {
            "access_token": "private-doctor-access-token",
            "refresh_token": "private-doctor-refresh-token",
            "user": {
                "id": "doctor-user",
                "app_metadata": {
                    "role": "doctor",
                    "doctor_name": "dr. Maya Fiktif",
                },
            },
        }

    def fake_get_auth_user(app, access_token):
        assert access_token == "private-doctor-access-token"
        return {
            "id": "doctor-user",
            "app_metadata": {
                "role": "doctor",
                "doctor_name": "dr. Maya Fiktif",
            },
        }

    import app.auth
    import app.routes
    monkeypatch.setattr(app.auth, "sign_in", fake_sign_in)
    monkeypatch.setattr(app.auth, "get_auth_user", fake_get_auth_user)
    calls = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            calls.append(query)
            if "FROM tenaga_kesehatan n" in query:
                assert parameters == ("dr. Maya Fiktif",)
                return _FakeResult([{
                    "kode_dokter": "DR-UMU-001",
                    "schedule_nakes_id": 1,
                    "hari": "Selasa",
                    "jam_mulai": "08:00",
                    "jam_selesai": "12:00",
                    "status": "Aktif",
                    "kuota_pasien": 20,
                    "durasi_pelayanan": 15,
                    "kode_poli": "UMU",
                    "nama_poli": "Poli Umum",
                }])
            if "k.tanggal>=?" in query:
                assert parameters == ("dr. Maya Fiktif", date.today())
                return _FakeResult([{
                    "id": 9,
                    "tanggal": date.today().isoformat(),
                    "status": "planned",
                    "kode_poli": "UMU",
                    "nomor_antrean": 4,
                    "nama_poli": "Poli Umum",
                    "no_rm": "RM0000009",
                    "nama": "Pasien Menunggu Triase",
                }])
            assert "doctor_name=?" in query
            assert parameters[-1] == "dr. Maya Fiktif"
            if "COUNT(*) AS total" in query:
                assert parameters[0] == date.today()
                return _FakeResult([{"total": 3, "pending": 1, "today": 1}])
            if "LEFT JOIN diagnosis d" in query:
                return _FakeResult([{
                    "tanggal": date.today().isoformat(),
                    "nama": "Pasien Uji",
                    "nama_poli": "Poli Umum",
                    "kode_icd": "J06.9",
                    "nama_diagnosis": "Diagnosis uji",
                }])
            return _FakeResult([{
                "id": 8,
                "tanggal": date.today().isoformat(),
                "status": "Menunggu",
                "kode_poli": "UMU",
                "nomor_antrean": 3,
                "nama_poli": "Poli Umum",
                "no_rm": "RM0000008",
                "nama": "Pasien Uji",
            }])

        def close(self):
            pass

    monkeypatch.setattr(
        app.routes,
        "get_db",
        lambda database, claims: FakeConnection(),
    )
    client = create_app({"TESTING": True}).test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    login_response = client.post(
        "/login",
        base_url="https://localhost",
        data={
            "email": "doctor@example.test",
            "password": "not-a-real-password",
            "csrf_token": token,
        },
    )
    response = client.get("/", base_url="https://localhost")

    assert login_response.status_code == 302
    assert login_response.headers["Location"].endswith("/")
    assert response.status_code == 200
    assert b"Selamat bertugas, dr. Maya Fiktif" in response.data
    assert b"Dashboard Dokter" in response.data
    assert b"08:00" in response.data
    assert b"Antrean pasien" in response.data
    assert b"Kunjungan terjadwal menunggu triase" in response.data
    assert b"Pasien Menunggu Triase" in response.data
    assert b"Menunggu pemeriksaan" in response.data
    assert b"Pasien Uji" in response.data
    assert b"data-queue-call" not in response.data
    assert b"/kunjungan/8/status" in response.data
    assert b'name="action" value="start_exam"' in response.data
    assert any("waiting_doctor" in query for query in calls)
    assert any("menunggu dokter" in query.lower() for query in calls)
    assert b"10 Diagnosis Teratas" not in response.data
    assert len(calls) == 5


def test_dashboard_petugas_menampilkan_antrian_hari_ini(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "public-test-key")
    monkeypatch.setenv(
        "SUPABASE_DB_URL",
        "postgresql://postgres:example-password@db.example.supabase.co/postgres",
    )
    monkeypatch.setenv("SECRET_KEY", "test-session-secret-that-is-long-enough")

    def fake_sign_in(app, email, password):
        return {
            "access_token": "private-staff-access-token",
            "refresh_token": "private-staff-refresh-token",
            "user": {
                "id": "staff-user",
                "app_metadata": {"role": "clinic_staff"},
            },
        }

    def fake_get_auth_user(app, access_token):
        assert access_token == "private-staff-access-token"
        return {
            "id": "staff-user",
            "app_metadata": {"role": "clinic_staff"},
        }

    import app.auth
    import app.routes
    monkeypatch.setattr(app.auth, "sign_in", fake_sign_in)
    monkeypatch.setattr(app.auth, "get_auth_user", fake_get_auth_user)
    queries = []

    class FakeConnection:
        def execute(self, query, parameters=()):
            queries.append(query)
            if "FROM jadwal_praktik j" in query:
                days = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
                assert parameters == (days[date.today().weekday()],)
                return _FakeResult([{
                    "nama": "Dokter Uji",
                    "kode_dokter": "DR-UMU-001",
                    "nama_poli": "Poli Umum",
                    "jam_mulai": "08:00",
                    "jam_selesai": "12:00",
                    "kuota_pasien": 20,
                }])
            assert parameters == (date.today(),)
            if "COUNT(*) AS total" in query:
                return _FakeResult([{
                    "total": 3,
                    "pending": 2,
                    "finished": 1,
                    "total_pasien": 12,
                }])
            if "GROUP BY pl.kode_poli" in query:
                return _FakeResult([{
                    "kode_poli": "UMU",
                    "nama_poli": "Poli Umum",
                    "jumlah": 3,
                }])
            return _FakeResult([{
                "tanggal": date.today().isoformat(),
                "no_rm": "RM0000008",
                "nama": "Pasien Uji",
                "nama_poli": "Poli Umum",
                "status": "antre",
                "doctor_name": "dr. Maya Fiktif",
            }])

        def close(self):
            pass

    monkeypatch.setattr(
        app.routes,
        "get_db",
        lambda database, claims: FakeConnection(),
    )
    client = create_app({"TESTING": True}).test_client()

    login_page = client.get("/login", base_url="https://localhost")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
    login_response = client.post(
        "/login",
        base_url="https://localhost",
        data={
            "email": "staff@example.test",
            "password": "not-a-real-password",
            "csrf_token": token,
        },
    )
    response = client.get("/", base_url="https://localhost")

    assert login_response.status_code == 302
    assert response.status_code == 200
    assert b"Dashboard Pendaftaran" in response.data
    assert b">Data Pasien</a>" in response.data
    assert b"Kunjungan hari ini" in response.data
    assert b"Dokter Uji" in response.data
    assert b"Antrean hari ini" in response.data
    assert b"Pasien Uji" in response.data
    assert len(queries) == 4


def _add_lab_catalog_test(client, *, loinc_code, name, specimen, method, unit, reference):
    con = sqlite3.connect(client.application.config["DATABASE"])
    existing = con.execute(
        "SELECT id FROM lab_test_catalog WHERE loinc_code=?", (loinc_code,)
    ).fetchone()
    if existing:
        con.close()
        return existing[0]
    con.close()

    response = client.post(
        "/admin/laboratorium",
        data={
            "loinc_code": loinc_code,
            "loinc_source": f"https://loinc.org/{loinc_code}",
            "nama_pemeriksaan": name,
            "spesimen": specimen,
            "metode": method,
            "satuan": unit,
            "nilai_rujukan": reference,
        },
    )
    assert response.status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    row = con.execute(
        "SELECT id FROM lab_test_catalog WHERE loinc_code=?", (loinc_code,)
    ).fetchone()
    con.close()
    assert row is not None
    return row[0]


def test_katalog_laboratorium_tidak_mengarang_atau_menerima_loinc_tak_cocok(client):
    con = sqlite3.connect(client.application.config["DATABASE"])
    baseline = con.execute("SELECT COUNT(*) FROM lab_test_catalog").fetchone()[0]
    assert baseline >= 0
    con.close()

    response = client.post(
        "/admin/laboratorium",
        data={
            "loinc_code": "1234-5",
            "loinc_source": "https://loinc.org/9999-9",
            "nama_pemeriksaan": "Pemeriksaan uji",
            "spesimen": "Spesimen uji",
            "metode": "Metode uji",
            "satuan": "Satuan uji",
            "nilai_rujukan": "Tidak tersedia",
        },
    )

    assert response.status_code == 200
    assert b"kode LOINC dan URL sumber resmi" in response.data
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT COUNT(*) FROM lab_test_catalog"
    ).fetchone()[0] == baseline
    con.close()


def test_tarif_perkiraan_tersimpan_di_master_lokal(client):
    con = sqlite3.connect(client.application.config["DATABASE"])
    lab_tariff = con.execute(
        "SELECT tarif FROM lab_test_catalog WHERE loinc_code='718-7'"
    ).fetchone()
    procedure_tariff = con.execute(
        """SELECT tarif FROM tarif_tindakan
           WHERE nama_tindakan='Pemeriksaan gigi'"""
    ).fetchone()
    con.close()

    assert lab_tariff is not None
    assert lab_tariff[0] == 25000
    assert procedure_tariff is not None
    assert procedure_tariff[0] == 50000


def test_alur_laboratorium_dokter_hasil_fhir_dan_cetak(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'Keluhan uji', 'dr. Maya Pratiwi (Fiktif)', 1,
                   'planned')""",
        (pasien_id, date.today().isoformat()),
    ).lastrowid
    con.commit()
    con.close()

    hemoglobin_id = _add_lab_catalog_test(
        client,
        loinc_code="718-7",
        name="Hemoglobin [Mass/volume] in Blood",
        specimen="Whole blood",
        method="Automated hematology analyzer",
        unit="g/dL",
        reference="Laboratory-specific reference interval",
    )
    covid_id = _add_lab_catalog_test(
        client,
        loinc_code="94500-6",
        name="SARS-CoV-2 RNA [Presence] in Respiratory specimen",
        specimen="Respiratory specimen",
        method="Nucleic acid amplification",
        unit="Qualitative",
        reference="Not applicable",
    )

    doctor_response = client.post(
        "/pemeriksaan",
        data={
            "kunjungan_id": str(visit_id),
            "tekanan_sistolik": "120",
            "tekanan_diastolik": "80",
            "suhu": "36.7",
            "berat": "60",
            "tinggi": "170",
            "merokok": "0",
            "subjektif": "Keluhan uji",
            "objektif_fisik": "Pemeriksaan dalam batas wajar",
            "kode_icd": "J06.9",
            "nama_diagnosis": "ISPA, tidak spesifik",
            "assessment": "Pemeriksaan lanjutan diperlukan",
            "plan": "Pemeriksaan laboratorium",
            "lab_test_ids": [str(hemoglobin_id), str(covid_id)],
        },
    )
    assert doctor_response.status_code == 200
    assert b"Kunjungan menunggu hasil laboratorium" in doctor_response.data

    con = sqlite3.connect(client.application.config["DATABASE"])
    con.row_factory = sqlite3.Row
    orders = con.execute(
        "SELECT id, test_id, status FROM lab_orders WHERE kunjungan_id=? ORDER BY id",
        (visit_id,),
    ).fetchall()
    assert len(orders) == 2
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (visit_id,)
    ).fetchone()["status"] == "awaiting_lab"
    assert con.execute(
        "SELECT COUNT(*) FROM fhir_mentah WHERE jenis_resource='ServiceRequest'"
    ).fetchone()[0] == 2
    con.close()

    first_order_id, second_order_id = (order["id"] for order in orders)
    assert client.post(
        f"/laboratorium/{first_order_id}/status",
        data={"status": "diproses"},
    ).status_code == 302
    assert client.post(
        f"/laboratorium/{first_order_id}/status",
        data={
            "status": "selesai",
            "result_numeric": "13.2",
            "result_text": "",
            "unit": "g/dL",
            "reference_range": "Laboratory-specific reference interval",
        },
    ).status_code == 302

    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (visit_id,)
    ).fetchone()[0] == "awaiting_lab"
    con.close()

    assert client.post(
        f"/laboratorium/{second_order_id}/status",
        data={"status": "diproses"},
    ).status_code == 302
    assert client.post(
        f"/laboratorium/{second_order_id}/status",
        data={
            "status": "selesai",
            "result_numeric": "",
            "result_text": "Tidak terdeteksi",
            "unit": "Qualitative",
            "reference_range": "Not applicable",
        },
    ).status_code == 302

    con = sqlite3.connect(client.application.config["DATABASE"])
    con.row_factory = sqlite3.Row
    assert con.execute(
        "SELECT status FROM kunjungan WHERE id=?", (visit_id,)
    ).fetchone()["status"] == "waiting_doctor"
    fhir_rows = con.execute(
        """SELECT jenis_resource, isi FROM fhir_mentah
           WHERE jenis_resource IN ('ServiceRequest', 'Specimen', 'Observation',
                                    'DiagnosticReport')"""
    ).fetchall()
    con.close()
    resource_types = [row["jenis_resource"] for row in fhir_rows]
    assert resource_types.count("ServiceRequest") == 2
    assert resource_types.count("Specimen") == 2
    assert resource_types.count("DiagnosticReport") == 2
    result_resources = [
        json.loads(row["isi"])
        for row in fhir_rows
        if row["jenis_resource"] == "Observation"
        and json.loads(row["isi"]).get("id", "").startswith("OBS-LAB-")
    ]
    assert len(result_resources) == 2
    assert any(resource.get("valueQuantity", {}).get("value") == 13.2
               for resource in result_resources)
    assert any(resource.get("valueString") == "Tidak terdeteksi"
               for resource in result_resources)

    satusehat_bundle = client.get(
        f"/api/satu-sehat/laboratorium/{visit_id}"
    )
    assert satusehat_bundle.status_code == 200
    bundle = satusehat_bundle.get_json()
    assert bundle["resourceType"] == "Bundle"
    assert bundle["identifier"]["system"] == (
        "https://siraja-rme.local/satusehat/mapping"
    )
    bundle_types = {
        entry["resource"]["resourceType"]
        for entry in bundle["entry"]
    }
    assert {"ServiceRequest", "Specimen", "Observation", "DiagnosticReport"} <= bundle_types

    print_response = client.get(
        f"/laboratorium/kunjungan/{visit_id}/cetak"
    )
    assert print_response.status_code == 200
    assert b"RM0000101" in print_response.data
    assert b"13.2" in print_response.data
    assert b"Tidak terdeteksi" in print_response.data


def test_petugas_laboratorium_dibatasi_ke_role_yang_diizinkan(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "doctor")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]

    response = client.post(
        "/laboratorium/1/status",
        base_url="https://localhost",
        data={"csrf_token": csrf, "status": "diproses"},
    )

    assert response.status_code == 403


def test_billing_per_kunjungan_mencakup_obat_lab_tindakan_dan_kuitansi(client):
    assert _register_test_patient(client).status_code == 302
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_id = con.execute(
        "SELECT id FROM pasien WHERE no_rm='RM0000101'"
    ).fetchone()[0]
    con.execute(
        """INSERT INTO obat
           (kode_obat, nama_obat, kekuatan, satuan, stok, harga_satuan)
           VALUES ('BILL001', 'Obat Uji Billing', '500 mg', 'tablet', 20, 0)"""
    )
    visit_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'Keluhan uji', 'dr. Maya Pratiwi (Fiktif)', 1,
                   'finished')""",
        (pasien_id, date.today().isoformat()),
    ).lastrowid
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal, tindakan)
           VALUES (?, 'Keluhan', 'Hasil', 'Stabil', 'Kontrol', ?,
                   'Tindakan Klinik Uji')""",
        (visit_id, date.today().isoformat()),
    )
    rx_id = con.execute(
        """INSERT INTO resep
           (nomor_resep, kunjungan_id, tanggal, dibuat_oleh)
           VALUES ('RSP-BILL-UJI', ?, ?, 'Dokter Uji')""",
        (visit_id, date.today().isoformat()),
    ).lastrowid
    con.execute(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'BILL001', 2, '2 kali sehari')""",
        (rx_id,),
    )
    lab_id = con.execute(
        "SELECT id FROM lab_test_catalog WHERE loinc_code='718-7'"
    ).fetchone()[0]
    con.execute(
        """INSERT INTO lab_orders
           (kunjungan_id, test_id, requested_by, status, requested_at,
            result_numeric, unit, reference_range)
           VALUES (?, ?, 'Dokter Uji', 'selesai', ?, 13.2, 'g/dL', 'Lab-specific')""",
        (visit_id, lab_id, datetime.now().astimezone().isoformat(timespec="seconds")),
    )
    con.commit()
    con.close()

    assert client.post(
        "/admin/billing-settings",
        data={
            "action": "clinic",
            "nama": "Klinik Uji",
            "alamat": "Jalan Uji 1",
            "telepon": "021-000000",
            "email": "uji@example.test",
            "izin": "IZIN-UJI",
        },
    ).status_code == 302
    assert client.post(
        "/admin/billing-settings",
        data={"action": "medicine", "kode_obat": "BILL001", "harga_satuan": "2500"},
    ).status_code == 302
    assert client.post(
        "/admin/billing-settings",
        data={"action": "lab", "test_id": str(lab_id), "tarif": "6000"},
    ).status_code == 302
    assert client.post(
        "/admin/billing-settings",
        data={
            "action": "procedure_add",
            "kode_tindakan": "TIN-UJI",
            "nama_tindakan": "Tindakan Klinik Uji",
            "tarif": "5000",
        },
    ).status_code == 302

    billing_page = client.get("/billing")
    assert billing_page.status_code == 200
    assert b"Rp16000" in billing_page.data
    con = sqlite3.connect(client.application.config["DATABASE"])
    con.row_factory = sqlite3.Row
    invoice = con.execute(
        """SELECT id, total_tagihan, total_bayar, status
           FROM billing_invoices WHERE kunjungan_id=?""",
        (visit_id,),
    ).fetchone()
    items = con.execute(
        """SELECT jenis, subtotal FROM billing_invoice_items
           WHERE invoice_id=? ORDER BY jenis""",
        (invoice["id"],),
    ).fetchall()
    con.close()
    assert (invoice["total_tagihan"], invoice["total_bayar"], invoice["status"]) == (
        16000, 0, "belum_bayar"
    )
    assert [(row["jenis"], row["subtotal"]) for row in items] == [
        ("laboratorium", 6000),
        ("obat", 5000),
        ("tindakan", 5000),
    ]

    invoice_id = invoice["id"]
    assert client.post(
        f"/resep/{rx_id}/serahkan",
        data={},
    ).status_code == 302
    early_handover = client.post(
        f"/resep/{rx_id}/serahkan", data={}, follow_redirects=True
    )
    assert early_handover.status_code == 200
    assert b"Pembayaran harus lunas" in early_handover.data
    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT status FROM resep WHERE id=?", (rx_id,)
    ).fetchone()[0] == "sedang_disiapkan"
    con.close()

    assert client.post(
        f"/billing/{invoice_id}/bayar",
        data={
            "jumlah_bayar": "10000",
            "metode_pembayaran": "Tunai",
            "mulai": date.today().replace(day=1).isoformat(),
            "sampai": date.today().isoformat(),
        },
    ).status_code == 302
    blocked_handover = client.post(
        f"/resep/{rx_id}/serahkan", data={}, follow_redirects=True
    )
    assert blocked_handover.status_code == 200
    assert b"Pembayaran harus lunas" in blocked_handover.data

    assert client.post(
        f"/billing/{invoice_id}/bayar",
        data={
            "jumlah_bayar": "6000",
            "metode_pembayaran": "Transfer",
            "mulai": date.today().replace(day=1).isoformat(),
            "sampai": date.today().isoformat(),
        },
    ).status_code == 302
    assert client.post(
        f"/resep/{rx_id}/serahkan",
        data={},
    ).status_code == 302

    receipt = client.get(f"/billing/{invoice_id}/kuitansi")
    assert receipt.status_code == 200
    assert b"Klinik Uji" in receipt.data
    assert b"Obat Uji Billing" in receipt.data
    assert b"Hemoglobin [Mass/volume] in Blood" in receipt.data
    assert b"Tindakan Klinik Uji" in receipt.data
    assert b"Rp16000" in receipt.data
    finance_report = client.get(
        f"/laporan-keuangan?mulai={date.today().replace(day=1)}&sampai={date.today()}"
    )
    assert finance_report.status_code == 200
    assert b"Pembayaran diterima pada periode" in finance_report.data
    assert b"Tunggakan" in finance_report.data


def test_billing_ui_baru_periode_modal_tabs_dan_cegah_nominal_negatif(client):
    assert _register_test_patient(client).status_code == 302
    assert client.post("/pasien", data={
        "nik": "9999010101800099",
        "nama": "Pasien Tunggakan Uji",
        "tanggal_lahir": "1985-05-05",
        "jenis_kelamin": "PEREMPUAN",
        "cara_bayar": "UMUM",
        "bpjs": "",
        "alamat": "Jalan Melati 2",
    }).status_code == 302

    today_iso = date.today().isoformat()
    con = sqlite3.connect(client.application.config["DATABASE"])
    pasien_rows = con.execute(
        "SELECT id FROM pasien ORDER BY id"
    ).fetchall()
    pasien_1_id = pasien_rows[0][0]
    pasien_2_id = pasien_rows[1][0]

    con.execute(
        """INSERT INTO obat
           (kode_obat, nama_obat, kekuatan, satuan, stok, harga_satuan)
           VALUES ('BILL002', 'Obat Uji Dua', '500 mg', 'tablet', 30, 2500)"""
    )

    visit_1_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'Kontrol 1', 'dr. Maya Pratiwi (Fiktif)', 1, 'finished')""",
        (pasien_1_id, today_iso),
    ).lastrowid
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal, tindakan)
           VALUES (?, 'Keluhan 1', 'Objektif 1', 'Baik', 'Obat', ?, 'Tindakan Tarif Belum Diatur')""",
        (visit_1_id, today_iso),
    )
    rx_1_id = con.execute(
        """INSERT INTO resep
           (nomor_resep, kunjungan_id, tanggal, dibuat_oleh)
           VALUES ('RSP-NEG-1', ?, ?, 'Dokter Uji')""",
        (visit_1_id, today_iso),
    ).lastrowid
    con.execute(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'BILL002', 2, '2 kali sehari')""",
        (rx_1_id,),
    )
    # Simulasi migrasi tagihan lama yang kelebihan bayar (7000 untuk obat 5000)
    con.execute(
        """INSERT INTO tagihan
           (resep_id, jumlah_tagihan, jumlah_bayar, status, metode_pembayaran, waktu_bayar)
           VALUES (?, 5000, 7000, 'lunas', 'Tunai', ?)""",
        (rx_1_id, today_iso),
    )

    visit_2_id = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, id_nakes, status)
           VALUES (?, 'UMU', ?, 'Kontrol 2', 'dr. Maya Pratiwi (Fiktif)', 1, 'finished')""",
        (pasien_2_id, today_iso),
    ).lastrowid
    rx_2_id = con.execute(
        """INSERT INTO resep
           (nomor_resep, kunjungan_id, tanggal, dibuat_oleh)
           VALUES ('RSP-DEBT-2', ?, ?, 'Dokter Uji')""",
        (visit_2_id, today_iso),
    ).lastrowid
    con.execute(
        """INSERT INTO detail_resep
           (resep_id, kode_obat, jumlah, aturan_pakai)
           VALUES (?, 'BILL002', 4, '3 kali sehari')""",
        (rx_2_id,),
    )
    con.commit()
    con.close()

    billing_page = client.get("/billing")
    assert billing_page.status_code == 200
    html = billing_page.data.decode("utf-8")

    # 1. Filter periode tersembunyi di balik tombol toggle
    assert 'id="billing-period-toggle"' in html
    assert "Filter Periode" in html
    assert 'id="billing-period-popover" hidden' in html
    assert "Periode aktif" in html

    # 2. Tidak ada form input pembayaran di tiap baris tabel, hanya di dalam modal
    assert html.count('name="jumlah_bayar"') == 1
    assert 'id="billing-payment-dialog"' in html
    assert "Proses Pembayaran" in html

    # 3. Tab status terpisah & tidak ada nilai negatif (-2000)
    assert 'data-billing-tab="belum_bayar"' in html
    assert 'data-billing-tab="lunas"' in html
    assert 'data-billing-tab="tunggakan"' in html
    assert "-2000" not in html
    assert "Tarif belum lengkap" in html

    # 4. Payload JSON modal valid & non-negatif
    payload_match = re.search(
        r'<script id="billing-invoices-data" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert payload_match is not None
    invoices_data = json.loads(payload_match.group(1))
    inv_1 = next(item for item in invoices_data if item["kunjungan_id"] == visit_1_id)
    inv_2 = next(item for item in invoices_data if item["kunjungan_id"] == visit_2_id)
    assert inv_1["total_tagihan"] == 5000.0
    assert inv_1["total_bayar"] == 7000.0
    assert inv_1["sisa_tagihan"] == 0.0
    assert inv_1["kelebihan_bayar"] == 2000.0
    assert inv_1["tarif_belum_diatur"] == 1
    assert inv_2["sisa_tagihan"] == 10000.0

    # Kuitansi dan laporan keuangan juga bebas nilai negatif
    receipt_before = client.get(inv_1["receipt_url"])
    assert receipt_before.status_code == 200
    assert b"-2000" not in receipt_before.data
    finance_report = client.get("/laporan-keuangan")
    assert finance_report.status_code == 200
    assert b"-2000" not in finance_report.data

    # 5. Validasi server menolak nominal negatif, nol, melebihi sisa, dan tarif belum lengkap
    for bad_invoice_id, bad_amount in (
        (inv_2["id"], "-500"),
        (inv_2["id"], "0"),
        (inv_2["id"], "15000"),
        (inv_1["id"], "1000"),
    ):
        resp = client.post(
            f"/billing/{bad_invoice_id}/bayar",
            data={"jumlah_bayar": bad_amount, "metode_pembayaran": "Tunai"},
            follow_redirects=True,
        )
        assert resp.status_code == 200

    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT total_bayar, status FROM billing_invoices WHERE id=?",
        (inv_2["id"],),
    ).fetchone() == (0.0, "belum_bayar")
    assert con.execute(
        "SELECT total_bayar, status FROM billing_invoices WHERE id=?",
        (inv_1["id"],),
    ).fetchone() == (7000.0, "belum_bayar")
    con.close()

    # Admin melengkapi tarif tindakan yang sebelumnya NULL -> tagihan terbarui meski total_bayar > 0
    assert client.post(
        "/admin/billing-settings",
        data={
            "action": "procedure_add",
            "kode_tindakan": "TIN-BARU-1",
            "nama_tindakan": "Tindakan Tarif Belum Diatur",
            "tarif": "5000",
        },
    ).status_code == 302

    refreshed_html = client.get("/billing").data.decode("utf-8")
    refreshed_match = re.search(
        r'<script id="billing-invoices-data" type="application/json">(.*?)</script>',
        refreshed_html,
        re.DOTALL,
    )
    refreshed_data = json.loads(refreshed_match.group(1))
    refreshed_inv_1 = next(item for item in refreshed_data if item["kunjungan_id"] == visit_1_id)
    assert refreshed_inv_1["total_tagihan"] == 10000.0
    assert refreshed_inv_1["sisa_tagihan"] == 3000.0
    assert refreshed_inv_1["tarif_belum_diatur"] == 0

    # Lunasi sisa 3000 dan cetak kuitansi
    pay_resp = client.post(
        f"/billing/{inv_1['id']}/bayar",
        data={
            "jumlah_bayar": "3000",
            "metode_pembayaran": "Debit",
            "mulai": date.today().replace(day=1).isoformat(),
            "sampai": today_iso,
        },
        follow_redirects=True,
    )
    assert pay_resp.status_code == 200
    assert b"Pembayaran berhasil dicatat." in pay_resp.data

    con = sqlite3.connect(client.application.config["DATABASE"])
    assert con.execute(
        "SELECT total_tagihan, total_bayar, status FROM billing_invoices WHERE id=?",
        (inv_1["id"],),
    ).fetchone() == (10000.0, 10000.0, "lunas")
    con.close()

    receipt_after = client.get(inv_1["receipt_url"])
    assert receipt_after.status_code == 200
    assert b"Lunas" in receipt_after.data
    assert b"Rp10000" in receipt_after.data
    assert b"Debit" in receipt_after.data


def test_dashboard_billing_dan_halaman_billing_konsisten(monkeypatch):
    client, login_response = _remote_client_for_role(monkeypatch, "billing")
    assert login_response.status_code == 302
    with client.session_transaction(base_url="https://localhost") as auth_session:
        csrf = auth_session["csrf_token"]

    import app.routes

    class FakeConnection:
        def execute(self, query, parameters=()):
            if "SELECT latihan.refresh_billing_period" in query:
                return _FakeResult([])
            if "COUNT(*) AS total" in query and "FROM billing_invoices bi" in query:
                return _FakeResult([{
                    "total": 1,
                    "paid": 0,
                    "pending": 1,
                    "billed_total": 10000,
                    "paid_total": 0,
                    "outstanding": 10000,
                }])
            if "SELECT bi.id" in query and "FROM billing_invoices bi" in query:
                return _FakeResult([{
                    "id": 9,
                    "kunjungan_id": 77,
                    "total_tagihan": 10000,
                    "total_bayar": 0,
                    "status": "belum_bayar",
                    "metode_pembayaran": None,
                    "waktu_bayar": None,
                    "tanggal": date.today().isoformat(),
                    "no_rm": "RM0000077",
                    "nama": "Pasien Remote Uji",
                    "cara_bayar": "UMUM",
                    "tarif_belum_diatur": 0,
                }])
            if "SELECT COUNT(*) AS count FROM billing_invoice_items" in query:
                return _FakeResult([{"count": 0}])
            if "FROM billing_invoice_items" in query:
                return _FakeResult([{
                    "invoice_id": 9,
                    "jenis": "obat",
                    "deskripsi": "Paracetamol 500 mg",
                    "jumlah": 10,
                    "harga_satuan": 1000,
                    "subtotal": 10000,
                }])
            if "FROM billing_payments" in query:
                return _FakeResult([])
            if "SELECT bi.*, p.cara_bayar" in query:
                return _FakeResult([{
                    "id": 9,
                    "kunjungan_id": 77,
                    "total_tagihan": 10000,
                    "total_bayar": 0,
                    "status": "belum_bayar",
                    "cara_bayar": "UMUM",
                }])
            result = _FakeResult([])
            result.rowcount = 1
            return result

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr(app.routes, "get_db", lambda *args: FakeConnection())

    dash = client.get("/", base_url="https://localhost")
    billing_page = client.get("/billing", base_url="https://localhost")
    assert dash.status_code == 200
    assert b"Dashboard Billing" in dash.data
    assert b"Filter Periode" in dash.data
    assert b"Proses Pembayaran" in dash.data
    assert billing_page.status_code == 200
    assert b"Billing &amp; Pembayaran" in billing_page.data
    assert b"Filter Periode" in billing_page.data
    assert b"Proses Pembayaran" in billing_page.data

    pay_from_dash = client.post(
        "/billing/9/bayar",
        base_url="https://localhost",
        data={
            "csrf_token": csrf,
            "jumlah_bayar": "10000",
            "metode_pembayaran": "Transfer",
            "mulai": date.today().replace(day=1).isoformat(),
            "sampai": date.today().isoformat(),
            "status": "tunggakan",
            "return_to": "dashboard",
        },
    )
    assert pay_from_dash.status_code == 302
    assert "status=tunggakan" in pay_from_dash.headers["Location"]
    assert pay_from_dash.headers["Location"].startswith("/?")
