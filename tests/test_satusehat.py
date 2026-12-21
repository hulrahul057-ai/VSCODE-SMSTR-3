import re
import sqlite3
from datetime import date

import pytest
from flask import g

from app import create_app


@pytest.fixture
def satusehat_client(tmp_path):
    app = create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "satusehat.sqlite"),
        "REMOTE_MODE": False,
    })
    current_role = {"value": "clinic_staff"}
    app.before_request(lambda: setattr(g, "user_role", current_role["value"]))
    with app.test_client() as client:
        yield client, app, current_role


def _insert_patient(con, no_rm="RM0000009", allergy_type="drug"):
    cursor = con.execute(
        """INSERT INTO pasien
           (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar,
            alamat, allergy_type, allergy_details)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            no_rm, f"9999{int(no_rm[2:]):012d}", "Pasien Uji",
            "1980-02-03", "LAKI-LAKI", "UMUM", "Alamat tercatat",
            allergy_type, "Alergi obat tercatat" if allergy_type == "drug" else "",
        ),
    )
    return cursor.lastrowid


def _insert_visit(con, patient_id, clinic_code="UMU", objective=None):
    cursor = con.execute(
        """INSERT INTO kunjungan
           (pasien_id, kode_poli, tanggal, keluhan, doctor_name, status)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (patient_id, clinic_code, date.today().isoformat(), "Keluhan tersimpan",
         "dr. Dokter Uji", "finished"),
    )
    visit_id = cursor.lastrowid
    con.execute(
        """INSERT INTO pemeriksaan
           (kunjungan_id, subjektif, objektif, assessment, plan, tanggal,
            tindakan, dicatat_oleh)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            visit_id, "Keluhan triase tercatat", objective or "",
            "Asesmen tercatat", "Intervensi gizi tercatat",
            date.today().isoformat(), "", "Petugas Uji",
        ),
    )
    con.execute(
        """INSERT INTO diagnosis (kunjungan_id, kode_icd, nama_diagnosis)
           VALUES (?, ?, ?)""",
        (visit_id, "R51", "Diagnosis tercatat"),
    )
    con.execute(
        """INSERT INTO pemeriksaan_observation
           (kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan)
           VALUES (?, ?, ?, ?, ?)""",
        (visit_id, "8310-5", "Suhu tubuh", "37.2", "Cel"),
    )
    return visit_id


def _csrf(response):
    return re.search(
        rb'name="csrf_token" value="([^"]+)"', response.data
    ).group(1).decode()


def test_petugas_melihat_pemetaan_patient_dan_simulasi_tidak_mengubah_data(
    satusehat_client,
):
    client, app, _ = satusehat_client
    con = sqlite3.connect(app.config["DATABASE"])
    patient_id = _insert_patient(con)
    con.commit()
    con.close()

    page = client.get("/satusehat")
    assert page.status_code == 200
    assert b"resourceType" in page.data and b"Patient" in page.data
    assert b"RM0000009" in page.data
    assert b"Belum Disinkronkan" in page.data

    response = client.post("/satusehat", data={
        "csrf_token": _csrf(page),
        "action": "sync",
        "item_key": f"clinic_staff:patient:{patient_id}",
    })
    assert response.status_code == 302
    page = client.get("/satusehat")
    assert b"Berhasil" in page.data
    assert b"Data tidak dikirim ke SATUSEHAT" in page.data

    con = sqlite3.connect(app.config["DATABASE"])
    assert con.execute("SELECT COUNT(*) FROM fhir_mentah").fetchone()[0] == 0
    assert con.execute(
        "SELECT no_rm FROM pasien WHERE id=?", (patient_id,)
    ).fetchone() == ("RM0000009",)
    con.close()


def test_admin_dapat_mengatur_hasil_simulasi_yang_dibaca_role_terkait(
    satusehat_client,
):
    client, app, current_role = satusehat_client
    con = sqlite3.connect(app.config["DATABASE"])
    patient_id = _insert_patient(con)
    con.commit()
    con.close()

    current_role["value"] = "admin"
    admin_page = client.get("/satusehat")
    assert b"Konfigurasi simulasi" in admin_page.data
    configured = client.post("/satusehat", data={
        "csrf_token": _csrf(admin_page),
        "action": "configure",
        "simulation_outcome": "failure",
    })
    assert configured.status_code == 302

    current_role["value"] = "clinic_staff"
    page = client.get("/satusehat")
    response = client.post("/satusehat", data={
        "csrf_token": _csrf(page),
        "action": "sync",
        "item_key": f"clinic_staff:patient:{patient_id}",
    })
    assert response.status_code == 302
    page = client.get("/satusehat")
    assert b"Gagal" in page.data
    assert b"Simulasi" in page.data

    current_role["value"] = "admin"
    admin_page = client.get("/satusehat")
    client.post("/satusehat", data={
        "csrf_token": _csrf(admin_page),
        "action": "configure",
        "simulation_outcome": "pending",
    })
    current_role["value"] = "clinic_staff"
    page = client.get("/satusehat")
    client.post("/satusehat", data={
        "csrf_token": _csrf(page),
        "action": "sync",
        "item_key": f"clinic_staff:patient:{patient_id}",
    })
    assert b"Menunggu" in client.get("/satusehat").data


@pytest.mark.parametrize(
    ("role", "clinic_code", "expected_resources", "unexpected_resources"),
    [
        (
            "nurse", "UMU", (b"AllergyIntolerance", b"Observation", b"8310-5"),
            (b"ClinicalImpression",),
        ),
        (
            "doctor", "UMU", (b"Encounter", b"Condition", b"Observation"),
            (b"CarePlan",),
        ),
        (
            "nutritionist", "GZI",
            (b"ClinicalImpression", b"CarePlan", b"Observation"),
            (),
        ),
    ],
)
def test_pemetaan_resource_dibatasi_ke_role_dan_data_tersimpan(
    satusehat_client, role, clinic_code, expected_resources, unexpected_resources
):
    client, app, current_role = satusehat_client
    current_role["value"] = role
    con = sqlite3.connect(app.config["DATABASE"])
    patient_id = _insert_patient(con)
    _insert_visit(
        con, patient_id, clinic_code,
        "Tekanan darah: 120/80 mmHg; Suhu: 37.2 C; Berat: 68 kg; "
        "Tinggi: 170 cm; Pemeriksaan fisik: Normal",
    )
    con.commit()
    con.close()

    response = client.get("/satusehat")
    assert response.status_code == 200
    for resource in expected_resources:
        assert resource in response.data
    for resource in unexpected_resources:
        assert resource not in response.data
    assert b"belum divalidasi terhadap fasilitas SATUSEHAT" in response.data


def test_role_tanpa_pemetaan_satusehat_tidak_mendapat_akses(satusehat_client):
    client, _, current_role = satusehat_client
    current_role["value"] = "billing"
    assert client.get("/satusehat").status_code == 403


def test_admin_memantau_pemetaan_pasien_klinis_dan_gizi(satusehat_client):
    client, app, current_role = satusehat_client
    current_role["value"] = "admin"
    con = sqlite3.connect(app.config["DATABASE"])
    patient_id = _insert_patient(con)
    _insert_visit(
        con, patient_id, "GZI",
        "Tekanan darah: 120/80 mmHg; Suhu: 37.2 C",
    )
    con.commit()
    con.close()

    response = client.get("/satusehat")
    assert response.status_code == 200
    for resource in (
        b"Patient", b"AllergyIntolerance", b"Encounter", b"Condition",
        b"Observation", b"ClinicalImpression", b"CarePlan",
    ):
        assert resource in response.data
    assert b"Role sumber: Dokter" in response.data
    assert b"Role sumber: Nutrisionis" in response.data
    assert b"Role sumber: Perawat" in response.data


def test_dokter_melihat_pemetaan_hasil_laboratorium_yang_tersimpan(
    satusehat_client,
):
    client, app, current_role = satusehat_client
    current_role["value"] = "doctor"
    con = sqlite3.connect(app.config["DATABASE"])
    patient_id = _insert_patient(con)
    visit_id = _insert_visit(con, patient_id)
    test_id = con.execute(
        "SELECT id FROM lab_test_catalog WHERE loinc_code='2345-7'"
    ).fetchone()[0]
    order_id = con.execute(
        """INSERT INTO lab_orders
           (kunjungan_id, test_id, requested_by, status, requested_at,
            result_numeric, unit, reference_range, performed_by, performed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            visit_id, test_id, "dr. Dokter Uji", "selesai",
            "2026-12-21T09:00:00+07:00", 92, "mg/dL", "70-100",
            "Petugas Lab", "2026-12-21T09:30:00+07:00",
        ),
    ).lastrowid
    con.execute(
        """INSERT INTO lab_specimen
           (order_id, specimen_type, identifier, status)
           VALUES (?, ?, ?, ?)""",
        (order_id, "Serum", f"SP-{order_id:08d}", "tersedia"),
    )
    con.commit()
    con.close()

    response = client.get("/satusehat")
    assert response.status_code == 200
    for resource in (
        b"ServiceRequest", b"Specimen", b"DiagnosticReport", b"OBS-LAB-"
    ):
        assert resource in response.data
