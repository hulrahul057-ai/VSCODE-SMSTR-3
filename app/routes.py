from contextlib import contextmanager
import csv
import io
import json
from math import isfinite
import re
import uuid
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape as xml_escape
from flask import abort, flash, g, jsonify, redirect, render_template, request, Response, session, url_for
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

from .diagnoses import (
    ALL_DIAGNOSES,
    DENTAL_DIAGNOSES,
    DENTAL_ACTIONS,
    GENERAL_DIAGNOSES,
    KIA_DIAGNOSES,
)
from .models import (
    PostgresConnection,
    get_db,
    next_patient_identity,
    next_queue_number,
    store_fhir_resource,
    upsert_fhir_resource,
)
from .services import (
    validate_bpjs,
    validate_nik,
    validate_no_rm,
    validate_range,
    validate_soap,
    validate_tanggal_lahir,
)
from .satusehat import (
    SIMULATION_OUTCOMES,
    SatusehatSimulationState,
    allergy_resource,
    clinical_impression_resource,
    condition_resource,
    encounter_resource,
    examination_observation_resource,
    laboratory_resources,
    nutrition_care_plan_resource,
    patient_resource,
    triage_observation_resources,
)


VISIT_STATUS_LABELS = {
    "planned": "Menunggu",
    "antre": "Menunggu",
    "menunggu": "Menunggu",
    "initial_exam": "Pemeriksaan awal",
    "menunggu dokter": "Menunggu dokter",
    "waiting_doctor": "Menunggu dokter",
    "sedang diperiksa": "Sedang diperiksa",
    "in_progress": "Sedang diperiksa",
    "awaiting_lab": "Menunggu laboratorium",
    "finished": "Selesai",
    "selesai": "Selesai",
}

ALLERGY_TYPE_LABELS = {
    "drug": "Obat",
    "food": "Makanan",
    "other": "Lainnya",
    "none": "Tidak ada alergi",
    "unknown": "Belum diketahui",
}

DISEASE_HISTORY_STATUS_LABELS = {
    "yes": "Ada",
    "no": "Tidak ada",
    "unknown": "Belum diketahui",
}


def diagnosis_catalog_for_clinic(clinic_code):
    code = str(clinic_code or "").strip().upper()
    if code == "GIG":
        return DENTAL_DIAGNOSES
    if code == "KIA":
        return KIA_DIAGNOSES
    return GENERAL_DIAGNOSES

PRESCRIPTION_STATUS_LABELS = {
    "dikirim": "Menunggu diproses",
    "sedang_disiapkan": "Sedang disiapkan",
    "diserahkan": "Selesai",
    "selesai": "Selesai",
}


def visit_status_label(status):
    status_text = str(status or "Menunggu").strip()
    return VISIT_STATUS_LABELS.get(
        status_text.casefold(),
        status_text.replace("_", " ").title(),
    )


def prescription_status_label(status):
    return PRESCRIPTION_STATUS_LABELS.get(
        status, str(status or "").replace("_", " ").title()
    )


def allergy_type_label(allergy_type):
    return ALLERGY_TYPE_LABELS.get(
        str(allergy_type or "unknown").strip().casefold(),
        "Belum diketahui",
    )


def disease_history_status_label(status):
    return DISEASE_HISTORY_STATUS_LABELS.get(
        str(status or "unknown").strip().casefold(),
        "Belum diketahui",
    )


def parse_triage_objective(objective):
    labels = {
        "Tekanan darah": "blood_pressure",
        "Suhu": "temperature",
        "Berat": "weight",
        "Tinggi": "height",
        "Merokok": "smoking",
        "Pemeriksaan fisik": "physical_exam",
    }
    text = str(objective or "").strip()
    pattern = re.compile(
        r"(?:^|;\s*)(" + "|".join(re.escape(label) for label in labels) + r"):\s*"
    )
    matches = list(pattern.finditer(text))
    values = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        values[labels[match.group(1)]] = text[match.end():end].strip().rstrip(";")
    if not values and text:
        values["physical_exam"] = text
    return values


def register_routes(app):
    app.jinja_env.filters["visit_status"] = visit_status_label
    app.jinja_env.filters["prescription_status"] = prescription_status_label
    app.jinja_env.filters["allergy_type_label"] = allergy_type_label
    app.jinja_env.filters["disease_history_status_label"] = disease_history_status_label
    satusehat_simulation = app.extensions.setdefault(
        "satusehat_simulation_state", SatusehatSimulationState()
    )

    def open_db(autocommit=False):
        previous = getattr(g, "_db_autocommit", False)
        g._db_autocommit = autocommit
        try:
            return get_db(app.config["DATABASE"], getattr(g, "auth_claims", None))
        finally:
            g._db_autocommit = previous

    @contextmanager
    def db_pipeline(con):
        pipeline_method = getattr(con, "pipeline", None)
        if callable(pipeline_method):
            with pipeline_method():
                yield
        else:
            yield

    def clinic_profile_from_rows(rows):
        values = {
            "nama": "SiRaJa-RME",
            "alamat": "",
            "telepon": "",
            "email": "",
            "izin": "",
        }
        for row in rows:
            if row["key"] in values:
                values[row["key"]] = row["value"]
        return values

    def require_remote_role(*roles):
        effective_roles = set(roles)
        if (
            app.config["REMOTE_MODE"]
            and g.get("user_role") != "admin"
            and g.get("user_role") not in effective_roles
        ):
            abort(403)

    def require_exact_remote_role(*roles):
        if app.config["REMOTE_MODE"] and g.get("user_role") not in roles:
            abort(403)

    def satusehat_items_for_role(role):
        con = open_db()
        try:
            items = []
            if role in {"clinic_staff", "admin"}:
                patients = [
                    dict(row) for row in con.execute(
                        """SELECT id, no_rm, nama, tanggal_lahir, jenis_kelamin,
                                  allergy_type, allergy_details
                           FROM pasien ORDER BY id DESC"""
                    ).fetchall()
                ]
                for patient in patients:
                    items.append({
                        "key": f"clinic_staff:patient:{patient['id']}",
                        "owner_role": "clinic_staff",
                        "title": f"Pasien {patient['nama']} · {patient['no_rm']}",
                        "summary": (
                            f"Identitas pasien, nomor rekam medis "
                            f"{patient['no_rm']}."
                        ),
                        "resources": [patient_resource(patient)],
                    })
                    if role == "admin":
                        allergy = allergy_resource(patient)
                        if allergy:
                            items.append({
                                "key": f"nurse:allergy:{patient['id']}",
                                "owner_role": "nurse",
                                "title": (
                                    f"Riwayat alergi · {patient['nama']} "
                                    f"· {patient['no_rm']}"
                                ),
                                "summary": (
                                    "Riwayat alergi yang tercatat pada data pasien."
                                ),
                                "resources": [allergy],
                            })
            else:
                patients = []

            if role not in {"admin", "nurse", "doctor", "nutritionist"}:
                return items

            visit_filter = ""
            visit_parameters = ()
            if role == "doctor" and app.config["REMOTE_MODE"]:
                doctor_name = (
                    g.get("auth_claims", {})
                    .get("app_metadata", {})
                    .get("doctor_name", "")
                )
                if not doctor_name:
                    return items
                visit_filter = " AND k.doctor_name=?"
                visit_parameters = (doctor_name,)
            elif role == "nutritionist":
                visit_filter = " AND UPPER(TRIM(k.kode_poli))='GZI'"

            visits = [
                dict(row) for row in con.execute(
                    """SELECT k.id, k.pasien_id, k.kode_poli, k.tanggal,
                              k.keluhan, k.doctor_name, k.status,
                              p.no_rm, p.nama, p.tanggal_lahir,
                              p.jenis_kelamin, p.allergy_type,
                              p.allergy_details,
                              pm.subjektif AS triage_subjektif,
                              pm.objektif AS triage_objektif,
                              pm.assessment, pm.plan,
                              pm.tanggal AS exam_date
                       FROM kunjungan k
                       JOIN pasien p ON p.id=k.pasien_id
                       LEFT JOIN pemeriksaan pm ON pm.kunjungan_id=k.id
                       WHERE 1=1""" + visit_filter + """
                       ORDER BY k.id DESC""",
                    visit_parameters,
                ).fetchall()
            ]
            if not visits:
                return items

            visit_ids = [visit["id"] for visit in visits]
            placeholders = ", ".join("?" for _ in visit_ids)
            diagnoses = [
                dict(row) for row in con.execute(
                    f"""SELECT id, kunjungan_id, kode_icd, nama_diagnosis
                        FROM diagnosis WHERE kunjungan_id IN ({placeholders})
                        ORDER BY id""",
                    visit_ids,
                ).fetchall()
            ]
            observations = [
                dict(row) for row in con.execute(
                    f"""SELECT id, kunjungan_id, loinc_code,
                               nama_pemeriksaan, nilai, satuan
                        FROM pemeriksaan_observation
                        WHERE kunjungan_id IN ({placeholders})
                        ORDER BY id""",
                    visit_ids,
                ).fetchall()
            ]
            lab_orders = [
                dict(row) for row in con.execute(
                    f"""SELECT lo.id, lo.kunjungan_id, lo.status,
                               lo.requested_by, lo.requested_at,
                               lo.result_numeric, lo.result_text, lo.unit,
                               lo.performed_by, lo.performed_at,
                               c.loinc_code, c.nama_pemeriksaan, c.spesimen,
                               s.id AS specimen_id, s.status AS specimen_status,
                               s.identifier AS specimen_identifier
                        FROM lab_orders lo
                        JOIN lab_test_catalog c ON c.id=lo.test_id
                        LEFT JOIN lab_specimen s ON s.order_id=lo.id
                        WHERE lo.kunjungan_id IN ({placeholders})
                        ORDER BY lo.id""",
                    visit_ids,
                ).fetchall()
            ]
        finally:
            con.close()

        patient_by_id = {}
        diagnosis_by_visit = {}
        observation_by_visit = {}
        labs_by_visit = {}
        for visit in visits:
            visit["triage_details"] = parse_triage_objective(
                visit.get("triage_objektif")
            )
            patient_by_id.setdefault(visit["pasien_id"], {
                "id": visit["pasien_id"],
                "no_rm": visit["no_rm"],
                "nama": visit["nama"],
                "tanggal_lahir": visit["tanggal_lahir"],
                "jenis_kelamin": visit["jenis_kelamin"],
                "allergy_type": visit["allergy_type"],
                "allergy_details": visit["allergy_details"],
            })
        for diagnosis in diagnoses:
            diagnosis_by_visit.setdefault(diagnosis["kunjungan_id"], []).append(
                diagnosis
            )
        for observation in observations:
            observation_by_visit.setdefault(
                observation["kunjungan_id"], []
            ).append(observation)
        for order in lab_orders:
            labs_by_visit.setdefault(order["kunjungan_id"], []).append(order)

        if role == "nurse":
            for patient in patient_by_id.values():
                allergy = allergy_resource(patient)
                if allergy:
                    items.append({
                        "key": f"nurse:allergy:{patient['id']}",
                        "owner_role": "nurse",
                        "title": f"Riwayat alergi · {patient['nama']} · {patient['no_rm']}",
                        "summary": "Riwayat alergi yang tercatat pada data pasien.",
                        "resources": [allergy],
                    })
            for visit in visits:
                resources = triage_observation_resources(visit)
                if resources:
                    items.append({
                        "key": f"nurse:triage:{visit['id']}",
                        "owner_role": "nurse",
                        "title": (
                            f"Triase · {visit['nama']} · {visit['no_rm']} "
                            f"· Kunjungan {visit['id']}"
                        ),
                        "summary": (
                            f"Hasil triase tersimpan untuk kunjungan "
                            f"{visit['tanggal']}."
                        ),
                        "resources": resources,
                    })

        if role in {"admin", "doctor"}:
            for visit in visits:
                resources = [encounter_resource(visit)]
                resources.extend(
                    condition_resource(diagnosis, visit)
                    for diagnosis in diagnosis_by_visit.get(visit["id"], [])
                )
                resources.extend(
                    examination_observation_resource(observation, visit)
                    for observation in observation_by_visit.get(visit["id"], [])
                )
                for order in labs_by_visit.get(visit["id"], []):
                    resources.extend(laboratory_resources(order, visit))
                items.append({
                    "key": f"doctor:visit:{visit['id']}",
                    "owner_role": "doctor",
                    "title": (
                        f"Kunjungan · {visit['nama']} · {visit['no_rm']} "
                        f"· Kunjungan {visit['id']}"
                    ),
                    "summary": (
                        f"{visit['tanggal']} · {visit['kode_poli']} · "
                        f"{visit['status']}"
                    ),
                    "resources": resources,
                })

        if role in {"admin", "nutritionist"}:
            for visit in visits:
                if (
                    role == "admin"
                    and str(visit.get("kode_poli") or "").strip().upper() != "GZI"
                ):
                    continue
                resources = []
                impression = clinical_impression_resource(visit)
                care_plan = nutrition_care_plan_resource(visit)
                visit_diagnoses = diagnosis_by_visit.get(visit["id"], [])
                if not impression and not care_plan and not visit_diagnoses:
                    continue
                if impression:
                    resources.append(impression)
                if care_plan:
                    resources.append(care_plan)
                resources.extend(
                    condition_resource(diagnosis, visit)
                    for diagnosis in visit_diagnoses
                )
                resources.extend(
                    examination_observation_resource(observation, visit)
                    for observation in observation_by_visit.get(visit["id"], [])
                )
                if resources:
                    resources.insert(0, encounter_resource(visit))
                    items.append({
                        "key": f"nutritionist:visit:{visit['id']}",
                        "owner_role": "nutritionist",
                        "title": (
                            f"Data gizi · {visit['nama']} · {visit['no_rm']} "
                            f"· Kunjungan {visit['id']}"
                        ),
                        "summary": (
                            f"Data klinis poli gizi tersimpan untuk "
                            f"kunjungan {visit['tanggal']}."
                        ),
                        "resources": resources,
                    })
        return items

    @app.route("/satusehat", methods=["GET", "POST"])
    def sinkronisasi_satusehat():
        allowed_roles = {
            "admin", "clinic_staff", "doctor", "nurse", "nutritionist",
        }
        role = g.get("user_role")
        if role is None and not app.config["REMOTE_MODE"]:
            role = "clinic_staff"
        if role not in allowed_roles:
            abort(403)
        require_remote_role("clinic_staff", "doctor", "nurse", "nutritionist")

        items = satusehat_items_for_role(role)
        item_by_key = {item["key"]: item for item in items}
        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "configure":
                if role != "admin":
                    abort(403)
                outcome = request.form.get("simulation_outcome", "")
                if outcome not in SIMULATION_OUTCOMES:
                    abort(400)
                satusehat_simulation.configure(outcome)
                flash(
                    "Konfigurasi simulasi diperbarui. Perubahan ini hanya berlaku "
                    "di proses aplikasi saat ini.",
                    "success",
                )
            elif action == "sync":
                item = item_by_key.get(request.form.get("item_key", ""))
                if not item:
                    abort(404)
                identity = g.get("auth_claims", {}).get("app_metadata", {})
                actor = (
                    identity.get("doctor_name")
                    or session.get("display_name")
                    or session.get("user_email")
                    or role
                )
                final_status = satusehat_simulation.simulate(
                    item["key"],
                    item["owner_role"],
                    item["title"],
                    [resource["resourceType"] for resource in item["resources"]],
                    actor,
                )
                flash(
                    f"Simulasi selesai dengan status {final_status}. "
                    "Data tidak dikirim ke SATUSEHAT.",
                    "success" if final_status == "Berhasil" else "info",
                )
            else:
                abort(400)
            return redirect(url_for("sinkronisasi_satusehat"))

        for item in items:
            item["status"] = satusehat_simulation.status(item["key"])
            item["resource_types"] = list(dict.fromkeys(
                resource["resourceType"] for resource in item["resources"]
            ))
        counts = {
            status: sum(1 for item in items if item["status"] == status)
            for status in (
                "Belum Disinkronkan", "Menunggu", "Berhasil", "Gagal"
            )
        }
        role_labels = {
            "admin": "Admin",
            "clinic_staff": "Petugas Pendaftaran",
            "doctor": "Dokter",
            "nurse": "Perawat",
            "nutritionist": "Nutrisionis",
        }
        role_descriptions = {
            "admin": "Pemantauan seluruh pemetaan data klinis dan konfigurasi simulasi.",
            "clinic_staff": "Pemetaan identitas pasien ke resource Patient.",
            "nurse": "Pemetaan hasil triase dan tanda vital ke Observation serta riwayat alergi ke AllergyIntolerance.",
            "doctor": "Pemetaan kunjungan, diagnosis, hasil pemeriksaan, dan hasil laboratorium.",
            "nutritionist": "Pemetaan asesmen gizi, diagnosis, tanda vital, dan intervensi ke resource FHIR yang relevan.",
        }
        return render_template(
            "satusehat.html",
            items=items,
            counts=counts,
            total_items=len(items),
            role=role,
            role_label=role_labels[role],
            role_description=role_descriptions[role],
            is_admin=role == "admin",
            simulation_outcome=satusehat_simulation.outcome(),
            simulation_outcomes=SIMULATION_OUTCOMES,
            history=satusehat_simulation.history(role),
            role_labels=role_labels,
        )

    def refresh_visit_invoice(con, visit_id):
        if isinstance(con, PostgresConnection):
            con.execute(
                "SELECT latihan.refresh_visit_billing(?)",
                (visit_id,),
            )
            return con.execute(
                "SELECT * FROM billing_invoices WHERE kunjungan_id=?",
                (visit_id,),
            ).fetchone()
        visit = con.execute(
            """SELECT k.id, k.tanggal, k.status, p.cara_bayar
               FROM kunjungan k JOIN pasien p ON p.id=k.pasien_id
               WHERE k.id=?""",
            (visit_id,),
        ).fetchone()
        if not visit or visit["cara_bayar"] == "BPJS":
            return None

        invoice = con.execute(
            "SELECT * FROM billing_invoices WHERE kunjungan_id=?",
            (visit_id,),
        ).fetchone()
        if invoice:
            has_unpriced = con.execute(
                """SELECT 1 FROM billing_invoice_items
                   WHERE invoice_id=? AND subtotal IS NULL
                   LIMIT 1""",
                (invoice["id"],),
            ).fetchone()
            if invoice["status"] == "lunas" or (
                float(invoice["total_bayar"]) > 0 and not has_unpriced
            ):
                return invoice

        items = []
        medicine_rows = con.execute(
            """SELECT d.id, d.jumlah, o.nama_obat, o.kekuatan, o.harga_satuan
               FROM resep r
               JOIN detail_resep d ON d.resep_id=r.id
               JOIN obat o ON o.kode_obat=d.kode_obat
               WHERE r.kunjungan_id=?
               ORDER BY d.id""",
            (visit_id,),
        ).fetchall()
        for row in medicine_rows:
            unit_price = float(row["harga_satuan"])
            items.append({
                "jenis": "obat",
                "sumber_id": str(row["id"]),
                "deskripsi": f"{row['nama_obat']} {row['kekuatan']}".strip(),
                "jumlah": float(row["jumlah"]),
                "harga_satuan": unit_price,
                "subtotal": float(row["jumlah"]) * unit_price,
            })

        lab_rows = con.execute(
            """SELECT lo.id, c.nama_pemeriksaan, c.tarif
               FROM lab_orders lo
               JOIN lab_test_catalog c ON c.id=lo.test_id
               WHERE lo.kunjungan_id=? AND lo.status='selesai'
               ORDER BY lo.id""",
            (visit_id,),
        ).fetchall()
        for row in lab_rows:
            unit_price = (
                float(row["tarif"]) if row["tarif"] is not None else None
            )
            items.append({
                "jenis": "laboratorium",
                "sumber_id": str(row["id"]),
                "deskripsi": row["nama_pemeriksaan"],
                "jumlah": 1,
                "harga_satuan": unit_price,
                "subtotal": unit_price,
            })

        action = con.execute(
            """SELECT id, tindakan FROM pemeriksaan
               WHERE kunjungan_id=? AND trim(tindakan)<>''""",
            (visit_id,),
        ).fetchone()
        if action:
            tariffs = con.execute(
                """SELECT nama_tindakan, tarif FROM tarif_tindakan
                   WHERE aktif=TRUE""",
            ).fetchall()
            normalized_action = str(action["tindakan"]).strip().casefold()
            tariff = next(
                (
                    row for row in tariffs
                    if str(row["nama_tindakan"]).strip().casefold()
                    == normalized_action
                ),
                None,
            )
            unit_price = (
                float(tariff["tarif"])
                if tariff and tariff["tarif"] is not None
                else None
            )
            items.append({
                "jenis": "tindakan",
                "sumber_id": str(action["id"]),
                "deskripsi": str(action["tindakan"]).strip(),
                "jumlah": 1,
                "harga_satuan": unit_price,
                "subtotal": unit_price,
            })

        if not items:
            return invoice

        if not invoice:
            invoice = con.execute(
                """INSERT INTO billing_invoices (kunjungan_id)
                   VALUES (?) RETURNING id""",
                (visit_id,),
            ).fetchone()
            invoice_id = invoice["id"]
            legacy_payments = con.execute(
                """SELECT t.id, t.jumlah_bayar, t.metode_pembayaran,
                          t.waktu_bayar
                   FROM tagihan t
                   JOIN resep r ON r.id=t.resep_id
                   WHERE r.kunjungan_id=? AND t.status='lunas'
                     AND t.jumlah_bayar>0""",
                (visit_id,),
            ).fetchall()
            for payment in legacy_payments:
                con.execute(
                    """INSERT INTO billing_payments
                       (invoice_id, jumlah, metode, diterima_oleh, diterima_pada,
                        legacy_tagihan_id)
                       VALUES (?, ?, ?, 'Migrasi tagihan resep', ?, ?)
                       ON CONFLICT (legacy_tagihan_id) DO NOTHING""",
                    (
                        invoice_id, payment["jumlah_bayar"],
                        payment["metode_pembayaran"] or "Tagihan lama",
                        payment["waktu_bayar"] or date.today().isoformat(),
                        payment["id"],
                    ),
                )
        else:
            invoice_id = invoice["id"]
            con.execute(
                "DELETE FROM billing_invoice_items WHERE invoice_id=?",
                (invoice_id,),
            )

        total = 0.0
        unpriced = 0
        for item in items:
            total += item["subtotal"] or 0
            unpriced += item["subtotal"] is None
            con.execute(
                """INSERT INTO billing_invoice_items
                   (invoice_id, jenis, sumber_id, deskripsi, jumlah,
                    harga_satuan, subtotal)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    invoice_id, item["jenis"], item["sumber_id"],
                    item["deskripsi"], item["jumlah"], item["harga_satuan"],
                    item["subtotal"],
                ),
            )
        payment_summary = con.execute(
            """SELECT COALESCE(SUM(jumlah), 0) AS total,
                      MAX(diterima_pada) AS terakhir
               FROM billing_payments WHERE invoice_id=?""",
            (invoice_id,),
        ).fetchone()
        amount_paid = float(payment_summary["total"])
        if unpriced:
            status, method, paid_at = "belum_bayar", None, None
        elif total == 0:
            status, method, paid_at = "lunas", "Tanpa biaya", date.today().isoformat()
        elif amount_paid >= total:
            last_payment = con.execute(
                """SELECT metode, diterima_pada FROM billing_payments
                   WHERE invoice_id=? ORDER BY id DESC LIMIT 1""",
                (invoice_id,),
            ).fetchone()
            status = "lunas"
            method = last_payment["metode"] if last_payment else None
            paid_at = last_payment["diterima_pada"] if last_payment else None
        else:
            status, method, paid_at = "belum_bayar", None, None
        con.execute(
            """UPDATE billing_invoices
               SET total_tagihan=?, total_bayar=?, status=?,
                   metode_pembayaran=?, waktu_bayar=?
               WHERE id=?""",
            (total, amount_paid, status, method, paid_at, invoice_id),
        )
        return con.execute(
            "SELECT * FROM billing_invoices WHERE id=?",
            (invoice_id,),
        ).fetchone()

    def refresh_billing_period(con, start_date, end_date):
        if isinstance(con, PostgresConnection):
            con.execute(
                "SELECT latihan.refresh_billing_period(?, ?)",
                (start_date.isoformat(), end_date.isoformat()),
            )
            return
        visits = con.execute(
            """SELECT k.id
               FROM kunjungan k
               JOIN pasien p ON p.id=k.pasien_id
               WHERE k.status='finished' AND p.cara_bayar<>'BPJS'
                 AND k.tanggal BETWEEN ? AND ?
               ORDER BY k.tanggal, k.id""",
            (start_date.isoformat(), end_date.isoformat()),
        ).fetchall()
        for visit in visits:
            refresh_visit_invoice(con, visit["id"])

    def billing_dashboard_response():
        today = date.today()
        first_day = today.replace(day=1)
        mulai_raw = (request.args.get("mulai") or first_day.isoformat()).strip()
        sampai_raw = (request.args.get("sampai") or today.isoformat()).strip()
        try:
            mulai = date.fromisoformat(mulai_raw)
            sampai = date.fromisoformat(sampai_raw)
        except ValueError:
            abort(400, description="Periode laporan billing tidak valid.")
        if mulai > sampai:
            abort(400, description="Tanggal awal tidak boleh melewati tanggal akhir.")

        active_status = (request.args.get("status") or "semua").strip()
        if active_status not in {"semua", "belum_bayar", "lunas", "tunggakan"}:
            active_status = "semua"

        con = open_db(autocommit=True)
        try:
            with db_pipeline(con):
                refresh_billing_period(con, mulai, sampai)
                summary_cursor = con.execute(
                    """SELECT COUNT(*) AS total,
                              SUM(CASE WHEN bi.status='lunas' THEN 1 ELSE 0 END) AS paid,
                              SUM(CASE WHEN bi.status='belum_bayar' THEN 1 ELSE 0 END) AS pending,
                              COALESCE(SUM(bi.total_tagihan), 0) AS billed_total,
                              COALESCE(SUM(bi.total_bayar), 0) AS paid_total,
                              COALESCE(SUM(CASE WHEN bi.status='belum_bayar'
                                                 AND bi.total_tagihan > bi.total_bayar
                                                THEN bi.total_tagihan-bi.total_bayar
                                                ELSE 0 END), 0) AS outstanding
                       FROM billing_invoices bi
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       WHERE k.tanggal BETWEEN ? AND ?""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                invoices_cursor = con.execute(
                    """SELECT bi.id, bi.kunjungan_id, bi.total_tagihan,
                              bi.total_bayar, bi.status, bi.metode_pembayaran,
                              bi.waktu_bayar, k.tanggal, p.no_rm, p.nama,
                              p.cara_bayar,
                              (SELECT COUNT(*) FROM billing_invoice_items ii
                               WHERE ii.invoice_id=bi.id AND ii.subtotal IS NULL)
                                AS tarif_belum_diatur
                       FROM billing_invoices bi
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       JOIN pasien p ON p.id=k.pasien_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       ORDER BY CASE WHEN bi.status='belum_bayar' THEN 0 ELSE 1 END,
                                k.tanggal DESC, bi.id DESC""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                item_cursor = con.execute(
                    """SELECT ii.invoice_id, ii.jenis, ii.deskripsi, ii.jumlah,
                              ii.harga_satuan, ii.subtotal
                       FROM billing_invoice_items ii
                       JOIN billing_invoices bi ON bi.id=ii.invoice_id
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       ORDER BY ii.id""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                payment_cursor = con.execute(
                    """SELECT bp.invoice_id, bp.jumlah, bp.metode,
                              bp.diterima_oleh, bp.diterima_pada
                       FROM billing_payments bp
                       JOIN billing_invoices bi ON bi.id=bp.invoice_id
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       ORDER BY bp.id""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                summary = summary_cursor.fetchone()
                raw_invoices = invoices_cursor.fetchall()
                item_rows = item_cursor.fetchall()
                payment_rows = payment_cursor.fetchall()
            if not isinstance(con, PostgresConnection):
                con.commit()

            valid_invoice_ids = {int(row["id"]) for row in raw_invoices}
            items_by_invoice = {}
            payments_by_invoice = {}
            if valid_invoice_ids:
                jenis_labels = {
                    "obat": "Obat",
                    "laboratorium": "Laboratorium",
                    "tindakan": "Tindakan",
                }
                for item in item_rows:
                    inv_id = int(item["invoice_id"])
                    if inv_id not in valid_invoice_ids:
                        continue
                    items_by_invoice.setdefault(inv_id, []).append({
                        "jenis": str(item["jenis"]),
                        "jenis_label": jenis_labels.get(
                            str(item["jenis"]), str(item["jenis"]).title()
                        ),
                        "deskripsi": str(item["deskripsi"]),
                        "jumlah": float(item["jumlah"]),
                        "harga_satuan": (
                            float(item["harga_satuan"])
                            if item["harga_satuan"] is not None
                            else None
                        ),
                        "subtotal": (
                            float(item["subtotal"])
                            if item["subtotal"] is not None
                            else None
                        ),
                    })
                for payment in payment_rows:
                    inv_id = int(payment["invoice_id"])
                    if inv_id not in valid_invoice_ids:
                        continue
                    payments_by_invoice.setdefault(inv_id, []).append({
                        "jumlah": float(payment["jumlah"]),
                        "metode": str(payment["metode"]),
                        "diterima_oleh": str(payment["diterima_oleh"] or ""),
                        "diterima_pada": str(payment["diterima_pada"] or ""),
                    })
        finally:
            con.close()

        invoices = []
        for row in raw_invoices:
            inv_id = int(row["id"])
            total_tagihan = max(0.0, float(row["total_tagihan"] or 0))
            total_bayar = max(0.0, float(row["total_bayar"] or 0))
            sisa_tagihan = max(0.0, total_tagihan - total_bayar)
            kelebihan_bayar = max(0.0, total_bayar - total_tagihan)
            tarif_belum_diatur = int(row["tarif_belum_diatur"] or 0)
            status = str(row["status"] or "belum_bayar")
            has_debt = status != "lunas" and sisa_tagihan > 0
            is_partial = (
                status != "lunas" and total_bayar > 0 and sisa_tagihan > 0
            )
            invoices.append({
                "id": inv_id,
                "kunjungan_id": int(row["kunjungan_id"]),
                "total_tagihan": total_tagihan,
                "total_bayar": total_bayar,
                "sisa_tagihan": sisa_tagihan,
                "kelebihan_bayar": kelebihan_bayar,
                "status": status,
                "metode_pembayaran": (
                    str(row["metode_pembayaran"])
                    if row["metode_pembayaran"]
                    else ""
                ),
                "waktu_bayar": (
                    str(row["waktu_bayar"]) if row["waktu_bayar"] else ""
                ),
                "tanggal": str(row["tanggal"]),
                "no_rm": str(row["no_rm"]),
                "nama": str(row["nama"]),
                "cara_bayar": str(row["cara_bayar"]),
                "tarif_belum_diatur": tarif_belum_diatur,
                "has_debt": has_debt,
                "is_partial": is_partial,
                "items": items_by_invoice.get(inv_id, []),
                "payments": payments_by_invoice.get(inv_id, []),
                "receipt_url": url_for("cetak_kuitansi", invoice_id=inv_id),
                "pay_url": url_for("bayar_tagihan_kunjungan", invoice_id=inv_id),
            })

        billed_total = max(0.0, float(summary["billed_total"] or 0))
        paid_total = max(0.0, float(summary["paid_total"] or 0))
        outstanding_total = max(0.0, float(summary["outstanding"] or 0))
        total_count = int(summary["total"] or 0)
        paid_count = int(summary["paid"] or 0)
        pending_count = int(summary["pending"] or 0)
        collection_rate = (
            min(100, round((paid_total / billed_total) * 100))
            if billed_total > 0
            else (100 if total_count > 0 and outstanding_total == 0 else 0)
        )
        summary_data = {
            "total": total_count,
            "paid": paid_count,
            "pending": pending_count,
            "billed_total": billed_total,
            "paid_total": paid_total,
            "outstanding": outstanding_total,
            "collection_rate": collection_rate,
        }
        status_counts = {
            "semua": len(invoices),
            "belum_bayar": sum(1 for inv in invoices if inv["status"] != "lunas"),
            "lunas": sum(1 for inv in invoices if inv["status"] == "lunas"),
            "tunggakan": sum(1 for inv in invoices if inv["has_debt"]),
            "incomplete_tariff": sum(
                1 for inv in invoices if inv["tarif_belum_diatur"] > 0
            ),
        }
        tab_totals = {
            "belum_bayar": sum(
                inv["total_tagihan"] for inv in invoices if inv["status"] != "lunas"
            ),
            "lunas": sum(
                inv["total_bayar"] for inv in invoices if inv["status"] == "lunas"
            ),
            "tunggakan": sum(
                inv["sisa_tagihan"] for inv in invoices if inv["has_debt"]
            ),
        }
        page_mode = "dashboard" if request.endpoint == "dashboard" else "billing"
        return render_template(
            "dashboard_billing.html",
            summary=summary_data,
            invoices=invoices,
            status_counts=status_counts,
            tab_totals=tab_totals,
            active_status=active_status,
            page_mode=page_mode,
            mulai=mulai.isoformat(),
            sampai=sampai.isoformat(),
            default_mulai=first_day.isoformat(),
            default_sampai=today.isoformat(),
            is_default_period=(mulai == first_day and sampai == today),
        )

    def clinic_profile(con):
        values = {
            "nama": "SiRaJa-RME",
            "alamat": "",
            "telepon": "",
            "email": "",
            "izin": "",
        }
        rows = con.execute(
            "SELECT key, value FROM clinic_settings"
        ).fetchall()
        for row in rows:
            if row["key"] in values:
                values[row["key"]] = row["value"]
        return values

    def patient_form_values(form):
        return {
            "nik": form.get("nik", "").strip(),
            "bpjs": form.get("bpjs", "").strip(),
            "nama": form.get("nama", "").strip(),
            "tempat_lahir": form.get("tempat_lahir", "").strip(),
            "tanggal_lahir": form.get("tanggal_lahir", "").strip(),
            "jenis_kelamin": form.get("jenis_kelamin", "").strip(),
            "cara_bayar": form.get("cara_bayar", "").strip(),
            "alamat": form.get("alamat", "").strip(),
            "no_telepon": form.get("no_telepon", "").strip(),
        }

    def patient_health_history_values(form):
        return {
            "allergy_type": form.get("allergy_type", "").strip(),
            "allergy_details": form.get("allergy_details", "").strip(),
            "disease_history_status": form.get("disease_history_status", "").strip(),
            "disease_history_name": form.get("disease_history_name", "").strip(),
            "disease_history_details": form.get("disease_history_details", "").strip(),
        }

    def validate_patient_health_history(data):
        if data["allergy_type"] not in ALLERGY_TYPE_LABELS:
            return "Pilih status alergi yang valid."
        if data["allergy_type"] in {"drug", "food", "other"}:
            if not data["allergy_details"]:
                return "Keterangan alergi wajib diisi."
        else:
            data["allergy_details"] = ""
        if data["disease_history_status"] not in DISEASE_HISTORY_STATUS_LABELS:
            return "Pilih status riwayat penyakit yang valid."
        if data["disease_history_status"] == "yes":
            if not data["disease_history_name"]:
                return "Nama penyakit wajib diisi."
            if not data["disease_history_details"]:
                return "Keterangan riwayat penyakit wajib diisi."
        else:
            data["disease_history_name"] = ""
            data["disease_history_details"] = ""
        return None

    def validate_patient_form(
        data, con, current_patient_id=None, require_contact_fields=False
    ):
        if not validate_nik(data["nik"]):
            return "NIK wajib 16 digit angka."
        if current_patient_id is None:
            existing_nik = con.execute(
                "SELECT 1 FROM pasien WHERE nik=?", (data["nik"],)
            ).fetchone()
        else:
            existing_nik = con.execute(
                "SELECT 1 FROM pasien WHERE nik=? AND id<>?",
                (data["nik"], current_patient_id),
            ).fetchone()
        if existing_nik:
            return "NIK sudah terdaftar."
        if not validate_bpjs(data["bpjs"]):
            return "Nomor BPJS wajib 13 digit angka."
        if data["cara_bayar"] not in {"UMUM", "BPJS"}:
            return "Pilih cara bayar yang valid."
        if data["cara_bayar"] == "BPJS" and not data["bpjs"]:
            return "Pasien BPJS wajib memiliki nomor BPJS."
        if not all((data["nama"], data["jenis_kelamin"], data["alamat"])):
            return "Nama, jenis kelamin, dan alamat wajib diisi."
        if require_contact_fields and not all((
            data["tempat_lahir"], data["no_telepon"],
        )):
            return "Tempat lahir dan nomor telepon wajib diisi."
        if len(data["no_telepon"]) > 24:
            return "Nomor telepon maksimal 24 karakter."
        error = validate_tanggal_lahir(data["tanggal_lahir"])
        if error:
            return error
        return None

    def create_patient_record(data, con):
        patient_id, no_rm = next_patient_identity(con)
        con.execute(
            """INSERT INTO pasien
               (id, no_rm, nik, nama, tempat_lahir, tanggal_lahir,
                jenis_kelamin, cara_bayar, no_bpjs, alamat, no_telepon)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                patient_id, no_rm, data["nik"], data["nama"],
                data["tempat_lahir"], data["tanggal_lahir"],
                data["jenis_kelamin"], data["cara_bayar"],
                data["bpjs"] or None, data["alamat"], data["no_telepon"],
            ),
        )
        return patient_id, no_rm

    @app.route("/")
    def dashboard():
        if g.get("user_role") == "patient":
            return redirect(url_for("portal_pasien"))
        if g.get("user_role") == "admin":
            con = open_db(autocommit=True)
            try:
                stats = {
                    "users": con.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(CASE WHEN is_active THEN 1 ELSE 0 END), 0) AS active,
                                  (SELECT COUNT(*) FROM jadwal_praktik) AS schedules
                           FROM user_profiles"""
                    ).fetchone(),
                }
                stats["schedules"] = stats["users"]["schedules"]
            finally:
                con.close()
            return render_template("dashboard_admin.html", stats=stats)
        if g.get("user_role") == "billing":
            return billing_dashboard_response()
        if g.get("user_role") == "lab_technician":
            return redirect(url_for("laboratorium"))
        if g.get("user_role") == "nurse":
            today = date.today()
            today_parameter = today if app.config["REMOTE_MODE"] else today.isoformat()
            con = open_db(autocommit=True)
            try:
                with db_pipeline(con):
                    summary_cursor = con.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(CASE WHEN LOWER(TRIM(status)) IN
                                                    ('planned', 'antre', 'menunggu',
                                                     'initial_exam')
                                                    THEN 1 ELSE 0 END), 0) AS pending,
                                  (SELECT COUNT(*) FROM pemeriksaan) AS completed
                           FROM kunjungan WHERE tanggal=?""",
                        (today_parameter,),
                    )
                    queue_cursor = con.execute(
                        """SELECT k.id, k.tanggal, k.status, k.kode_poli,
                                  k.nomor_antrean, p.no_rm, p.nama, pl.nama_poli
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           LEFT JOIN poli pl ON pl.kode_poli=k.kode_poli
                           WHERE k.tanggal>=?
                             AND LOWER(TRIM(k.status)) IN
                                 ('planned', 'antre', 'menunggu', 'initial_exam')
                           ORDER BY k.tanggal,
                                    CASE WHEN k.status='initial_exam' THEN 0 ELSE 1 END,
                                    k.kode_poli, k.nomor_antrean
                           LIMIT 20""",
                        (today_parameter,),
                    )
                    summary = summary_cursor.fetchone()
                    queue = queue_cursor.fetchall()
                completed = summary["completed"]
                queue = [dict(visit) for visit in queue]
                for visit in queue:
                    visit["is_today"] = str(visit["tanggal"]) == today.isoformat()
            finally:
                con.close()
            return render_template(
                "dashboard_perawat.html",
                summary=summary,
                completed=completed,
                queue=queue,
                today=today.isoformat(),
            )
        if g.get("user_role") == "pharmacist":
            con = open_db(autocommit=True)
            try:
                summary = con.execute(
                    """SELECT COUNT(*) AS total,
                              COALESCE(SUM(CASE WHEN status='dikirim'
                                                THEN 1 ELSE 0 END), 0) AS pending,
                              COALESCE(SUM(CASE WHEN status='sedang_disiapkan'
                                                THEN 1 ELSE 0 END), 0) AS processing,
                              COALESCE(SUM(CASE WHEN status='diserahkan'
                                                THEN 1 ELSE 0 END), 0) AS dispensed
                       FROM resep"""
                ).fetchone()
            finally:
                con.close()
            return render_template("dashboard_farmasi.html", summary=summary)
        if g.get("user_role") == "medical_records":
            con = open_db(autocommit=True)
            try:
                stats = {
                    **con.execute(
                        """SELECT
                               (SELECT COUNT(*) FROM pasien) AS patients,
                               (SELECT COUNT(*) FROM kunjungan) AS visits,
                               (SELECT COUNT(*) FROM pemeriksaan) AS examinations,
                               (SELECT COUNT(*) FROM diagnosis) AS diagnoses"""
                    ).fetchone(),
                }
            finally:
                con.close()
            return render_template("dashboard_rekam_medis.html", stats=stats)
        if g.get("user_role") == "doctor":
            doctor_name = g.auth_claims["app_metadata"]["doctor_name"]
            hari_ini = date.today()
            today_parameter = (
                hari_ini if app.config["REMOTE_MODE"] else hari_ini.isoformat()
            )
            con = open_db(autocommit=True)
            try:
                with db_pipeline(con):
                    schedules_cursor = con.execute(
                        """SELECT n.kode_dokter, s.id_nakes AS schedule_nakes_id,
                                  s.hari, s.jam_mulai, s.jam_selesai, s.status,
                                  s.kuota_pasien, s.durasi_pelayanan,
                                  s.kode_poli, s.nama_poli
                           FROM tenaga_kesehatan n
                           LEFT JOIN (
                               SELECT j.id_nakes, j.hari, j.jam_mulai, j.jam_selesai,
                                      j.status, j.kuota_pasien, j.durasi_pelayanan,
                                      j.kode_poli, p.nama_poli
                               FROM jadwal_praktik j
                               JOIN poli p ON p.kode_poli=j.kode_poli
                           ) s ON s.id_nakes=n.id_nakes
                           WHERE n.nama=?
                           ORDER BY s.hari, s.jam_mulai""",
                        (doctor_name,),
                    )
                    summary_cursor = con.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(CASE WHEN LOWER(TRIM(status)) IN
                                                    ('waiting_doctor', 'menunggu dokter',
                                                     'in_progress', 'sedang diperiksa')
                                                    THEN 1 ELSE 0 END), 0) AS pending,
                                  COALESCE(SUM(CASE WHEN tanggal=?
                                                    THEN 1 ELSE 0 END), 0) AS today
                           FROM kunjungan
                           WHERE doctor_name=?""",
                        (today_parameter, doctor_name),
                    )
                    queue_cursor = con.execute(
                        """SELECT k.id, k.tanggal, k.status,
                                  TRIM(k.kode_poli) AS kode_poli,
                                  k.nomor_antrean, TRIM(pl.nama_poli) AS nama_poli,
                                  p.no_rm, p.nama
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           JOIN poli pl ON TRIM(pl.kode_poli)=TRIM(k.kode_poli)
                           WHERE k.doctor_name=?
                             AND LOWER(TRIM(k.status)) IN
                                   ('waiting_doctor', 'menunggu dokter',
                                  'in_progress', 'sedang diperiksa')
                           ORDER BY k.tanggal, k.kode_poli, k.nomor_antrean
                           LIMIT 8""",
                        (doctor_name,),
                    )
                    scheduled_cursor = con.execute(
                        """SELECT k.id, k.tanggal, k.status, k.kode_poli,
                                  k.nomor_antrean, pl.nama_poli, p.no_rm, p.nama
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           JOIN poli pl ON TRIM(pl.kode_poli)=TRIM(k.kode_poli)
                           WHERE k.doctor_name=? AND k.tanggal>=?
                             AND LOWER(TRIM(k.status)) IN
                                 ('planned', 'antre', 'menunggu', 'initial_exam')
                           ORDER BY k.tanggal, k.kode_poli, k.nomor_antrean
                           LIMIT 12""",
                        (doctor_name, today_parameter),
                    )
                    recent_cursor = con.execute(
                        """SELECT k.tanggal, p.nama, pl.nama_poli,
                                  d.kode_icd, d.nama_diagnosis
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           JOIN poli pl ON pl.kode_poli=k.kode_poli
                           LEFT JOIN diagnosis d ON d.kunjungan_id=k.id
                           WHERE k.doctor_name=? AND k.status='finished'
                           ORDER BY k.tanggal DESC, k.id DESC, d.id DESC
                           LIMIT 6""",
                        (doctor_name,),
                    )
                    schedules = schedules_cursor.fetchall()
                    summary = summary_cursor.fetchone()
                    queue = queue_cursor.fetchall()
                    scheduled_visits = scheduled_cursor.fetchall()
                    recent = recent_cursor.fetchall()
                doctor_code = schedules[0]["kode_dokter"] if schedules else ""
                schedules = [
                    schedule for schedule in schedules
                    if schedule["schedule_nakes_id"] is not None
                ]
            finally:
                con.close()
            scheduled_visits = [dict(visit) for visit in scheduled_visits]
            for visit in scheduled_visits:
                visit["tanggal"] = str(visit["tanggal"])
            return render_template(
                "dashboard_dokter.html",
                doctor_name=doctor_name,
                doctor_code=doctor_code,
                schedules=schedules,
                summary=summary,
                queue=queue,
                scheduled_visits=scheduled_visits,
                recent=recent,
                today=hari_ini.isoformat(),
            )
        if g.get("user_role") == "nutritionist":
            hari_ini = date.today()
            today_parameter = (
                hari_ini if app.config["REMOTE_MODE"] else hari_ini.isoformat()
            )
            con = open_db(autocommit=True)
            try:
                with db_pipeline(con):
                    summary_cursor = con.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(CASE WHEN LOWER(TRIM(k.status)) IN
                                                    ('waiting_doctor', 'menunggu dokter',
                                                     'in_progress', 'sedang diperiksa')
                                                    THEN 1 ELSE 0 END), 0) AS waiting,
                                  COALESCE(SUM(CASE WHEN k.tanggal=? THEN 1 ELSE 0 END), 0) AS today
                           FROM kunjungan k
                           WHERE k.kode_poli='GZI'""",
                        (today_parameter,),
                    )
                    queue_cursor = con.execute(
                        """SELECT k.id, k.tanggal, k.status, k.kode_poli,
                                  k.nomor_antrean, p.no_rm, p.nama
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           WHERE k.kode_poli='GZI'
                           ORDER BY k.tanggal DESC, k.id DESC
                           LIMIT 12""",
                    )
                    screening_cursor = con.execute(
                        """SELECT no_rm, tgl_ukur, berat_kg, tinggi_cm, sistolik, diastolik
                           FROM skrining_demo
                           WHERE EXISTS (
                               SELECT 1
                               FROM kunjungan k
                               JOIN pasien p ON p.id=k.pasien_id
                               WHERE p.no_rm=skrining_demo.no_rm AND k.kode_poli='GZI'
                           )
                           ORDER BY tgl_ukur DESC
                           LIMIT 12"""
                    )
                    summary = summary_cursor.fetchone()
                    queue = queue_cursor.fetchall()
                    screening = screening_cursor.fetchall()
            finally:
                con.close()
            return render_template(
                "dashboard_gizi.html",
                summary=summary,
                queue=queue,
                screening=screening,
                today=hari_ini.isoformat(),
            )
        if g.get("user_role") == "clinic_staff":
            hari_ini = date.today()
            today_parameter = (
                hari_ini if app.config["REMOTE_MODE"] else hari_ini.isoformat()
            )
            days = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
            con = open_db(autocommit=True)
            try:
                with db_pipeline(con):
                    summary_cursor = con.execute(
                        """SELECT COUNT(*) AS total,
                                  COALESCE(SUM(CASE WHEN LOWER(TRIM(status)) IN
                                                    ('planned', 'antre', 'menunggu',
                                                     'initial_exam', 'waiting_doctor',
                                                     'menunggu dokter', 'in_progress',
                                                     'sedang diperiksa')
                                                    THEN 1 ELSE 0 END), 0) AS pending,
                                  COALESCE(SUM(CASE WHEN status='finished'
                                                    THEN 1 ELSE 0 END), 0) AS finished,
                                  (SELECT COUNT(*) FROM pasien) AS total_pasien
                           FROM kunjungan
                           WHERE tanggal=?""",
                        (today_parameter,),
                    )
                    queue_cursor = con.execute(
                        """SELECT k.tanggal, k.kode_poli, k.nomor_antrean,
                                  p.no_rm, p.nama, pl.nama_poli,
                                  k.status, k.doctor_name
                           FROM kunjungan k
                           JOIN pasien p ON p.id=k.pasien_id
                           JOIN poli pl ON pl.kode_poli=k.kode_poli
                           WHERE k.tanggal=?
                           ORDER BY CASE WHEN LOWER(TRIM(k.status)) IN
                                             ('planned', 'antre', 'menunggu',
                                              'initial_exam', 'waiting_doctor',
                                              'menunggu dokter', 'in_progress',
                                              'sedang diperiksa')
                                         THEN 0 ELSE 1 END,
                                    k.kode_poli, k.nomor_antrean
                           LIMIT 12""",
                        (today_parameter,),
                    )
                    clinic_counts_cursor = con.execute(
                        """SELECT pl.kode_poli, pl.nama_poli, COUNT(*) AS jumlah
                           FROM kunjungan k
                           JOIN poli pl ON pl.kode_poli=k.kode_poli
                           WHERE k.tanggal=?
                           GROUP BY pl.kode_poli, pl.nama_poli
                           ORDER BY jumlah DESC, pl.nama_poli""",
                        (today_parameter,),
                    )
                    schedules_cursor = con.execute(
                        """SELECT n.nama, n.kode_dokter, pl.nama_poli,
                                  j.jam_mulai, j.jam_selesai, j.kuota_pasien
                           FROM jadwal_praktik j
                           JOIN tenaga_kesehatan n ON n.id_nakes=j.id_nakes
                           JOIN poli pl ON pl.kode_poli=j.kode_poli
                           WHERE j.hari=? AND j.status='Aktif'
                           ORDER BY pl.nama_poli, n.nama, j.jam_mulai""",
                        (days[hari_ini.weekday()],),
                    )
                    summary = summary_cursor.fetchone()
                    queue = queue_cursor.fetchall()
                    clinic_counts = clinic_counts_cursor.fetchall()
                    available_schedules = schedules_cursor.fetchall()
                total_pasien = summary["total_pasien"]
            finally:
                con.close()
            return render_template(
                "dashboard_petugas.html",
                total_pasien=total_pasien,
                summary=summary,
                queue=queue,
                clinic_counts=clinic_counts,
                available_schedules=available_schedules,
                today=hari_ini.isoformat(),
            )
        con = open_db(autocommit=True)
        try:
            with db_pipeline(con):
                totals_cursor = con.execute(
                    """SELECT
                           (SELECT COUNT(*) FROM pasien) AS pasien,
                           (SELECT COUNT(*) FROM kunjungan) AS kunjungan,
                           (SELECT COUNT(*) FROM pemeriksaan) AS pemeriksaan,
                           (SELECT COUNT(*) FROM diagnosis) AS diagnosis"""
                )
                poli_cursor = con.execute(
                    """SELECT kode_poli, COUNT(*) AS jumlah
                       FROM kunjungan GROUP BY kode_poli ORDER BY kode_poli"""
                )
                diag_cursor = con.execute(
                    """SELECT kode_icd, nama_diagnosis, COUNT(*) AS jumlah
                       FROM diagnosis
                       GROUP BY kode_icd, nama_diagnosis
                       ORDER BY jumlah DESC, kode_icd
                       LIMIT 10"""
                )
                latest_cursor = con.execute(
                    """SELECT k.id, k.tanggal, k.kode_poli, k.nomor_antrean,
                              k.status, p.no_rm, p.nama
                       FROM kunjungan k
                       JOIN pasien p ON p.id=k.pasien_id
                       ORDER BY k.tanggal DESC, k.id DESC
                       LIMIT 6"""
                )
                totals = totals_cursor.fetchone()
                kunjungan_per_poli = poli_cursor.fetchall()
                diagnosis_teratas = diag_cursor.fetchall()
                kunjungan_terbaru = latest_cursor.fetchall()
            pasien = totals["pasien"]
            kunjungan = totals["kunjungan"]
            pemeriksaan = totals["pemeriksaan"]
            diagnosis = totals["diagnosis"]
        finally:
            con.close()
        return render_template(
            "dashboard.html",
            total={"pasien": pasien, "kunjungan": kunjungan, "pemeriksaan": pemeriksaan, "diagnosis": diagnosis},
            kunjungan_per_poli=kunjungan_per_poli,
            diagnosis_teratas=diagnosis_teratas,
            kunjungan_terbaru=kunjungan_terbaru,
        )

    @app.route("/portal-pasien")
    def portal_pasien():
        if not app.config["REMOTE_MODE"]:
            abort(404)
        require_remote_role("patient")
        con = open_db(autocommit=True)
        try:
            pasien = con.execute(
                """SELECT p.id, p.no_rm, p.nama
                   FROM pasien_auth pa
                   JOIN pasien p ON p.id=pa.pasien_id
                   WHERE pa.user_id=?""",
                (g.user_id,),
            ).fetchone()
            visits = []
            diagnoses = []
            prescriptions = []
            if pasien:
                patient_id = pasien["id"]
                visits = con.execute(
                    """SELECT k.id, k.tanggal, k.status, k.nomor_antrean,
                              pl.nama_poli, pl.kode_poli, k.doctor_name
                       FROM kunjungan k
                       JOIN poli pl ON pl.kode_poli=k.kode_poli
                       WHERE k.pasien_id=?
                       ORDER BY k.tanggal DESC, k.id DESC""",
                    (patient_id,),
                ).fetchall()
                diagnoses = con.execute(
                    """SELECT d.kode_icd, d.nama_diagnosis, k.tanggal, pl.nama_poli
                       FROM diagnosis d
                       JOIN kunjungan k ON k.id=d.kunjungan_id
                       JOIN poli pl ON pl.kode_poli=k.kode_poli
                       WHERE k.pasien_id=?
                       ORDER BY k.tanggal DESC, d.id DESC""",
                    (patient_id,),
                ).fetchall()
                prescriptions = con.execute(
                    """SELECT r.nomor_resep, r.tanggal, r.status, o.nama_obat,
                              o.kekuatan, d.jumlah, d.aturan_pakai
                       FROM resep r
                       JOIN kunjungan k ON k.id=r.kunjungan_id
                       JOIN detail_resep d ON d.resep_id=r.id
                       JOIN obat o ON o.kode_obat=d.kode_obat
                       WHERE k.pasien_id=?
                       ORDER BY r.tanggal DESC, r.id DESC""",
                    (patient_id,),
                ).fetchall()
        finally:
            con.close()
        return render_template(
            "portal_pasien.html",
            pasien=pasien,
            visits=visits,
            diagnoses=diagnoses,
            prescriptions=prescriptions,
        )

    @app.route("/laporan")
    def laporan():
        require_remote_role("clinic_staff")
        hari_ini = date.today()
        try:
            mulai = date.fromisoformat(
                request.args.get("mulai", (hari_ini - timedelta(days=6)).isoformat())
            )
            sampai = date.fromisoformat(request.args.get("sampai", hari_ini.isoformat()))
            if mulai > sampai:
                raise ValueError("Tanggal mulai melewati tanggal akhir.")
        except ValueError:
            return render_template(
                "laporan.html",
                error="Rentang tanggal tidak valid. Pilih tanggal mulai yang tidak melewati tanggal akhir.",
                mulai=(hari_ini - timedelta(days=6)).isoformat(),
                sampai=hari_ini.isoformat(),
                total=0,
                pembayaran={"BPJS": 0, "UMUM": 0},
                poli_rows=[],
                daily_rows=[],
                diagnosis_rows=[],
            ), 400

        con = open_db(autocommit=True)
        try:
            date_parameters = (
                (mulai, sampai)
                if app.config["REMOTE_MODE"]
                else (mulai.isoformat(), sampai.isoformat())
            )
            with db_pipeline(con):
                total_cursor = con.execute(
                    "SELECT COUNT(*) AS jumlah FROM kunjungan WHERE tanggal BETWEEN ? AND ?",
                    date_parameters,
                )
                pembayaran_cursor = con.execute(
                    """SELECT p.cara_bayar, COUNT(*) AS jumlah
                       FROM kunjungan k
                       JOIN pasien p ON p.id=k.pasien_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       GROUP BY p.cara_bayar""",
                    date_parameters,
                )
                poli_cursor = con.execute(
                    """SELECT pl.nama_poli, COUNT(*) AS jumlah
                       FROM kunjungan k
                       JOIN poli pl ON pl.kode_poli=k.kode_poli
                       WHERE k.tanggal BETWEEN ? AND ?
                       GROUP BY pl.nama_poli
                       ORDER BY jumlah DESC, pl.nama_poli""",
                    date_parameters,
                )
                daily_cursor = con.execute(
                    """SELECT tanggal, COUNT(*) AS jumlah
                       FROM kunjungan
                       WHERE tanggal BETWEEN ? AND ?
                       GROUP BY tanggal
                       ORDER BY tanggal""",
                    date_parameters,
                )
                diagnosis_cursor = con.execute(
                    """SELECT d.kode_icd, d.nama_diagnosis, COUNT(*) AS jumlah
                       FROM diagnosis d
                       JOIN kunjungan k ON k.id=d.kunjungan_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       GROUP BY d.kode_icd, d.nama_diagnosis
                       ORDER BY jumlah DESC, d.kode_icd
                       LIMIT 5""",
                    date_parameters,
                )
                clinic_cursor = con.execute("SELECT key, value FROM clinic_settings")

                total = total_cursor.fetchone()["jumlah"]
                pembayaran_rows = pembayaran_cursor.fetchall()
                poli_rows = poli_cursor.fetchall()
                daily_rows = daily_cursor.fetchall()
                diagnosis_rows = diagnosis_cursor.fetchall()
                clinic_rows = clinic_cursor.fetchall()
            pembayaran = {"BPJS": 0, "UMUM": 0}
            pembayaran.update({row["cara_bayar"]: row["jumlah"] for row in pembayaran_rows})
            clinic = clinic_profile_from_rows(clinic_rows)

            if request.args.get("format") == "csv":
                output = io.StringIO()
                writer = csv.writer(output)
                writer.writerow((clinic["nama"],))
                for field in ("alamat", "telepon", "email", "izin"):
                    if clinic[field]:
                        writer.writerow((clinic[field],))
                writer.writerow(())
                writer.writerow(("Jenis", "Tanggal atau poli", "Jumlah kunjungan"))
                for row in daily_rows:
                    writer.writerow(("Harian", row["tanggal"], row["jumlah"]))
                for row in poli_rows:
                    writer.writerow(("Poli", row["nama_poli"], row["jumlah"]))
                filename = f"laporan-kunjungan-{mulai.isoformat()}-{sampai.isoformat()}.csv"
                return Response(
                    "\ufeff" + output.getvalue(),
                    content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
            report_format = request.args.get("format")
            title = f"Laporan Kunjungan {mulai.isoformat()} - {sampai.isoformat()}"
            if report_format in {"svg", "png", "jpg", "jpeg"}:
                max_value = max([row["jumlah"] for row in daily_rows], default=1)
                bar_width = 620
                row_height = 34
                chart_height = max(row_height * len(daily_rows), 40)
                image_height = chart_height + 112
                if report_format != "svg":
                    image = Image.new("RGB", (800, image_height), "#fbfaf6")
                    draw = ImageDraw.Draw(image)
                    font = ImageFont.load_default(size=14)
                    title_font = ImageFont.load_default(size=20)
                    draw.text((16, 16), clinic["nama"], fill="#26382c", font=title_font)
                    draw.text((16, 44), title, fill="#26382c", font=font)
                    address = " · ".join(
                        value for value in (clinic["alamat"], clinic["telepon"])
                        if value
                    )
                    if address:
                        draw.text((16, 68), address, fill="#657166", font=font)
                    if daily_rows:
                        for index, row in enumerate(daily_rows):
                            width = int(bar_width * row["jumlah"] / max_value) if max_value else 0
                            y = 108 + index * row_height
                            draw.text((16, y - 10), str(row["tanggal"]), fill="#344536", font=font)
                            draw.rounded_rectangle(
                                (150, y - 12, 150 + width, y + 7),
                                radius=7,
                                fill="#2d5a3c",
                            )
                            draw.text(
                                (158 + width, y - 10),
                                str(row["jumlah"]),
                                fill="#26382c",
                                font=font,
                            )
                    else:
                        draw.text(
                            (16, 108),
                            "Tidak ada kunjungan pada periode ini.",
                            fill="#657166",
                            font=font,
                        )
                    output = io.BytesIO()
                    extension = "png" if report_format == "png" else "jpg"
                    mime = "image/png" if extension == "png" else "image/jpeg"
                    save_options = {"optimize": True}
                    if extension == "jpg":
                        save_options["quality"] = 92
                    image.save(output, format="PNG" if extension == "png" else "JPEG", **save_options)
                    filename = f"laporan-kunjungan-{mulai.isoformat()}-{sampai.isoformat()}.{extension}"
                    return Response(
                        output.getvalue(),
                        mimetype=mime,
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                    )

                bars = []
                for index, row in enumerate(daily_rows):
                    width = int(bar_width * row["jumlah"] / max_value) if max_value else 0
                    y = 108 + index * row_height
                    bars.append(
                        f'<text x="16" y="{y}" fill="#344536" font-size="12">{xml_escape(str(row["tanggal"]))}</text>'
                        f'<rect x="150" y="{y-12}" width="{width}" height="18" rx="7" fill="#2d5a3c"/>'
                        f'<text x="{158+width}" y="{y}" fill="#26382c" font-size="12">{row["jumlah"]}</text>'
                    )
                address = " · ".join(
                    value for value in (clinic["alamat"], clinic["telepon"])
                    if value
                )
                svg = (
                    '<svg xmlns="http://www.w3.org/2000/svg" width="800" '
                    f'height="{image_height}" viewBox="0 0 800 {image_height}">'
                    f'<rect width="800" height="{image_height}" fill="#fbfaf6"/>'
                    f'<text x="16" y="26" fill="#26382c" font-size="18" font-weight="700">{xml_escape(clinic["nama"])}</text>'
                    f'<text x="16" y="50" fill="#26382c" font-size="13">{xml_escape(title)}</text>'
                    f'<text x="16" y="74" fill="#657166" font-size="12">{xml_escape(address)}</text>'
                    + "".join(bars)
                    + "</svg>"
                )
                return Response(
                    svg,
                    mimetype="image/svg+xml",
                    headers={
                        "Content-Disposition":
                            f'attachment; filename="laporan-kunjungan-{mulai.isoformat()}-{sampai.isoformat()}.svg"'
                    },
                )
            if report_format == "doc":
                document = Document()
                document.add_heading(clinic["nama"], level=0)
                for field in ("alamat", "telepon", "email", "izin"):
                    if clinic[field]:
                        document.add_paragraph(clinic[field])
                document.add_heading(title, level=1)
                document.add_paragraph(f"Total kunjungan: {total}")
                document.add_paragraph(f"Kunjungan BPJS: {pembayaran['BPJS']}")
                document.add_paragraph(f"Kunjungan umum: {pembayaran['UMUM']}")
                document.add_heading("Kunjungan berdasarkan tanggal", level=2)
                table = document.add_table(rows=1, cols=2)
                table.rows[0].cells[0].text = "Tanggal"
                table.rows[0].cells[1].text = "Jumlah"
                for row in daily_rows:
                    cells = table.add_row().cells
                    cells[0].text = str(row["tanggal"])
                    cells[1].text = str(row["jumlah"])
                document.add_heading("Kunjungan per poli", level=2)
                for row in poli_rows:
                    document.add_paragraph(f"{row['nama_poli']}: {row['jumlah']}")
                document.add_heading("Diagnosis terbanyak", level=2)
                for row in diagnosis_rows:
                    document.add_paragraph(f"{row['kode_icd']} - {row['nama_diagnosis']}: {row['jumlah']}")
                output = io.BytesIO()
                document.save(output)
                filename = f"laporan-kunjungan-{mulai.isoformat()}-{sampai.isoformat()}.docx"
                return Response(
                    output.getvalue(),
                    mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
            if report_format == "pdf":
                output = io.BytesIO()
                document = SimpleDocTemplate(output, pagesize=A4)
                styles = getSampleStyleSheet()
                content = [
                    Paragraph(xml_escape(clinic["nama"]), styles["Title"]),
                ]
                content.extend(
                    Paragraph(xml_escape(clinic[field]), styles["Normal"])
                    for field in ("alamat", "telepon", "email", "izin")
                    if clinic[field]
                )
                content.extend([
                    Paragraph(title, styles["Title"]),
                    Spacer(1, 12),
                    Paragraph(f"Total kunjungan: {total}", styles["Normal"]),
                    Paragraph(f"Kunjungan BPJS: {pembayaran['BPJS']}", styles["Normal"]),
                    Paragraph(f"Kunjungan umum: {pembayaran['UMUM']}", styles["Normal"]),
                    Spacer(1, 12),
                    Paragraph("Kunjungan berdasarkan tanggal", styles["Heading2"]),
                ])
                table_data = [["Tanggal", "Jumlah"]]
                table_data.extend([[str(row["tanggal"]), str(row["jumlah"])] for row in daily_rows])
                table = Table(table_data, colWidths=[180, 80])
                table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f80ed")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ]))
                content.append(table)
                content.append(Spacer(1, 12))
                content.append(Paragraph("Kunjungan per poli", styles["Heading2"]))
                poli_data = [["Poli", "Jumlah"]]
                poli_data.extend([[str(row["nama_poli"]), str(row["jumlah"])] for row in poli_rows])
                poli_table = Table(poli_data, colWidths=[260, 80])
                poli_table.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2f80ed")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ]))
                content.append(poli_table)
                document.build(content)
                filename = f"laporan-kunjungan-{mulai.isoformat()}-{sampai.isoformat()}.pdf"
                return Response(
                    output.getvalue(),
                    mimetype="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'},
                )
        finally:
            con.close()

        return render_template(
            "laporan.html",
            mulai=mulai.isoformat(),
            sampai=sampai.isoformat(),
            total=total,
            pembayaran=pembayaran,
            poli_rows=poli_rows,
            daily_rows=daily_rows,
            diagnosis_rows=diagnosis_rows,
            clinic=clinic,
            error=None,
        )

    @app.route("/billing")
    def billing():
        require_exact_remote_role("billing")
        return billing_dashboard_response()

    @app.route("/billing/<int:invoice_id>/bayar", methods=["POST"])
    def bayar_tagihan_kunjungan(invoice_id):
        require_exact_remote_role("billing")
        return_endpoint = (
            "dashboard"
            if request.form.get("return_to") == "dashboard"
            else "billing"
        )
        redirect_params = {}
        mulai_param = request.form.get("mulai", "").strip()
        sampai_param = request.form.get("sampai", "").strip()
        status_param = request.form.get("status", "").strip()
        if mulai_param and sampai_param:
            redirect_params["mulai"] = mulai_param
            redirect_params["sampai"] = sampai_param
        if status_param in {"semua", "belum_bayar", "lunas", "tunggakan"} and status_param != "semua":
            redirect_params["status"] = status_param

        def redirect_back():
            return redirect(url_for(return_endpoint, **redirect_params))

        try:
            amount = float(request.form["jumlah_bayar"])
            method = request.form["metode_pembayaran"].strip()
        except (KeyError, TypeError, ValueError):
            flash("Data pembayaran tidak valid.", "error")
            return redirect_back()
        if not isfinite(amount) or amount <= 0 or method not in {
            "Tunai", "Debit", "Transfer",
        }:
            flash("Jumlah atau metode pembayaran tidak valid.", "error")
            return redirect_back()

        con = open_db()
        invoice = con.execute(
            """SELECT bi.*, p.cara_bayar
               FROM billing_invoices bi
               JOIN kunjungan k ON k.id=bi.kunjungan_id
               JOIN pasien p ON p.id=k.pasien_id
               WHERE bi.id=?""",
            (invoice_id,),
        ).fetchone()
        if not invoice:
            con.close()
            abort(404)
        if invoice["cara_bayar"] == "BPJS":
            con.close()
            flash("Pasien BPJS tidak melakukan pembayaran di Kasir.", "error")
            return redirect_back()
        if invoice["status"] == "lunas":
            con.close()
            flash("Tagihan kunjungan sudah lunas.", "error")
            return redirect_back()
        unpriced = con.execute(
            """SELECT COUNT(*) AS count FROM billing_invoice_items
               WHERE invoice_id=? AND subtotal IS NULL""",
            (invoice_id,),
        ).fetchone()["count"]
        if unpriced:
            con.close()
            flash("Lengkapi tarif yang belum diatur sebelum menerima pembayaran.", "error")
            return redirect_back()
        outstanding = max(
            0.0, float(invoice["total_tagihan"]) - float(invoice["total_bayar"])
        )
        if outstanding <= 0:
            con.close()
            flash("Tagihan tidak memiliki sisa pembayaran.", "error")
            return redirect_back()
        if amount > outstanding:
            con.close()
            flash("Pembayaran melebihi sisa tagihan.", "error")
            return redirect_back()

        received_at = datetime.now().astimezone().isoformat(timespec="seconds")
        cashier = (
            session.get("display_name")
            or session.get("user_email")
            or "Kasir"
        )
        new_total_paid = float(invoice["total_bayar"]) + amount
        updated = con.execute(
            """UPDATE billing_invoices
               SET total_bayar=?,
                   status=CASE WHEN ? >= total_tagihan THEN 'lunas'
                               ELSE 'belum_bayar' END,
                   metode_pembayaran=CASE WHEN ? >= total_tagihan THEN ? ELSE NULL END,
                   waktu_bayar=CASE WHEN ? >= total_tagihan THEN ? ELSE NULL END
               WHERE id=? AND status='belum_bayar' AND total_bayar=?""",
            (
                new_total_paid, new_total_paid, new_total_paid, method,
                new_total_paid, received_at, invoice_id, invoice["total_bayar"],
            ),
        )
        if updated.rowcount != 1:
            con.rollback()
            con.close()
            flash("Tagihan berubah saat diproses. Muat ulang halaman Kasir.", "error")
            return redirect_back()
        con.execute(
            """INSERT INTO billing_payments
               (invoice_id, jumlah, metode, diterima_oleh, diterima_pada)
               VALUES (?, ?, ?, ?, ?)""",
            (invoice_id, amount, method, cashier, received_at),
        )
        con.commit()
        con.close()
        flash("Pembayaran berhasil dicatat.", "success")
        return redirect_back()

    @app.route("/billing/<int:invoice_id>/kuitansi")
    def cetak_kuitansi(invoice_id):
        require_exact_remote_role("billing")
        con = open_db(autocommit=True)
        try:
            with db_pipeline(con):
                invoice_cursor = con.execute(
                    """SELECT bi.*, k.tanggal, k.id AS kunjungan_id,
                              p.no_rm, p.nama, p.cara_bayar
                       FROM billing_invoices bi
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       JOIN pasien p ON p.id=k.pasien_id
                       WHERE bi.id=?""",
                    (invoice_id,),
                )
                items_cursor = con.execute(
                    """SELECT jenis, deskripsi, jumlah, harga_satuan, subtotal
                       FROM billing_invoice_items
                       WHERE invoice_id=? ORDER BY id""",
                    (invoice_id,),
                )
                payments_cursor = con.execute(
                    """SELECT jumlah, metode, diterima_oleh, diterima_pada
                       FROM billing_payments
                       WHERE invoice_id=? ORDER BY id""",
                    (invoice_id,),
                )
                clinic_cursor = con.execute("SELECT key, value FROM clinic_settings")
                invoice = invoice_cursor.fetchone()
                items = items_cursor.fetchall()
                payments = payments_cursor.fetchall()
                clinic_rows = clinic_cursor.fetchall()
        finally:
            con.close()
        if not invoice:
            abort(404)
        profile = clinic_profile_from_rows(clinic_rows)
        total_tagihan = max(0.0, float(invoice["total_tagihan"] or 0))
        total_bayar = max(0.0, float(invoice["total_bayar"] or 0))
        sisa_tagihan = max(0.0, total_tagihan - total_bayar)
        kelebihan_bayar = max(0.0, total_bayar - total_tagihan)
        return render_template(
            "billing_receipt.html",
            invoice=invoice,
            items=items,
            payments=payments,
            clinic=profile,
            sisa_tagihan=sisa_tagihan,
            kelebihan_bayar=kelebihan_bayar,
        )

    @app.route("/laporan-keuangan")
    def laporan_keuangan():
        require_exact_remote_role("billing")
        today = date.today()
        try:
            mulai = date.fromisoformat(
                (request.args.get("mulai") or today.replace(day=1).isoformat()).strip()
            )
            sampai = date.fromisoformat(
                (request.args.get("sampai") or today.isoformat()).strip()
            )
        except ValueError:
            abort(400, description="Periode laporan keuangan tidak valid.")
        if mulai > sampai:
            abort(400, description="Tanggal awal tidak boleh melewati tanggal akhir.")

        con = open_db(autocommit=True)
        try:
            with db_pipeline(con):
                refresh_billing_period(con, mulai, sampai)
                summary_cursor = con.execute(
                    """SELECT COUNT(*) AS total_transaksi,
                              COALESCE(SUM(bi.total_tagihan), 0) AS total_tagihan,
                              COALESCE(SUM(CASE WHEN bi.status='belum_bayar'
                                                 AND bi.total_tagihan > bi.total_bayar
                                                THEN bi.total_tagihan-bi.total_bayar
                                                ELSE 0 END), 0) AS tunggakan
                       FROM billing_invoices bi
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       WHERE k.tanggal BETWEEN ? AND ?""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                payments_cursor = con.execute(
                    """SELECT COALESCE(SUM(jumlah), 0) AS pembayaran_diterima
                       FROM billing_payments
                       WHERE diterima_pada>=? AND diterima_pada<?""",
                    (
                        mulai.isoformat(),
                        (sampai + timedelta(days=1)).isoformat(),
                    ),
                )
                rows_cursor = con.execute(
                    """SELECT bi.id, bi.kunjungan_id, bi.total_tagihan,
                              bi.total_bayar, bi.status, k.tanggal, p.no_rm, p.nama
                       FROM billing_invoices bi
                       JOIN kunjungan k ON k.id=bi.kunjungan_id
                       JOIN pasien p ON p.id=k.pasien_id
                       WHERE k.tanggal BETWEEN ? AND ?
                       ORDER BY k.tanggal DESC, bi.id DESC""",
                    (mulai.isoformat(), sampai.isoformat()),
                )
                clinic_cursor = con.execute("SELECT key, value FROM clinic_settings")
                summary = summary_cursor.fetchone()
                payments = payments_cursor.fetchone()
                rows = rows_cursor.fetchall()
                clinic_rows = clinic_cursor.fetchall()
            if not isinstance(con, PostgresConnection):
                con.commit()
        finally:
            con.close()
        clinic = clinic_profile_from_rows(clinic_rows)
        return render_template(
            "laporan_keuangan.html",
            summary=summary,
            payments=payments,
            rows=rows,
            mulai=mulai.isoformat(),
            sampai=sampai.isoformat(),
            clinic=clinic,
        )

    @app.route("/admin/billing-settings", methods=["GET", "POST"])
    def admin_billing_settings():
        require_exact_remote_role("admin")
        con = open_db(autocommit=(request.method == "GET"))
        error = None
        if request.method == "POST":
            action = request.form.get("action", "")
            if action == "clinic":
                profile_values = {
                    "nama": request.form.get("nama", "").strip(),
                    "alamat": request.form.get("alamat", "").strip(),
                    "telepon": request.form.get("telepon", "").strip(),
                    "email": request.form.get("email", "").strip(),
                    "izin": request.form.get("izin", "").strip(),
                }
                if not profile_values["nama"]:
                    error = "Nama klinik wajib diisi."
                else:
                    for key, value in profile_values.items():
                        con.execute(
                            """INSERT INTO clinic_settings (key, value)
                               VALUES (?, ?)
                               ON CONFLICT (key) DO UPDATE SET value=excluded.value""",
                            (key, value),
                        )
                    con.commit()
                    flash("Identitas klinik berhasil disimpan.", "success")
                    con.close()
                    return redirect(url_for("admin_billing_settings"))
            elif action == "medicine":
                try:
                    price = float(request.form.get("harga_satuan", ""))
                    if not isfinite(price) or price < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    error = "Harga obat harus berupa angka nol atau lebih."
                if not error:
                    updated = con.execute(
                        "UPDATE obat SET harga_satuan=? WHERE kode_obat=?",
                        (price, request.form.get("kode_obat", "").strip()),
                    )
                    if updated.rowcount != 1:
                        error = "Obat tidak ditemukan."
                    else:
                        con.commit()
                        flash("Harga obat berhasil diperbarui.", "success")
                        con.close()
                        return redirect(url_for("admin_billing_settings"))
            elif action == "lab":
                try:
                    test_id = int(request.form.get("test_id", ""))
                    price = float(request.form.get("tarif", ""))
                    if not isfinite(price) or price < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    error = "Tarif laboratorium harus berupa angka nol atau lebih."
                if not error:
                    updated = con.execute(
                        "UPDATE lab_test_catalog SET tarif=? WHERE id=?",
                        (price, test_id),
                    )
                    if updated.rowcount != 1:
                        error = "Pemeriksaan laboratorium tidak ditemukan."
                    else:
                        con.commit()
                        flash("Tarif laboratorium berhasil diperbarui.", "success")
                        con.close()
                        return redirect(url_for("admin_billing_settings"))
            elif action == "procedure_add":
                code = request.form.get("kode_tindakan", "").strip()
                name = request.form.get("nama_tindakan", "").strip()
                try:
                    price = float(request.form.get("tarif", ""))
                    if not code or not name or not isfinite(price) or price < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    error = "Kode, nama tindakan, dan tarif valid wajib diisi."
                if not error:
                    duplicate = con.execute(
                        """SELECT 1 FROM tarif_tindakan
                           WHERE kode_tindakan=? OR nama_tindakan=?""",
                        (code, name),
                    ).fetchone()
                    if duplicate:
                        error = "Kode atau nama tindakan sudah terdaftar."
                    else:
                        con.execute(
                            """INSERT INTO tarif_tindakan
                               (kode_tindakan, nama_tindakan, tarif)
                               VALUES (?, ?, ?)""",
                            (code, name, price),
                        )
                        con.commit()
                        flash("Tarif tindakan berhasil ditambahkan.", "success")
                        con.close()
                        return redirect(url_for("admin_billing_settings"))
            elif action == "procedure_update":
                try:
                    procedure_id = int(request.form.get("procedure_id", ""))
                    price = float(request.form.get("tarif", ""))
                    if not isfinite(price) or price < 0:
                        raise ValueError
                except (TypeError, ValueError):
                    error = "Tarif tindakan harus berupa angka nol atau lebih."
                if not error:
                    updated = con.execute(
                        "UPDATE tarif_tindakan SET tarif=? WHERE id=?",
                        (price, procedure_id),
                    )
                    if updated.rowcount != 1:
                        error = "Tarif tindakan tidak ditemukan."
                    else:
                        con.commit()
                        flash("Tarif tindakan berhasil diperbarui.", "success")
                        con.close()
                        return redirect(url_for("admin_billing_settings"))
            else:
                error = "Aksi pengaturan billing tidak valid."

        with db_pipeline(con):
            clinic_cursor = con.execute("SELECT key, value FROM clinic_settings")
            medicines_cursor = con.execute(
                "SELECT kode_obat, nama_obat, kekuatan, harga_satuan FROM obat ORDER BY nama_obat"
            )
            lab_cursor = con.execute(
                """SELECT id, loinc_code, nama_pemeriksaan, tarif
                   FROM lab_test_catalog ORDER BY nama_pemeriksaan"""
            )
            proc_cursor = con.execute(
                """SELECT id, kode_tindakan, nama_tindakan, tarif, aktif
                   FROM tarif_tindakan ORDER BY nama_tindakan"""
            )
            clinic_rows = clinic_cursor.fetchall()
            medicines = medicines_cursor.fetchall()
            lab_tests = lab_cursor.fetchall()
            procedures = proc_cursor.fetchall()
        profile = clinic_profile_from_rows(clinic_rows)
        con.close()
        return render_template(
            "admin_billing_settings.html",
            profile=profile,
            medicines=medicines,
            lab_tests=lab_tests,
            procedures=procedures,
            error=error,
        )

    @app.route("/pasien", methods=["GET", "POST"])
    def pasien():
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
        )
        if request.method == "POST":
            require_remote_role("clinic_staff")
        error = None
        con = open_db(autocommit=(request.method == "GET"))
        patient_scope = ""
        patient_scope_parameters = ()
        if app.config["REMOTE_MODE"] and g.get("user_role") == "doctor":
            patient_scope = """ AND EXISTS (
                SELECT 1 FROM kunjungan scoped_visit
                WHERE scoped_visit.pasien_id=p.id
                  AND scoped_visit.doctor_name=?
            )"""
            patient_scope_parameters = (g.auth_claims["app_metadata"]["doctor_name"],)
        elif app.config["REMOTE_MODE"] and g.get("user_role") == "nutritionist":
            patient_scope = """ AND EXISTS (
                SELECT 1 FROM kunjungan scoped_visit
                WHERE scoped_visit.pasien_id=p.id AND scoped_visit.kode_poli='GZI'
            )"""
        if request.method == "POST":
            data = patient_form_values(request.form)
            error = validate_patient_form(data, con)
            if not error:
                try:
                    patient_id, no_rm = create_patient_record(data, con)
                    con.commit()
                    con.close()
                    flash(
                        f"Pasien berhasil disimpan. No. RM: {no_rm}",
                        "success",
                    )
                    return redirect(url_for("pasien"))
                except Exception as exc:
                    con.rollback()
                    app.logger.exception("Gagal menyimpan pasien baru")
                    error = "Pasien tidak dapat disimpan. Periksa koneksi database, No. RM, NIK, atau akses akun."
        rows = con.execute(
            """SELECT p.id, p.no_rm, p.nik, p.nama, p.tanggal_lahir,
                      p.jenis_kelamin, p.tempat_lahir, p.alamat, p.no_telepon
               FROM pasien p
               WHERE 1=1""" + patient_scope + """
               ORDER BY p.id DESC""",
            patient_scope_parameters,
        ).fetchall()
        con.close()
        return render_template(
            "pasien.html",
            rows=rows,
            error=error,
        )

    @app.route("/pasien/<int:pasien_id>/riwayat")
    def riwayat_pasien(pasien_id):
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
        )
        con = open_db()
        patient_scope = ""
        visit_scope = ""
        scope_parameters = ()
        if app.config["REMOTE_MODE"] and g.get("user_role") == "doctor":
            doctor_name = g.auth_claims["app_metadata"]["doctor_name"]
            patient_scope = """ AND EXISTS (
                SELECT 1 FROM kunjungan scoped_visit
                WHERE scoped_visit.pasien_id=p.id
                  AND scoped_visit.doctor_name=?
            )"""
            visit_scope = " AND k.doctor_name=?"
            scope_parameters = (doctor_name,)
        elif app.config["REMOTE_MODE"] and g.get("user_role") == "nutritionist":
            patient_scope = """ AND EXISTS (
                SELECT 1 FROM kunjungan scoped_visit
                WHERE scoped_visit.pasien_id=p.id AND scoped_visit.kode_poli='GZI'
            )"""
            visit_scope = " AND k.kode_poli='GZI'"

        patient = con.execute(
            """SELECT p.id, p.no_rm, p.nama, p.tanggal_lahir,
                      p.jenis_kelamin, p.cara_bayar, p.allergy_type,
                      p.allergy_details, p.disease_history_status,
                      p.disease_history_name, p.disease_history_details
               FROM pasien p
               WHERE p.id=?""" + patient_scope,
            (pasien_id, *scope_parameters),
        ).fetchone()
        if not patient:
            con.close()
            abort(404)

        visits = con.execute(
            """SELECT k.id, k.tanggal, k.status, k.keluhan, k.doctor_name,
                      k.kode_poli, k.nomor_antrean,
                      pl.nama_poli, pm.subjektif, pm.objektif, pm.assessment,
                      pm.plan, pm.tindakan, pm.dicatat_oleh, pm.dicatat_pada,
                      pm.tanggal AS tanggal_pemeriksaan
               FROM kunjungan k
               JOIN poli pl ON pl.kode_poli=k.kode_poli
               LEFT JOIN pemeriksaan pm ON pm.kunjungan_id=k.id
               WHERE k.pasien_id=?""" + visit_scope + """
               ORDER BY k.tanggal DESC, k.id DESC""",
            (pasien_id, *scope_parameters),
        ).fetchall()
        visit_by_id = {}
        for row in visits:
            visit = dict(row)
            visit["diagnoses"] = []
            visit["observations"] = []
            visit["prescriptions"] = []
            visit_by_id[visit["id"]] = visit

        diagnoses = con.execute(
            """SELECT d.kunjungan_id, d.kode_icd, d.nama_diagnosis, d.jenis
               FROM diagnosis d
               JOIN kunjungan k ON k.id=d.kunjungan_id
               WHERE k.pasien_id=?""" + visit_scope + """
               ORDER BY d.id""",
            (pasien_id, *scope_parameters),
        ).fetchall()
        for row in diagnoses:
            visit_by_id[row["kunjungan_id"]]["diagnoses"].append(dict(row))

        observations = con.execute(
            """SELECT o.kunjungan_id, o.nama_pemeriksaan, o.nilai, o.satuan
               FROM pemeriksaan_observation o
               JOIN kunjungan k ON k.id=o.kunjungan_id
               WHERE k.pasien_id=?""" + visit_scope + """
               ORDER BY o.id""",
            (pasien_id, *scope_parameters),
        ).fetchall()
        for row in observations:
            visit_by_id[row["kunjungan_id"]]["observations"].append(dict(row))

        prescriptions = con.execute(
            """SELECT r.id AS resep_id, r.kunjungan_id, r.nomor_resep,
                      r.tanggal AS tanggal_resep, r.status AS status_resep,
                      r.dibuat_oleh, r.dibuat_pada,
                      d.id AS detail_id, d.jumlah, d.dosis, d.frekuensi,
                      d.aturan_pakai,
                      o.nama_obat, o.kekuatan, o.satuan,
                      COALESCE(t.jumlah_tagihan, 0) AS jumlah_tagihan,
                      COALESCE(t.jumlah_bayar, 0) AS jumlah_bayar,
                      COALESCE(t.status, 'belum_bayar') AS status_pembayaran
               FROM resep r
               JOIN kunjungan k ON k.id=r.kunjungan_id
               LEFT JOIN detail_resep d ON d.resep_id=r.id
               LEFT JOIN obat o ON o.kode_obat=d.kode_obat
               LEFT JOIN tagihan t ON t.resep_id=r.id
               WHERE k.pasien_id=?""" + visit_scope + """
               ORDER BY r.tanggal DESC, r.id DESC, d.id""",
            (pasien_id, *scope_parameters),
        ).fetchall()
        prescription_by_id = {}
        for row in prescriptions:
            resep_id = row["resep_id"]
            if resep_id not in prescription_by_id:
                prescription = dict(row)
                prescription["medicines"] = []
                prescription_by_id[resep_id] = prescription
                visit_by_id[row["kunjungan_id"]]["prescriptions"].append(prescription)
            if row["detail_id"] is not None:
                prescription_by_id[resep_id]["medicines"].append({
                    "nama_obat": row["nama_obat"],
                    "kekuatan": row["kekuatan"],
                    "satuan": row["satuan"],
                    "dosis": row["dosis"],
                    "frekuensi": row["frekuensi"],
                    "jumlah": row["jumlah"],
                    "aturan_pakai": row["aturan_pakai"],
                })

        screening_scope = ""
        screening_parameters = ()
        if app.config["REMOTE_MODE"] and g.get("user_role") == "doctor":
            screening_scope = """ AND EXISTS (
                SELECT 1 FROM tenaga_kesehatan n
                WHERE n.id_nakes=skrining_demo.id_petugas AND n.nama=?
            )"""
            screening_parameters = (g.auth_claims["app_metadata"]["doctor_name"],)
        elif app.config["REMOTE_MODE"] and g.get("user_role") == "nutritionist":
            screening_scope = """ AND EXISTS (
                SELECT 1 FROM kunjungan k
                JOIN pasien p ON p.id=k.pasien_id
                WHERE p.no_rm=skrining_demo.no_rm
                  AND k.kode_poli='GZI'
            )"""
        screenings = con.execute(
            """SELECT tgl_ukur, sistolik, diastolik, suhu, berat_kg, tinggi_cm, merokok
               FROM skrining_demo
               WHERE no_rm=?""" + screening_scope + """
               ORDER BY tgl_ukur DESC""",
            (patient["no_rm"], *screening_parameters),
        ).fetchall()
        con.close()
        return render_template(
            "riwayat_pasien.html",
            pasien=patient,
            visits=list(visit_by_id.values()),
            screenings=screenings,
            can_view_billing=(
                not app.config["REMOTE_MODE"]
                or g.get("user_role") in {"clinic_staff", "nutritionist"}
            ),
            can_edit_visits=(
                not app.config["REMOTE_MODE"]
                or g.get("user_role") == "clinic_staff"
            ),
        )

    @app.route("/kunjungan/<int:kunjungan_id>/edit", methods=["GET", "POST"])
    def edit_kunjungan(kunjungan_id):
        require_exact_remote_role("clinic_staff")
        con = open_db()
        visit = con.execute(
            """SELECT k.id, k.pasien_id, k.kode_poli, k.tanggal, k.keluhan,
                      k.id_nakes, k.nomor_antrean, k.status, p.nama, p.no_rm
               FROM kunjungan k
               JOIN pasien p ON p.id=k.pasien_id
               WHERE k.id=?""",
            (kunjungan_id,),
        ).fetchone()
        if not visit:
            con.close()
            abort(404)

        poli_rows = con.execute(
            "SELECT kode_poli, nama_poli FROM poli ORDER BY nama_poli"
        ).fetchall()
        doctors = con.execute(
            """SELECT DISTINCT n.id_nakes, n.nama, n.profesi, n.no_str,
                              n.kode_dokter
               FROM tenaga_kesehatan n
               JOIN jadwal_praktik j ON j.id_nakes=n.id_nakes
               WHERE n.profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
               ORDER BY n.nama"""
        ).fetchall()
        error = None
        if request.method == "POST":
            form_data = {
                "tanggal": request.form.get("tanggal", "").strip(),
                "kode_poli": request.form.get("kode_poli", "").strip(),
                "id_nakes": request.form.get("id_nakes", "").strip(),
                "keluhan": request.form.get("keluhan", "").strip(),
            }
            try:
                visit_date = date.fromisoformat(form_data["tanggal"])
                doctor_id = int(form_data["id_nakes"])
            except (TypeError, ValueError):
                error = "Tanggal kunjungan dan dokter wajib dipilih dengan benar."
            poli_codes = {row["kode_poli"] for row in poli_rows}
            if not error and form_data["kode_poli"] not in poli_codes:
                error = "Poli tidak ditemukan."
            if not error and not form_data["keluhan"]:
                error = "Keluhan utama wajib diisi."
            if not error and form_data["kode_poli"] != visit["kode_poli"]:
                related_clinical_data = con.execute(
                    """SELECT
                         (SELECT COUNT(*) FROM pemeriksaan WHERE kunjungan_id=?) +
                         (SELECT COUNT(*) FROM diagnosis WHERE kunjungan_id=?) +
                         (SELECT COUNT(*) FROM resep WHERE kunjungan_id=?) AS jumlah""",
                    (kunjungan_id, kunjungan_id, kunjungan_id),
                ).fetchone()["jumlah"]
                if related_clinical_data:
                    error = (
                        "Poli tidak dapat diubah setelah catatan klinis atau resep dibuat. "
                        "Tanggal, dokter, dan keluhan tetap dapat dikoreksi."
                    )
            doctor = None
            if not error:
                days = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
                doctor = con.execute(
                    """SELECT n.id_nakes, n.nama, n.no_str, n.kode_dokter,
                              j.id_jadwal, j.kuota_pasien
                       FROM tenaga_kesehatan n
                       JOIN jadwal_praktik j ON j.id_nakes=n.id_nakes
                       WHERE n.id_nakes=? AND n.profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
                         AND j.kode_poli=? AND j.hari=? AND j.status='Aktif'""",
                    (doctor_id, form_data["kode_poli"], days[visit_date.weekday()]),
                ).fetchone()
                if doctor:
                    override = con.execute(
                        """SELECT jenis FROM jadwal_perubahan
                           WHERE id_jadwal=? AND tanggal=?""",
                        (doctor["id_jadwal"], visit_date.isoformat()),
                    ).fetchone()
                    if override and override["jenis"] == "Libur":
                        doctor = None
                if not doctor:
                    error = "Dokter tidak memiliki jadwal pada poli dan tanggal tersebut."
            if not error:
                used = con.execute(
                    """SELECT COUNT(*) AS jumlah FROM kunjungan
                       WHERE tanggal=? AND id_nakes=? AND id_jadwal=? AND id<>?""",
                    (
                        visit_date.isoformat(),
                        doctor["id_nakes"],
                        doctor["id_jadwal"],
                        kunjungan_id,
                    ),
                ).fetchone()["jumlah"]
                if used >= (doctor["kuota_pasien"] or 40):
                    error = "Kuota penuh untuk jadwal dokter pada tanggal tersebut."
            if not error:
                old_values = "|".join(
                    str(visit[field] or "")
                    for field in ("tanggal", "kode_poli", "keluhan", "id_nakes")
                )
                new_values = "|".join((
                    visit_date.isoformat(),
                    form_data["kode_poli"],
                    form_data["keluhan"],
                    str(doctor["id_nakes"]),
                ))
                try:
                    if app.config["REMOTE_MODE"]:
                        con.execute(
                            "SELECT latihan.edit_kunjungan(?, ?, ?, ?, ?)",
                            (
                                kunjungan_id,
                                visit_date,
                                form_data["kode_poli"],
                                form_data["keluhan"],
                                doctor["id_nakes"],
                            ),
                        )
                        queue_number = con.execute(
                            "SELECT nomor_antrean FROM kunjungan WHERE id=?",
                            (kunjungan_id,),
                        ).fetchone()["nomor_antrean"]
                    else:
                        if (
                            visit["tanggal"] != visit_date.isoformat()
                            or visit["kode_poli"] != form_data["kode_poli"]
                        ):
                            queue_number = next_queue_number(
                                con, visit_date, form_data["kode_poli"]
                            )
                        else:
                            queue_number = visit["nomor_antrean"]
                        con.execute(
                            """UPDATE kunjungan
                               SET tanggal=?, kode_poli=?, keluhan=?,
                               doctor_name=?, id_nakes=?, id_jadwal=?, nomor_antrean=?
                               WHERE id=?""",
                            (
                                visit_date.isoformat(),
                                form_data["kode_poli"],
                                form_data["keluhan"],
                                doctor["nama"],
                                doctor["id_nakes"],
                                doctor["id_jadwal"],
                                queue_number,
                                kunjungan_id,
                            ),
                        )
                        con.execute(
                            """UPDATE fhir_mentah
                               SET isi=json_set(isi, '$.period.start', ?)
                               WHERE json_extract(isi, '$.resourceType')='Encounter'
                                 AND json_extract(isi, '$.id')=?""",
                            (visit_date.isoformat(), f"E-{kunjungan_id:04d}"),
                        )
                        con.execute(
                            """INSERT INTO audit_log
                               (pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu)
                               VALUES ('aplikasi', 'UPDATE', 'kunjungan', ?, ?, datetime('now'))""",
                            (old_values, new_values),
                        )
                    con.commit()
                    con.close()
                    flash(
                        f"Data kunjungan berhasil diperbarui. Nomor antrean baru: "
                        f"{form_data['kode_poli']}-{queue_number:03d}.",
                        "success",
                    )
                    return redirect(url_for(
                        "riwayat_pasien", pasien_id=visit["pasien_id"]
                    ))
                except Exception as exc:
                    con.rollback()
                    error = f"Kunjungan tidak dapat diperbarui: {exc}"
        else:
            form_data = {
                "tanggal": str(visit["tanggal"]),
                "kode_poli": visit["kode_poli"],
                "id_nakes": str(visit["id_nakes"] or ""),
                "keluhan": visit["keluhan"] or "",
            }
        con.close()
        return render_template(
            "kunjungan_edit.html",
            visit=visit,
            form_data=form_data,
            poli=poli_rows,
            doctors=doctors,
            error=error,
        )

    @app.route("/kunjungan/<int:kunjungan_id>/hapus", methods=["POST"])
    def hapus_kunjungan(kunjungan_id):
        require_remote_role("clinic_staff")
        con = open_db()
        visit = con.execute(
            "SELECT id, pasien_id, tanggal FROM kunjungan WHERE id=?",
            (kunjungan_id,),
        ).fetchone()
        if not visit:
            con.close()
            abort(404)

        try:
            if app.config["REMOTE_MODE"]:
                deleted = con.execute(
                    "SELECT latihan.hard_delete_visit(?::bigint) AS deleted",
                    (kunjungan_id,),
                ).fetchone()["deleted"]
            else:
                audit_actor = (
                    g.get("auth_claims", {}).get("sub")
                    or session.get("display_name")
                    or "aplikasi"
                )
                con.execute(
                    """INSERT INTO audit_log
                       (pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu)
                       VALUES (?, 'DELETE', 'kunjungan', ?, NULL, ?)""",
                    (
                        audit_actor,
                        str(kunjungan_id),
                        datetime.now().astimezone().isoformat(timespec="seconds"),
                    ),
                )
                prescription_ids = "SELECT id FROM resep WHERE kunjungan_id=?"
                con.execute(
                    f"DELETE FROM tagihan WHERE resep_id IN ({prescription_ids})",
                    (kunjungan_id,),
                )
                con.execute(
                    f"DELETE FROM detail_resep WHERE resep_id IN ({prescription_ids})",
                    (kunjungan_id,),
                )
                con.execute(
                    "DELETE FROM resep WHERE kunjungan_id=?",
                    (kunjungan_id,),
                )
                con.execute(
                    "DELETE FROM pemeriksaan WHERE kunjungan_id=?",
                    (kunjungan_id,),
                )
                con.execute(
                    "DELETE FROM diagnosis WHERE kunjungan_id=?",
                    (kunjungan_id,),
                )
                con.execute(
                    "DELETE FROM pemeriksaan_observation WHERE kunjungan_id=?",
                    (kunjungan_id,),
                )
                encounter_reference = f"Encounter/E-{kunjungan_id:04d}"
                encounter_id = f"E-{kunjungan_id:04d}"
                con.execute(
                    """DELETE FROM fhir_mentah
                       WHERE json_extract(isi, '$.encounter.reference')=?
                         OR (
                           json_extract(isi, '$.resourceType')='Encounter'
                           AND json_extract(isi, '$.id')=?
                         )""",
                    (encounter_reference, encounter_id),
                )
                deleted = con.execute(
                    "DELETE FROM kunjungan WHERE id=?",
                    (kunjungan_id,),
                ).rowcount == 1

            if not deleted:
                con.rollback()
                flash("Kunjungan tidak ditemukan atau tidak dapat dihapus.", "error")
            else:
                con.commit()
                flash(
                    "Kunjungan beserta catatan klinis, resep, dan tagihan terkait berhasil dihapus. "
                    "Riwayat skrining pasien tetap tersimpan. Stok obat tidak dikembalikan; "
                    "jejak audit dipertahankan.",
                    "success",
                )
        except Exception as exc:
            con.rollback()
            flash(f"Kunjungan tidak dapat dihapus: {exc}", "error")
        finally:
            con.close()
        return redirect(url_for("riwayat_pasien", pasien_id=visit["pasien_id"]))

    @app.route("/pasien/<int:pasien_id>/edit", methods=["GET", "POST"])
    def edit_pasien(pasien_id):
        require_remote_role("clinic_staff")
        con = open_db()
        patient = con.execute(
            "SELECT * FROM pasien WHERE id=?", (pasien_id,)
        ).fetchone()
        if not patient:
            con.close()
            abort(404)

        error = None
        if request.method == "POST":
            data = patient_form_values(request.form)
            data["no_rm"] = patient["no_rm"]
            error = validate_patient_form(data, con, pasien_id)
            if not error:
                try:
                    con.execute(
                        """UPDATE pasien
                           SET nik=?, nama=?, tempat_lahir=?, tanggal_lahir=?,
                               jenis_kelamin=?, cara_bayar=?, no_bpjs=?, alamat=?,
                               no_telepon=?
                           WHERE id=?""",
                        (
                            data["nik"], data["nama"],
                            data["tempat_lahir"], data["tanggal_lahir"],
                            data["jenis_kelamin"],
                            data["cara_bayar"], data["bpjs"] or None,
                            data["alamat"], data["no_telepon"], pasien_id,
                        ),
                    )
                    con.commit()
                    con.close()
                    flash("Data pasien berhasil diperbarui.", "success")
                    return redirect(url_for("pasien"))
                except Exception as exc:
                    con.rollback()
                    error = f"Data tidak dapat diperbarui: {exc}"
            form_data = data
        else:
            form_data = dict(patient)
            form_data["bpjs"] = form_data.pop("no_bpjs", "") or ""

        con.close()
        return render_template(
            "pasien_edit.html",
            pasien_id=pasien_id,
            form_data=form_data,
            error=error,
            submit_label="Simpan perubahan",
            cancel_url=url_for("pasien"),
        )

    @app.route("/pasien/<int:pasien_id>/hapus", methods=["POST"])
    def hapus_pasien(pasien_id):
        require_remote_role("clinic_staff")
        con = open_db()
        try:
            patient = con.execute(
                "SELECT id, no_rm FROM pasien WHERE id=?", (pasien_id,)
            ).fetchone()
            if not patient:
                abort(404)
            if app.config["REMOTE_MODE"]:
                deleted = con.execute(
                    "SELECT latihan.hard_delete_patient(?::bigint) AS deleted",
                    (pasien_id,),
                ).fetchone()["deleted"]
            else:
                visit_ids = "SELECT id FROM kunjungan WHERE pasien_id=?"
                prescription_ids = (
                    "SELECT id FROM resep WHERE kunjungan_id IN "
                    f"({visit_ids})"
                )
                visit_parameters = (pasien_id,)
                audit_actor = (
                    g.get("auth_claims", {}).get("sub")
                    or session.get("display_name")
                    or "aplikasi"
                )
                con.execute(
                    """INSERT INTO audit_log
                       (pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu)
                       VALUES (?, 'DELETE', 'pasien', ?, NULL, ?)""",
                    (
                        audit_actor,
                        str(pasien_id),
                        datetime.now().astimezone().isoformat(timespec="seconds"),
                    ),
                )
                cleanup_steps = (
                    (
                        f"DELETE FROM tagihan WHERE resep_id IN ({prescription_ids})",
                        visit_parameters,
                    ),
                    (
                        f"DELETE FROM detail_resep WHERE resep_id IN ({prescription_ids})",
                        visit_parameters,
                    ),
                    (
                        f"DELETE FROM resep WHERE kunjungan_id IN ({visit_ids})",
                        visit_parameters,
                    ),
                    (
                        f"DELETE FROM pemeriksaan WHERE kunjungan_id IN ({visit_ids})",
                        visit_parameters,
                    ),
                    (
                        f"DELETE FROM diagnosis WHERE kunjungan_id IN ({visit_ids})",
                        visit_parameters,
                    ),
                    (
                        "DELETE FROM pemeriksaan_observation "
                        f"WHERE kunjungan_id IN ({visit_ids})",
                        visit_parameters,
                    ),
                    (
                        """DELETE FROM fhir_mentah
                       WHERE (
                           json_extract(isi, '$.resourceType')='Patient'
                           AND json_extract(isi, '$.id')=?
                       )
                       OR json_extract(isi, '$.subject.reference')=?
                       OR json_extract(isi, '$.patient.reference')=?
                       OR json_extract(isi, '$.encounter.reference') IN (
                           SELECT 'Encounter/E-' || printf('%04d', id)
                           FROM kunjungan WHERE pasien_id=?
                       )
                       OR (
                           json_extract(isi, '$.resourceType')='Encounter'
                           AND json_extract(isi, '$.id') IN (
                               SELECT 'E-' || printf('%04d', id)
                               FROM kunjungan WHERE pasien_id=?
                           )
                       )""",
                        (
                            str(pasien_id),
                            f"Patient/{pasien_id}",
                            f"Patient/{pasien_id}",
                            pasien_id,
                            pasien_id,
                        ),
                    ),
                    (
                        "DELETE FROM skrining_demo WHERE no_rm=?",
                        (patient["no_rm"],),
                    ),
                    (
                        f"DELETE FROM kunjungan WHERE id IN ({visit_ids})",
                        visit_parameters,
                    ),
                )
                for query, parameters in cleanup_steps:
                    con.execute(query, parameters)
                delete_result = con.execute(
                    "DELETE FROM pasien WHERE id=?", (pasien_id,)
                )
                deleted = delete_result.rowcount == 1

            if deleted:
                con.commit()
                flash(
                    "Pasien dan seluruh riwayat klinis, resep, serta tagihan berhasil "
                    "dihapus permanen. Stok obat tidak dikembalikan; jejak audit tetap disimpan.",
                    "success",
                )
            else:
                con.rollback()
                flash(
                    "Penghapusan permanen pasien gagal. Tidak ada perubahan yang disimpan.",
                    "error",
                )
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()
        return redirect(url_for("pasien"))

    @app.route("/api/pasien/cari", methods=["GET"])
    def cari_pasien():
        require_exact_remote_role("clinic_staff")
        query = request.args.get("q", "").strip()
        if len(query) < 2:
            return jsonify(results=[])
        try:
            con = open_db(autocommit=True)
            try:
                operator = "ILIKE" if app.config["REMOTE_MODE"] else "LIKE"
                rows = con.execute(
                    f"""SELECT id, no_rm, nik, nama
                        FROM pasien
                        WHERE no_rm {operator} ? OR nik {operator} ? OR nama {operator} ?
                        ORDER BY nama
                        LIMIT 10""",
                    (f"%{query}%", f"%{query}%", f"%{query}%"),
                ).fetchall()
                results = [dict(row) for row in rows]
            finally:
                con.close()
            return jsonify(results=results)
        except Exception:
            app.logger.exception("Pencarian pasien gagal")
            return jsonify(error="Pencarian pasien tidak dapat dilakukan."), 503

    @app.route("/kunjungan", methods=["GET", "POST"])
    def kunjungan():
        require_exact_remote_role("clinic_staff")
        error = None
        try:
            con = open_db()
        except Exception:
            app.logger.exception("Gagal membuka database pendaftaran")
            return render_template(
                "kunjungan.html",
                pasien=[],
                rows=[],
                error="Pendaftaran tidak dapat dibuka karena koneksi database. Periksa migrasi dan kredensial Supabase.",
                poli=[],
                doctors=[],
                selected_poli="",
                selected_tanggal=date.today().isoformat(),
            ), 503
        poli_rows = con.execute(
            "SELECT kode_poli, nama_poli FROM poli ORDER BY nama_poli"
        ).fetchall()
        poli_codes = {row["kode_poli"] for row in poli_rows}
        selected_poli = request.values.get("kode_poli", "").strip()
        if selected_poli not in poli_codes:
            selected_poli = poli_rows[0]["kode_poli"] if poli_rows else ""
        selected_tanggal = request.values.get("tanggal", date.today().isoformat())
        try:
            selected_date = date.fromisoformat(selected_tanggal)
        except ValueError:
            selected_date = date.today()
            selected_tanggal = selected_date.isoformat()
            if request.method == "POST":
                error = "Tanggal kunjungan tidak valid."

        def available_doctors(kode_poli, visit_date):
            days = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
            schedule_rows = con.execute(
                """SELECT n.id_nakes, n.nama, n.profesi, n.no_str,
                          n.kode_dokter, j.id_jadwal, j.jam_mulai,
                          j.jam_selesai, j.kuota_pasien,
                          jp_override.jenis AS override_jenis,
                          jp_override.jam_mulai AS override_jam_mulai,
                          jp_override.jam_selesai AS override_jam_selesai,
                          COALESCE(visit_usage.jumlah, 0) AS terpakai
                   FROM tenaga_kesehatan n
                   JOIN jadwal_praktik j ON j.id_nakes=n.id_nakes
                   LEFT JOIN (
                       SELECT id_jadwal, MIN(id) AS id
                       FROM jadwal_perubahan
                       WHERE tanggal=?
                       GROUP BY id_jadwal
                   ) first_override ON first_override.id_jadwal=j.id_jadwal
                   LEFT JOIN jadwal_perubahan jp_override
                       ON jp_override.id=first_override.id
                   LEFT JOIN (
                       SELECT id_nakes, id_jadwal, COUNT(*) AS jumlah
                       FROM kunjungan
                       WHERE tanggal=?
                       GROUP BY id_nakes, id_jadwal
                   ) visit_usage
                       ON visit_usage.id_nakes=j.id_nakes
                      AND visit_usage.id_jadwal=j.id_jadwal
                   WHERE n.profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
                     AND j.kode_poli=? AND j.hari=? AND j.status='Aktif'
                   ORDER BY n.nama, j.jam_mulai, j.id_jadwal""",
                (
                    visit_date.isoformat(),
                    visit_date.isoformat(),
                    kode_poli,
                    days[visit_date.weekday()],
                ),
            ).fetchall()
            candidates = []
            for row in schedule_rows:
                if row["override_jenis"] == "Libur":
                    continue
                used = row["terpakai"]
                quota = row["kuota_pasien"] or 40
                if used >= quota:
                    continue

                def format_time(value):
                    return (
                        value.strftime("%H:%M")
                        if hasattr(value, "strftime")
                        else str(value)[:5]
                    )

                jam_mulai = (
                    row["override_jam_mulai"]
                    if row["override_jam_mulai"]
                    else row["jam_mulai"]
                )
                jam_selesai = (
                    row["override_jam_selesai"]
                    if row["override_jam_selesai"]
                    else row["jam_selesai"]
                )
                candidates.append({
                    "id_nakes": row["id_nakes"],
                    "nama": row["nama"],
                    "profesi": row["profesi"],
                    "no_str": row["no_str"],
                    "kode_dokter": row["kode_dokter"],
                    "id_jadwal": row["id_jadwal"],
                    "kuota": quota,
                    "terpakai": used,
                    "sisa_kuota": quota - used,
                    "jam_praktik": (
                        f"{format_time(jam_mulai)}-{format_time(jam_selesai)}"
                    ),
                })
            return candidates

        def select_doctor(candidates):
            return min(
                candidates,
                key=lambda item: (
                    item["terpakai"] / item["kuota"],
                    item["jam_praktik"],
                    item["nama"].casefold(),
                    item["id_jadwal"],
                ),
                default=None,
            )

        show_patient_dialog = False
        if request.method == "POST" and request.form.get("action") == "create_patient":
            data = patient_form_values(request.form)
            error = validate_patient_form(
                data, con, require_contact_fields=True
            )
            show_patient_dialog = True
            if not error:
                try:
                    patient_id, no_rm = create_patient_record(data, con)
                    con.commit()
                    con.close()
                    flash(f"Pasien berhasil disimpan. No. RM: {no_rm}", "success")
                    return redirect(url_for(
                        "kunjungan", kode_poli=selected_poli,
                        tanggal=selected_tanggal, pasien_id=patient_id,
                    ))
                except Exception:
                    con.rollback()
                    app.logger.exception("Gagal menyimpan pasien dari pendaftaran")
                    duplicate = con.execute(
                        "SELECT 1 FROM pasien WHERE nik=?", (data["nik"],)
                    ).fetchone()
                    error = (
                        "NIK sudah terdaftar." if duplicate else
                        "Pasien tidak dapat disimpan. Periksa koneksi database, No. RM, atau akses akun."
                    )
        elif request.method == "POST":
            try:
                pasien_id = int(request.form["pasien_id"])
                tanggal = date.fromisoformat(request.form["tanggal"])
                selected_tanggal = tanggal.isoformat()
                selected_poli = request.form["kode_poli"].strip()
                keluhan = request.form["keluhan"].strip()
                if pasien_id < 1:
                    error = "Pilih pasien yang valid."
                elif selected_poli not in poli_codes:
                    error = "Poli tidak ditemukan."
                elif not con.execute(
                    "SELECT 1 FROM pasien WHERE id=?", (pasien_id,)
                ).fetchone():
                    error = "Pasien tidak ditemukan."
                elif not keluhan:
                    error = "Keluhan utama wajib diisi."
                else:
                    queue_number = next_queue_number(con, tanggal, selected_poli)
                    duplicate_visit = con.execute(
                        """SELECT 1 FROM kunjungan
                           WHERE pasien_id=? AND kode_poli=? AND tanggal=?
                           LIMIT 1""",
                        (pasien_id, selected_poli, tanggal.isoformat()),
                    ).fetchone()
                    if duplicate_visit:
                        error = "Pasien sudah terdaftar pada poli ini untuk tanggal tersebut."
                    else:
                        candidates = available_doctors(selected_poli, tanggal)
                        doctor = select_doctor(candidates)
                        if not doctor:
                            error = (
                                "Kuota penuh atau tidak ada dokter yang memiliki "
                                "jadwal tersedia pada poli dan tanggal tersebut."
                            )
                        else:
                            cursor = con.execute(
                                """INSERT INTO kunjungan
                                (pasien_id, kode_poli, tanggal, keluhan, doctor_name,
                                 id_nakes, id_jadwal, nomor_antrean)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                RETURNING id""",
                                (
                                    pasien_id, selected_poli, tanggal.isoformat(), keluhan,
                                    doctor["nama"], doctor["id_nakes"],
                                    doctor["id_jadwal"], queue_number,
                                ),
                            )
                            visit_id = cursor.fetchone()["id"]
                            store_fhir_resource(con, "Encounter", {
                                "resourceType": "Encounter",
                                "id": f"E-{visit_id:04d}",
                                "status": "planned",
                                "class": {"code": "AMB", "display": "ambulatory"},
                                "subject": {"reference": f"Patient/{pasien_id}"},
                                "period": {"start": tanggal.isoformat()},
                                "participant": [{
                                    "individual": {
                                        "reference": f"Practitioner/{doctor['id_nakes']}"
                                    }
                                }],
                            })
                            con.commit()
                            flash(
                                f"Pendaftaran berhasil dengan dokter {doctor['nama']}. "
                                f"Nomor antrean: {selected_poli}-{queue_number:03d}.",
                                "success",
                            )
                            con.close()
                            return redirect(url_for(
                                "kunjungan", kode_poli=selected_poli,
                                tanggal=selected_tanggal,
                            ))
            except (KeyError, TypeError, ValueError):
                error = "Data kunjungan tidak valid."
            except Exception as exc:
                con.rollback()
                app.logger.exception("Gagal menyimpan pendaftaran kunjungan")
                con.close()
                flash(
                    "Pendaftaran kunjungan tidak dapat disimpan. "
                    "Periksa jadwal dokter, kuota, dan koneksi database.",
                    "error",
                )
                return redirect(url_for(
                    "kunjungan",
                    kode_poli=request.form.get("kode_poli", ""),
                    tanggal=request.form.get("tanggal", date.today().isoformat()),
                ))
        selected_patient_id = request.values.get("pasien_id", type=int)
        selected_patient = (
            con.execute(
                "SELECT id, no_rm, nik, nama FROM pasien WHERE id=?",
                (selected_patient_id,),
            ).fetchone()
            if selected_patient_id else None
        )
        doctors = available_doctors(selected_poli, selected_date) if selected_poli else []
        selected_doctor = select_doctor(doctors)
        kunjungan_rows = con.execute(
            """SELECT k.id, k.kode_poli, k.nomor_antrean, k.tanggal, k.status,
                      p.no_rm, p.nama, pl.nama_poli
            FROM kunjungan k JOIN pasien p ON p.id=k.pasien_id
            LEFT JOIN poli pl ON pl.kode_poli=k.kode_poli
            ORDER BY k.id DESC"""
        ).fetchall()
        con.close()
        return render_template(
            "kunjungan.html", rows=kunjungan_rows, error=error,
            poli=poli_rows, doctor=selected_doctor, selected_patient=selected_patient,
            patient_form_data=request.form if show_patient_dialog else {},
            show_patient_dialog=show_patient_dialog,
            pasien_id=selected_patient_id,
            poli_codes=poli_codes,
            doctors=doctors,
            selected_poli=selected_poli,
            selected_tanggal=selected_tanggal,
        )

    @app.route("/kunjungan/<int:kunjungan_id>/status", methods=["POST"])
    def ubah_status_kunjungan(kunjungan_id):
        require_remote_role("doctor", "nutritionist", "nurse")
        role = g.get("user_role")
        action = request.form.get("action", "")
        if action not in {"start_initial_exam", "start_exam"}:
            abort(400)
        if app.config["REMOTE_MODE"]:
            if action == "start_initial_exam" and role != "nurse":
                abort(403)
            if action == "start_exam" and role not in {"doctor", "nutritionist"}:
                abort(403)

        visit_scope = ""
        visit_scope_parameters = ()
        if app.config["REMOTE_MODE"] and role == "doctor":
            visit_scope = " AND doctor_name=?"
            visit_scope_parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        elif app.config["REMOTE_MODE"] and role == "nutritionist":
            visit_scope = " AND kode_poli='GZI'"

        con = open_db()
        try:
            visit = con.execute(
                "SELECT id, status FROM kunjungan WHERE id=?" + visit_scope,
                (kunjungan_id, *visit_scope_parameters),
            ).fetchone()
            if not visit:
                abort(404)

            if action == "start_initial_exam":
                allowed_statuses = {"planned", "antre"}
                next_status = "initial_exam"
            elif app.config["REMOTE_MODE"] and role == "doctor":
                allowed_statuses = {"waiting_doctor", "menunggu dokter"}
                next_status = "in_progress"
            else:
                allowed_statuses = {"planned", "antre", "waiting_doctor"}
                next_status = "in_progress"

            current_status = str(visit["status"] or "").strip().casefold()
            if current_status == next_status:
                pass
            elif action == "start_exam" and current_status in {
                "in_progress", "sedang diperiksa",
            }:
                pass
            elif (
                app.config["REMOTE_MODE"]
                and role == "doctor"
                and current_status in {"planned", "antre", "menunggu", "initial_exam"}
            ):
                flash(
                    "Perawat harus menyimpan triase terlebih dahulu sebelum "
                    "Dokter dapat memulai pemeriksaan.",
                    "error",
                )
                return redirect(url_for("dashboard"))
            elif current_status not in allowed_statuses | {"menunggu"}:
                flash("Status kunjungan tidak dapat berpindah ke tahap tersebut.", "error")
                return redirect(url_for("dashboard"))
            else:
                updated = con.execute(
                    "UPDATE kunjungan SET status=? WHERE id=? AND status=?",
                    (next_status, kunjungan_id, visit["status"]),
                )
                if updated.rowcount != 1:
                    con.rollback()
                    flash("Status kunjungan berubah. Muat ulang antrean.", "error")
                    return redirect(url_for("dashboard"))
                con.commit()
        finally:
            con.close()
        return redirect(url_for(
            "pemeriksaan",
            kunjungan_id=kunjungan_id,
            **({"open_exam": "1"} if role == "doctor" and action == "start_exam" else {}),
        ))

    @app.route("/pemeriksaan", methods=["GET", "POST"])
    def pemeriksaan():
        require_remote_role("doctor", "nutritionist", "nurse")
        role = g.get("user_role")
        assigned_nakes_id = """COALESCE(k.id_nakes, (
            SELECT n.id_nakes FROM tenaga_kesehatan n
            WHERE n.nama=k.doctor_name LIMIT 1
        ))"""
        visit_scope = ""
        visit_scope_parameters = ()
        if app.config["REMOTE_MODE"] and role == "doctor":
            visit_scope = " AND k.doctor_name=?"
            visit_scope_parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        elif app.config["REMOTE_MODE"] and role == "nutritionist":
            visit_scope = " AND k.kode_poli='GZI'"

        error = None
        selected_visit_id = request.values.get("kunjungan_id", type=int)
        con = open_db()
        if request.method == "POST":
            systolic = request.form.get("tekanan_sistolik", "").strip()
            diastolic = request.form.get("tekanan_diastolik", "").strip()
            temperature = request.form.get("suhu", "").strip()
            weight = request.form.get("berat", "").strip()
            height = request.form.get("tinggi", "").strip()
            smoking = request.form.get("merokok", "")
            subjective = request.form.get("subjektif", "").strip()
            physical_exam = request.form.get("objektif_fisik", "").strip()
            assessment = request.form.get("assessment", "").strip()
            plan = request.form.get("plan", "").strip()
            action_taken = request.form.get("tindakan", "").strip()
            dental_action_code = request.form.get("kode_tindakan", "").strip()
            if dental_action_code:
                dental_action_names = dict(DENTAL_ACTIONS)
                action_taken = dental_action_names.get(
                    dental_action_code,
                    action_taken,
                )
            code = request.form.get("kode_icd", "").strip().upper()
            diagnosis_name = request.form.get("nama_diagnosis", "").strip()
            is_nurse = role == "nurse"
            is_remote_doctor = app.config["REMOTE_MODE"] and role == "doctor"
            health_history = (
                patient_health_history_values(request.form) if is_nurse else None
            )
            error = None
            try:
                lab_test_ids = list(dict.fromkeys(
                    int(value) for value in request.form.getlist("lab_test_ids")
                ))
            except (TypeError, ValueError):
                lab_test_ids = []
                error = "Pilihan pemeriksaan laboratorium tidak valid."
            if (
                app.config["REMOTE_MODE"]
                and role != "doctor"
                and request.form.getlist("lab_test_ids")
            ):
                abort(403)

            if not is_remote_doctor:
                error = validate_soap(systolic)
                if not error:
                    error = validate_range(diastolic, 30, 200, "Tekanan darah diastolik")
                if not error:
                    error = validate_range(temperature, 30, 45, "Suhu tubuh")
                if not error:
                    error = validate_range(weight, 1, 500, "Berat badan")
                if not error:
                    error = validate_range(height, 1, 300, "Tinggi badan")
                if not error and smoking not in {"0", "1"}:
                    error = "Status merokok wajib dipilih."
            required_notes = (
                {
                    "Assessment / hasil": assessment,
                    "Plan": plan,
                }
                if is_remote_doctor
                else {
                    "Subjektif": subjective,
                    "Hasil pemeriksaan fisik": physical_exam,
                    **({} if is_nurse else {
                        "Assessment": assessment,
                        "Plan": plan,
                    }),
                }
            )
            if not error:
                missing_notes = [name for name, value in required_notes.items() if not value]
                if missing_notes:
                    error = "Lengkapi catatan SOAP: " + ", ".join(missing_notes) + "."
            if not error and is_nurse:
                error = validate_patient_health_history(health_history)

            try:
                kunjungan_id = int(request.form.get("kunjungan_id", ""))
                if kunjungan_id < 1:
                    raise ValueError
                selected_visit_id = kunjungan_id
            except (TypeError, ValueError):
                kunjungan_id = 0
                if not error:
                    error = "Pilih kunjungan pasien yang valid."

            if not error:
                visit = con.execute(
                    f"""SELECT {assigned_nakes_id} AS id_nakes,
                              TRIM(k.kode_poli) AS kode_poli,
                              k.status, k.doctor_name,
                              p.id AS pasien_id, p.no_rm,
                              p.allergy_type, p.allergy_details,
                              p.disease_history_status, p.disease_history_name,
                              p.disease_history_details,
                              pm.subjektif AS triage_subjektif,
                              pm.objektif AS triage_objektif
                       FROM kunjungan k JOIN pasien p ON p.id=k.pasien_id
                       LEFT JOIN pemeriksaan pm ON pm.kunjungan_id=k.id
                       WHERE k.id=? AND {assigned_nakes_id} IS NOT NULL
                       {visit_scope}""",
                    (kunjungan_id, *visit_scope_parameters),
                ).fetchone()
                if not visit:
                    error = "Kunjungan tidak ditemukan atau belum memiliki dokter terjadwal."
                elif app.config["REMOTE_MODE"] and role == "nurse" and visit["status"] != "initial_exam":
                    error = "Mulai pemeriksaan awal dari dashboard perawat sebelum menyimpan."
                elif (
                    app.config["REMOTE_MODE"]
                    and role in {"doctor", "nutritionist"}
                    and str(visit["status"] or "").strip().casefold()
                    not in {"in_progress", "sedang diperiksa"}
                ):
                    error = "Mulai pemeriksaan dari antrean sebelum menyimpan catatan klinis."
                elif is_remote_doctor and not visit["triage_objektif"]:
                    error = "Lengkapi triase perawat sebelum mencatat diagnosis dan hasil dokter."

            if not error and not is_nurse:
                catalog = diagnosis_catalog_for_clinic(visit["kode_poli"])
                diagnosis_names = dict(catalog)
                if code not in diagnosis_names:
                    error = "Pilih kode diagnosis ICD-10 dari master yang sesuai dengan nama diagnosis."
                else:
                    diagnosis_name = diagnosis_names[code]

            requested_lab_tests = []
            if not error and lab_test_ids:
                placeholders = ", ".join("?" for _ in lab_test_ids)
                requested_lab_tests = con.execute(
                    f"""SELECT id, loinc_code, loinc_source, nama_pemeriksaan,
                               spesimen, metode, satuan, nilai_rujukan
                        FROM lab_test_catalog
                        WHERE aktif=TRUE AND id IN ({placeholders})
                        ORDER BY nama_pemeriksaan""",
                    lab_test_ids,
                ).fetchall()
                if len(requested_lab_tests) != len(lab_test_ids):
                    error = (
                        "Satu atau lebih pemeriksaan laboratorium tidak aktif "
                        "atau tidak ditemukan."
                    )
                else:
                    for test in requested_lab_tests:
                        pending_order = con.execute(
                            """SELECT 1 FROM lab_orders
                               WHERE kunjungan_id=? AND test_id=?
                                 AND status<>'selesai'""",
                            (kunjungan_id, test["id"]),
                        ).fetchone()
                        if pending_order:
                            error = (
                                f"{test['nama_pemeriksaan']} masih memiliki "
                                "permintaan yang belum selesai."
                            )
                            break

            if not error and is_nurse:
                history_values = (
                    health_history["allergy_type"],
                    health_history["allergy_details"],
                    health_history["disease_history_status"],
                    health_history["disease_history_name"],
                    health_history["disease_history_details"],
                )
                if app.config["REMOTE_MODE"]:
                    con.execute(
                        """SELECT latihan.record_patient_health_history(
                               ?, ?, ?, ?, ?, ?)""",
                        (kunjungan_id, *history_values),
                    )
                else:
                    updated_patient = con.execute(
                        """UPDATE pasien
                           SET allergy_type=?, allergy_details=?,
                               disease_history_status=?, disease_history_name=?,
                               disease_history_details=?
                           WHERE id=?""",
                        (*history_values, visit["pasien_id"]),
                    )
                    if updated_patient.rowcount != 1:
                        error = "Riwayat kesehatan pasien tidak dapat disimpan."

            if not error:
                examination_date = date.today().isoformat()
                recorded_at = datetime.now().astimezone().isoformat(timespec="seconds")
                identity = g.get("auth_claims", {}).get("app_metadata", {})
                recorded_by = (
                    identity.get("doctor_name")
                    or session.get("display_name")
                    or session.get("doctor_name")
                    or visit["doctor_name"]
                    or ("Perawat" if is_nurse else "Tenaga Kesehatan")
                )
                if is_remote_doctor:
                    subjective = visit["triage_subjektif"] or ""
                    objective = visit["triage_objektif"]
                else:
                    objective = "; ".join([
                        f"Tekanan darah: {systolic}/{diastolic} mmHg",
                        f"Suhu: {temperature} °C",
                        f"Berat: {weight} kg",
                        f"Tinggi: {height} cm",
                        f"Merokok: {'Ya' if smoking == '1' else 'Tidak'}",
                        f"Pemeriksaan fisik: {physical_exam}",
                    ])
                con.execute(
                    """INSERT INTO pemeriksaan
                    (kunjungan_id, subjektif, objektif, assessment, plan, tanggal,
                     tindakan, dicatat_oleh, dicatat_pada)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (kunjungan_id) DO UPDATE SET
                      subjektif=excluded.subjektif,
                      objektif=excluded.objektif,
                      assessment=excluded.assessment,
                      plan=excluded.plan,
                      tanggal=excluded.tanggal,
                      tindakan=excluded.tindakan,
                      dicatat_oleh=excluded.dicatat_oleh,
                      dicatat_pada=excluded.dicatat_pada""",
                    (
                        kunjungan_id, subjective, objective,
                        assessment, plan, examination_date, action_taken,
                        recorded_by, recorded_at,
                    ),
                )
                if not is_remote_doctor:
                    con.execute(
                        """INSERT INTO skrining_demo
                        (no_rm, tgl_ukur, sistolik, diastolik, suhu, berat_kg,
                         tinggi_cm, merokok, id_petugas)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            visit["no_rm"], examination_date, int(systolic),
                            int(diastolic), float(temperature), float(weight),
                            int(height), bool(int(smoking)), visit["id_nakes"],
                        ),
                    )
                if not is_nurse:
                    existing_diagnosis = con.execute(
                        """SELECT id FROM diagnosis
                           WHERE kunjungan_id=? ORDER BY id LIMIT 1""",
                        (kunjungan_id,),
                    ).fetchone()
                    if existing_diagnosis:
                        con.execute(
                            """UPDATE diagnosis SET kode_icd=?, nama_diagnosis=?
                               WHERE id=?""",
                            (code, diagnosis_name, existing_diagnosis["id"]),
                        )
                    else:
                        con.execute(
                            """INSERT INTO diagnosis
                            (kunjungan_id, kode_icd, nama_diagnosis, jenis)
                            VALUES (?, ?, ?, 'primer')""",
                            (kunjungan_id, code, diagnosis_name),
                        )

                observations = () if is_remote_doctor else (
                    ("8480-6", "Tekanan darah sistolik", systolic, "mmHg"),
                    ("8462-4", "Tekanan darah diastolik", diastolic, "mmHg"),
                    ("8310-5", "Suhu tubuh", temperature, "Cel"),
                    ("29463-7", "Berat badan", weight, "kg"),
                    ("8302-2", "Tinggi badan", height, "cm"),
                )
                for loinc_code, name, value, unit in observations:
                    updated = con.execute(
                        """UPDATE pemeriksaan_observation
                           SET nama_pemeriksaan=?, nilai=?, satuan=?
                           WHERE kunjungan_id=? AND loinc_code=?""",
                        (name, value, unit, kunjungan_id, loinc_code),
                    )
                    if updated.rowcount == 0:
                        con.execute(
                            """INSERT INTO pemeriksaan_observation
                            (kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan)
                            VALUES (?, ?, ?, ?, ?)""",
                            (kunjungan_id, loinc_code, name, value, unit),
                        )
                    store_fhir_resource(con, "Observation", {
                        "resourceType": "Observation",
                        "status": "final",
                        "code": {"coding": [{
                            "system": "http://loinc.org",
                            "code": loinc_code,
                            "display": name,
                        }]},
                        "subject": {"reference": f"Patient/{visit['pasien_id']}"},
                        "encounter": {"reference": f"Encounter/E-{kunjungan_id:04d}"},
                        "effectiveDateTime": recorded_at,
                        "valueQuantity": {"value": float(value), "unit": unit},
                    })

                for test in requested_lab_tests:
                    order = con.execute(
                        """INSERT INTO lab_orders
                           (kunjungan_id, test_id, requested_by, status,
                            requested_at, unit, reference_range)
                           VALUES (?, ?, ?, 'menunggu', ?, ?, ?)
                           RETURNING id""",
                        (
                            kunjungan_id, test["id"], recorded_by, recorded_at,
                            test["satuan"], test["nilai_rujukan"],
                        ),
                    ).fetchone()
                    specimen = con.execute(
                        """INSERT INTO lab_specimen
                           (order_id, specimen_type, identifier)
                           VALUES (?, ?, ?)
                           RETURNING id""",
                        (
                            order["id"], test["spesimen"],
                            f"SP-{order['id']:08d}",
                        ),
                    ).fetchone()
                    store_fhir_resource(con, "ServiceRequest", {
                        "resourceType": "ServiceRequest",
                        "id": f"SR-{order['id']}",
                        "status": "active",
                        "intent": "order",
                        "code": {"coding": [{
                            "system": "http://loinc.org",
                            "code": test["loinc_code"],
                            "display": test["nama_pemeriksaan"],
                        }]},
                        "subject": {"reference": f"Patient/{visit['pasien_id']}"},
                        "encounter": {
                            "reference": f"Encounter/E-{kunjungan_id:04d}"
                        },
                        "specimen": [{
                            "reference": f"Specimen/SP-{specimen['id']}"
                        }],
                        "requester": {"display": recorded_by},
                        "authoredOn": recorded_at,
                    })

                next_status = (
                    "waiting_doctor" if is_nurse
                    else "awaiting_lab" if requested_lab_tests
                    else "finished"
                )
                con.execute(
                    "UPDATE kunjungan SET status=? WHERE id=?",
                    (next_status, kunjungan_id),
                )
                con.commit()
                if is_nurse:
                    flash("Pemeriksaan awal tersimpan. Kunjungan menunggu dokter.", "success")
                elif requested_lab_tests:
                    flash(
                        "Pemeriksaan dan permintaan laboratorium tersimpan. "
                        "Kunjungan menunggu hasil laboratorium.",
                        "success",
                    )
                else:
                    flash("Pemeriksaan SOAP, diagnosis, dan tindakan berhasil disimpan.", "success")

        if app.config["REMOTE_MODE"] and role == "nurse":
            candidate_statuses = ("initial_exam",)
        elif app.config["REMOTE_MODE"] and role == "doctor":
            candidate_statuses = (
                "waiting_doctor",
                "menunggu dokter", "in_progress", "sedang diperiksa",
            )
        elif app.config["REMOTE_MODE"] and role == "nutritionist":
            candidate_statuses = ("in_progress",)
        else:
            candidate_statuses = (
                "planned", "antre", "initial_exam", "waiting_doctor", "in_progress",
            )
        placeholders = ", ".join("?" for _ in candidate_statuses)
        kunjungan_rows = con.execute(
            f"""SELECT k.id, TRIM(k.kode_poli) AS kode_poli, k.status,
                       k.nomor_antrean, TRIM(pl.nama_poli) AS nama_poli,
                       p.no_rm, p.nama, pm.subjektif AS triage_subjektif,
                       pm.objektif AS triage_objektif, p.allergy_type,
                       p.allergy_details, p.disease_history_status,
                       p.disease_history_name, p.disease_history_details
            FROM kunjungan k JOIN pasien p ON p.id=k.pasien_id
            LEFT JOIN poli pl ON TRIM(pl.kode_poli)=TRIM(k.kode_poli)
            LEFT JOIN pemeriksaan pm ON pm.kunjungan_id=k.id
            WHERE LOWER(TRIM(k.status)) IN ({placeholders})
              AND (k.id_nakes IS NOT NULL OR EXISTS (
                  SELECT 1 FROM tenaga_kesehatan n WHERE n.nama=k.doctor_name
              ))
            {visit_scope}
            ORDER BY k.id DESC""",
            (*candidate_statuses, *visit_scope_parameters),
        ).fetchall()
        selected_visit = next(
            (visit for visit in kunjungan_rows if visit["id"] == selected_visit_id),
            kunjungan_rows[0] if kunjungan_rows else None,
        )
        if selected_visit:
            selected_visit = dict(selected_visit)
            selected_visit["triage_details"] = parse_triage_objective(
                selected_visit.get("triage_objektif")
            )
            selected_visit_id = selected_visit["id"]
        selected_visit_status = (
            str(selected_visit["status"] or "").strip().casefold()
            if selected_visit
            else None
        )
        selected_poli_name = (
            (selected_visit["nama_poli"] or selected_visit["kode_poli"])
            if selected_visit
            else "poli terpilih"
        )
        selected_catalog = diagnosis_catalog_for_clinic(
            selected_visit["kode_poli"] if selected_visit else None
        )
        selected_diagnosis_code = (
            request.form.get("kode_icd", "").strip().upper()
            if request.method == "POST"
            else ""
        )
        selected_diagnosis_name = dict(selected_catalog).get(
            selected_diagnosis_code, ""
        )
        diagnosis_options = selected_catalog
        if role == "nurse" and request.method == "POST":
            health_history_form_data = patient_health_history_values(request.form)
        elif role == "nurse" and selected_visit:
            health_history_form_data = dict(selected_visit)
        else:
            health_history_form_data = {}
        rows = con.execute(
            f"""SELECT pm.subjektif, pm.objektif, pm.assessment, pm.plan,
                       pm.tindakan, pm.dicatat_oleh, pm.dicatat_pada,
                       p.no_rm, p.nama
            FROM pemeriksaan pm JOIN kunjungan k ON k.id=pm.kunjungan_id
            JOIN pasien p ON p.id=k.pasien_id
            WHERE 1=1{visit_scope}
            ORDER BY pm.id DESC""",
            visit_scope_parameters,
        ).fetchall()
        lab_test_rows = [
            dict(row) for row in con.execute(
            """SELECT id, loinc_code, nama_pemeriksaan, spesimen,
                      metode, satuan, nilai_rujukan
               FROM lab_test_catalog
               WHERE aktif=TRUE
               ORDER BY nama_pemeriksaan"""
            ).fetchall()
        ]
        saved_lab_orders = []
        if selected_visit and role == "doctor":
            saved_lab_orders = con.execute(
                """SELECT lo.id, lo.status, lo.result_numeric, lo.result_text,
                          lo.unit, lo.reference_range, lo.performed_by,
                          c.loinc_code, c.nama_pemeriksaan
                   FROM lab_orders lo
                   JOIN lab_test_catalog c ON c.id=lo.test_id
                   WHERE lo.kunjungan_id=?
                   ORDER BY lo.id DESC""",
                (selected_visit["id"],),
            ).fetchall()
        selected_lab_test_ids = (
            request.form.getlist("lab_test_ids")
            if request.method == "POST"
            else []
        )
        con.close()
        return render_template(
            "pemeriksaan.html", kunjungan=kunjungan_rows, rows=rows, error=error,
            selected_visit=selected_visit,
            dental_diagnoses=DENTAL_DIAGNOSES,
            general_diagnoses=GENERAL_DIAGNOSES,
            kia_diagnoses=KIA_DIAGNOSES,
            all_diagnoses=ALL_DIAGNOSES,
            dental_actions=DENTAL_ACTIONS,
            diagnosis_options=diagnosis_options,
            selected_diagnosis_code=selected_diagnosis_code,
            selected_diagnosis_name=selected_diagnosis_name,
            selected_visit_id=selected_visit_id,
            is_doctor=role == "doctor",
            health_history_form_data=health_history_form_data,
            selected_visit_status=selected_visit_status,
            selected_poli_name=selected_poli_name,
            is_remote_doctor=app.config["REMOTE_MODE"] and role == "doctor",
            lab_tests=lab_test_rows,
            selected_lab_test_ids=selected_lab_test_ids,
            saved_lab_orders=saved_lab_orders,
        )

    @app.route("/admin/laboratorium", methods=["GET", "POST"])
    def admin_laboratorium():
        require_exact_remote_role("admin")
        con = open_db()
        error = None
        if request.method == "POST":
            action = request.form.get("action", "add")
            if action == "toggle":
                try:
                    test_id = int(request.form.get("test_id", ""))
                except (TypeError, ValueError):
                    error = "Pemeriksaan tidak valid."
                if not error:
                    updated = con.execute(
                        """UPDATE lab_test_catalog
                           SET aktif=CASE WHEN aktif=TRUE THEN FALSE ELSE TRUE END
                           WHERE id=?""",
                        (test_id,),
                    )
                    if updated.rowcount != 1:
                        error = "Pemeriksaan tidak ditemukan."
                    else:
                        con.commit()
                        flash("Status pemeriksaan laboratorium diperbarui.", "success")
                        con.close()
                        return redirect(url_for("admin_laboratorium"))
            else:
                loinc_code = request.form.get("loinc_code", "").strip()
                loinc_source = request.form.get("loinc_source", "").strip().rstrip("/")
                expected_source = f"https://loinc.org/{loinc_code}"
                data = (
                    request.form.get("nama_pemeriksaan", "").strip(),
                    request.form.get("spesimen", "").strip(),
                    request.form.get("metode", "").strip(),
                    request.form.get("satuan", "").strip(),
                    request.form.get("nilai_rujukan", "").strip(),
                )
                if (
                    not re.fullmatch(r"[0-9]+-[0-9]+", loinc_code)
                    or loinc_source != expected_source
                ):
                    error = (
                        "Masukkan kode LOINC dan URL sumber resmi "
                        f"{expected_source}/ yang sesuai."
                    )
                elif not all(data):
                    error = (
                        "Nama pemeriksaan, spesimen, metode, satuan, dan nilai "
                        "rujukan wajib diisi. Gunakan 'Tidak tersedia' bila "
                        "nilai rujukan memang tidak dicantumkan."
                    )
                elif con.execute(
                    "SELECT 1 FROM lab_test_catalog WHERE loinc_code=?",
                    (loinc_code,),
                ).fetchone():
                    error = "Kode LOINC tersebut sudah ada di master."
                else:
                    con.execute(
                        """INSERT INTO lab_test_catalog
                           (loinc_code, loinc_source, nama_pemeriksaan, spesimen,
                            metode, satuan, nilai_rujukan)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (loinc_code, loinc_source, *data),
                    )
                    con.commit()
                    flash("Pemeriksaan laboratorium ditambahkan ke master.", "success")
                    con.close()
                    return redirect(url_for("admin_laboratorium"))
        rows = con.execute(
            """SELECT id, loinc_code, loinc_source, nama_pemeriksaan, spesimen,
                      metode, satuan, nilai_rujukan, aktif
               FROM lab_test_catalog
               ORDER BY aktif DESC, nama_pemeriksaan"""
        ).fetchall()
        con.close()
        return render_template("admin_laboratorium.html", rows=rows, error=error)

    @app.route("/laboratorium")
    def laboratorium():
        require_remote_role("doctor", "lab_technician")
        role = g.get("user_role")
        visit_scope = ""
        visit_parameters = ()
        if app.config["REMOTE_MODE"] and role == "doctor":
            visit_scope = " AND k.doctor_name=?"
            visit_parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        con = open_db()
        rows = con.execute(
            """SELECT lo.id, lo.kunjungan_id, lo.status, lo.requested_by,
                      lo.requested_at, lo.result_numeric, lo.result_text,
                      lo.unit, lo.reference_range, lo.performed_by,
                      lo.performed_at, c.loinc_code, c.loinc_source,
                      c.nama_pemeriksaan, c.spesimen, c.metode,
                      p.no_rm, p.nama, k.tanggal, k.status AS visit_status,
                      s.identifier AS specimen_identifier,
                      s.status AS specimen_status
               FROM lab_orders lo
               JOIN lab_test_catalog c ON c.id=lo.test_id
               JOIN kunjungan k ON k.id=lo.kunjungan_id
               JOIN pasien p ON p.id=k.pasien_id
               LEFT JOIN lab_specimen s ON s.order_id=lo.id
               WHERE 1=1""" + visit_scope + """
               ORDER BY CASE lo.status
                          WHEN 'menunggu' THEN 0
                          WHEN 'diproses' THEN 1 ELSE 2 END,
                        lo.requested_at DESC, lo.id DESC""",
            visit_parameters,
        ).fetchall()
        con.close()
        return render_template("laboratorium.html", rows=rows)

    @app.route("/laboratorium/<int:order_id>/status", methods=["POST"])
    def ubah_status_laboratorium(order_id):
        require_exact_remote_role("lab_technician")
        con = open_db()
        order = con.execute(
            """SELECT lo.*, c.loinc_code, c.loinc_source, c.nama_pemeriksaan,
                      c.spesimen, c.metode, s.id AS specimen_id,
                      s.identifier AS specimen_identifier, s.status AS specimen_status,
                      s.collected_at, s.collected_by,
                      k.status AS visit_status, p.id AS pasien_id
               FROM lab_orders lo
               JOIN lab_test_catalog c ON c.id=lo.test_id
               JOIN kunjungan k ON k.id=lo.kunjungan_id
               JOIN pasien p ON p.id=k.pasien_id
               JOIN lab_specimen s ON s.order_id=lo.id
               WHERE lo.id=?""",
            (order_id,),
        ).fetchone()
        if not order:
            con.close()
            abort(404)

        next_status = request.form.get("status", "").strip()
        recorded_at = datetime.now().astimezone().isoformat(timespec="seconds")
        performed_by = (
            session.get("display_name")
            or session.get("user_email")
            or "Petugas Laboratorium"
        )
        error = None
        if order["status"] == "selesai":
            error = "Hasil pemeriksaan ini sudah selesai dan tidak dapat diubah."
        elif next_status == "diproses":
            con.execute(
                "UPDATE lab_orders SET status='diproses' WHERE id=?",
                (order_id,),
            )
            specimen_updated = con.execute(
                """UPDATE lab_specimen
                   SET status='tersedia',
                       collected_at=COALESCE(collected_at, ?),
                       collected_by=COALESCE(collected_by, ?)
                   WHERE order_id=?""",
                (recorded_at, performed_by, order_id),
            )
            if specimen_updated.rowcount != 1:
                con.rollback()
                con.close()
                flash("Data spesimen tidak ditemukan; status tidak berubah.", "error")
                return redirect(url_for("laboratorium"))
            specimen_resource = {
                "resourceType": "Specimen",
                "id": f"SP-{order['specimen_id']}",
                "status": "available",
                "type": {"text": order["spesimen"]},
                "subject": {"reference": f"Patient/{order['pasien_id']}"},
                "request": [{
                    "reference": f"ServiceRequest/SR-{order_id}"
                }],
                "receivedTime": recorded_at,
                "collection": {
                    "collector": {"display": performed_by},
                    "collectedDateTime": order["collected_at"] or recorded_at,
                },
                "identifier": [{
                    "system": "https://siraja-rme.local/specimen",
                    "value": order["specimen_identifier"],
                }],
            }
            upsert_fhir_resource(con, "Specimen", specimen_resource)
            service_request = {
                "resourceType": "ServiceRequest",
                "id": f"SR-{order_id}",
                "status": "active",
                "intent": "order",
                "code": {"coding": [{
                    "system": "http://loinc.org",
                    "code": order["loinc_code"],
                    "display": order["nama_pemeriksaan"],
                }]},
                "subject": {"reference": f"Patient/{order['pasien_id']}"},
                "encounter": {
                    "reference": f"Encounter/E-{order['kunjungan_id']:04d}"
                },
                "specimen": [{
                    "reference": f"Specimen/SP-{order['specimen_id']}"
                }],
                "requester": {"display": order["requested_by"]},
                "authoredOn": str(order["requested_at"]),
            }
            upsert_fhir_resource(con, "ServiceRequest", service_request)
            con.commit()
            con.close()
            flash("Permintaan laboratorium mulai diproses.", "success")
            return redirect(url_for("laboratorium"))
        elif next_status == "selesai":
            if order["status"] != "diproses":
                error = "Mulai pemrosesan dan kumpulkan spesimen sebelum mencatat hasil."
            raw_numeric = request.form.get("result_numeric", "").strip()
            result_text = request.form.get("result_text", "").strip()
            if not error and bool(raw_numeric) == bool(result_text):
                error = "Isi tepat satu hasil: angka atau hasil kualitatif."
            try:
                result_numeric = float(raw_numeric) if raw_numeric else None
                if result_numeric is not None and not isfinite(result_numeric):
                    raise ValueError
            except ValueError:
                result_numeric = None
                error = "Hasil numerik harus berupa angka yang valid."
            unit = request.form.get("unit", "").strip() or order["unit"]
            reference_range = (
                request.form.get("reference_range", "").strip()
                or order["reference_range"]
            )
            if not error and result_numeric is not None and not unit:
                error = "Satuan wajib diisi untuk hasil numerik."

            if not error:
                updated = con.execute(
                    """UPDATE lab_orders
                       SET status='selesai', result_numeric=?, result_text=?,
                           unit=?, reference_range=?, performed_by=?,
                           performed_at=?
                       WHERE id=? AND status='diproses'""",
                    (
                        result_numeric, result_text or None, unit,
                        reference_range, performed_by, recorded_at, order_id,
                    ),
                )
                if updated.rowcount != 1:
                    con.rollback()
                    con.close()
                    flash(
                        "Status permintaan berubah. Muat ulang antrean sebelum "
                        "menyimpan hasil.",
                        "error",
                    )
                    return redirect(url_for("laboratorium"))

                observation = {
                    "resourceType": "Observation",
                    "id": f"OBS-LAB-{order_id}",
                    "status": "final",
                    "code": {"coding": [{
                        "system": "http://loinc.org",
                        "code": order["loinc_code"],
                        "display": order["nama_pemeriksaan"],
                    }]},
                    "subject": {"reference": f"Patient/{order['pasien_id']}"},
                    "encounter": {
                        "reference": f"Encounter/E-{order['kunjungan_id']:04d}"
                    },
                    "basedOn": [{"reference": f"ServiceRequest/SR-{order_id}"}],
                    "specimen": {"reference": f"Specimen/SP-{order['specimen_id']}"},
                    "effectiveDateTime": recorded_at,
                    "performer": [{"display": performed_by}],
                }
                if result_numeric is not None:
                    observation["valueQuantity"] = {
                        "value": result_numeric,
                        "unit": unit,
                    }
                else:
                    observation["valueString"] = result_text
                upsert_fhir_resource(con, "Observation", observation)
                service_request = {
                    "resourceType": "ServiceRequest",
                    "id": f"SR-{order_id}",
                    "status": "completed",
                    "intent": "order",
                    "code": {"coding": [{
                        "system": "http://loinc.org",
                        "code": order["loinc_code"],
                        "display": order["nama_pemeriksaan"],
                    }]},
                    "subject": {"reference": f"Patient/{order['pasien_id']}"},
                    "encounter": {
                        "reference": f"Encounter/E-{order['kunjungan_id']:04d}"
                    },
                    "specimen": [{
                        "reference": f"Specimen/SP-{order['specimen_id']}"
                    }],
                    "requester": {"display": order["requested_by"]},
                    "authoredOn": str(order["requested_at"]),
                }
                upsert_fhir_resource(con, "ServiceRequest", service_request)
                upsert_fhir_resource(con, "DiagnosticReport", {
                    "resourceType": "DiagnosticReport",
                    "id": f"DR-{order_id}",
                    "status": "final",
                    "code": service_request["code"],
                    "subject": {"reference": f"Patient/{order['pasien_id']}"},
                    "encounter": {
                        "reference": f"Encounter/E-{order['kunjungan_id']:04d}"
                    },
                    "basedOn": [{"reference": f"ServiceRequest/SR-{order_id}"}],
                    "effectiveDateTime": recorded_at,
                    "issued": recorded_at,
                    "performer": [{"display": performed_by}],
                    "result": [{"reference": f"Observation/OBS-LAB-{order_id}"}],
                })
                pending = con.execute(
                    """SELECT COUNT(*) AS count FROM lab_orders
                       WHERE kunjungan_id=? AND status<>'selesai'""",
                    (order["kunjungan_id"],),
                ).fetchone()["count"]
                if pending == 0:
                    visit_updated = con.execute(
                        """UPDATE kunjungan SET status='waiting_doctor'
                           WHERE id=? AND status='awaiting_lab'""",
                        (order["kunjungan_id"],),
                    )
                    if visit_updated.rowcount != 1:
                        con.rollback()
                        con.close()
                        flash(
                            "Hasil tidak tersimpan karena status kunjungan berubah. "
                            "Muat ulang dan periksa alur kunjungan.",
                            "error",
                        )
                        return redirect(url_for("laboratorium"))
                con.commit()
                con.close()
                flash("Hasil laboratorium tersimpan dan terhubung ke kunjungan.", "success")
                return redirect(url_for("laboratorium"))
        else:
            error = "Pilih status laboratorium yang valid."

        con.close()
        flash(error, "error")
        return redirect(url_for("laboratorium"))

    @app.route("/laboratorium/kunjungan/<int:kunjungan_id>/cetak")
    def cetak_hasil_laboratorium(kunjungan_id):
        require_remote_role("doctor", "lab_technician")
        role = g.get("user_role")
        visit_scope = ""
        visit_parameters = ()
        if app.config["REMOTE_MODE"] and role == "doctor":
            visit_scope = " AND k.doctor_name=?"
            visit_parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        con = open_db()
        visit = con.execute(
            """SELECT k.id, k.tanggal, k.doctor_name,
                      p.no_rm, p.nama, p.tanggal_lahir, p.jenis_kelamin,
                      pl.nama_poli
               FROM kunjungan k
               JOIN pasien p ON p.id=k.pasien_id
               LEFT JOIN poli pl ON pl.kode_poli=k.kode_poli
               WHERE k.id=?""" + visit_scope,
            (kunjungan_id, *visit_parameters),
        ).fetchone()
        if not visit:
            con.close()
            abort(404)
        rows = con.execute(
            """SELECT lo.status, lo.result_numeric, lo.result_text, lo.unit,
                      lo.reference_range, lo.performed_by, lo.performed_at,
                      c.loinc_code, c.loinc_source, c.nama_pemeriksaan,
                      c.spesimen, c.metode
               FROM lab_orders lo
               JOIN lab_test_catalog c ON c.id=lo.test_id
               WHERE lo.kunjungan_id=?
               ORDER BY lo.id""",
            (kunjungan_id,),
        ).fetchall()
        clinic = clinic_profile(con)
        con.close()
        return render_template(
            "laboratorium_cetak.html", visit=visit, rows=rows, clinic=clinic
        )

    @app.route("/resep", methods=["GET", "POST"])
    def resep():
        require_exact_remote_role("doctor", "pharmacist")
        if request.method == "POST":
            require_exact_remote_role("doctor")
        error = None
        con = open_db(autocommit=(request.method == "GET"))
        visit_scope = ""
        visit_scope_parameters = ()
        if app.config["REMOTE_MODE"] and g.get("user_role") == "doctor":
            visit_scope = " AND k.doctor_name=?"
            visit_scope_parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        if request.method == "POST":
            try:
                kunjungan_id = int(request.form["kunjungan_id"])
                codes = request.form.getlist("kode_obat")
                quantities = request.form.getlist("jumlah")
                doses = request.form.getlist("dosis")
                frequencies = request.form.getlist("frekuensi")
                rules = request.form.getlist("aturan_pakai")
                if codes:
                    quantities = quantities or [request.form.get("jumlah", "")]
                    doses = doses or ["1"] * len(codes)
                    frequencies = frequencies or ["3"] * len(codes)
                    rules = rules or [request.form.get("aturan_pakai", "")]
                if not codes or any(
                    len(values) != len(codes)
                    for values in (quantities, doses, frequencies, rules)
                ):
                    raise ValueError("Tambahkan minimal satu obat dengan data lengkap.")
                medicines = []
                for code_value, quantity_value, dose_value, frequency_value, rule_value in zip(
                    codes, quantities, doses, frequencies, rules
                ):
                    quantity = int(quantity_value)
                    dose = float(dose_value)
                    frequency = int(frequency_value)
                    rule = rule_value.strip()
                    if not code_value.strip():
                        raise ValueError("Pilih obat untuk setiap baris resep.")
                    if quantity < 1:
                        raise ValueError("Jumlah obat minimal 1.")
                    if not rule:
                        raise ValueError("Aturan pakai wajib diisi.")
                    if not isfinite(dose) or dose <= 0:
                        raise ValueError("Dosis harus lebih besar dari 0.")
                    if not 1 <= frequency <= 24:
                        raise ValueError("Frekuensi harus antara 1 dan 24 kali sehari.")
                    medicine = con.execute(
                        """SELECT kode_obat, stok, harga_satuan, nama_obat,
                                  kekuatan, satuan
                           FROM obat WHERE kode_obat=?""",
                        (code_value.strip(),),
                    ).fetchone()
                    if not medicine:
                        raise ValueError("Obat tidak ditemukan.")
                    medicines.append({
                        "medicine": medicine,
                        "quantity": quantity,
                        "dose": dose,
                        "frequency": frequency,
                        "rule": rule,
                    })
                visit = con.execute(
                    """SELECT k.id, k.status, k.doctor_name, p.id AS pasien_id,
                              p.cara_bayar,
                              EXISTS (
                                SELECT 1 FROM pemeriksaan pm
                                WHERE pm.kunjungan_id=k.id
                              ) AS has_examination,
                              EXISTS (
                                SELECT 1 FROM diagnosis d
                                WHERE d.kunjungan_id=k.id
                              ) AS has_diagnosis
                       FROM kunjungan k
                       JOIN pasien p ON p.id=k.pasien_id
                       WHERE k.id=?""" + visit_scope,
                    (kunjungan_id, *visit_scope_parameters),
                ).fetchone()
                if not visit:
                    error = "Kunjungan pasien tidak ditemukan atau tidak dapat diakses."
                elif visit["status"] != "finished":
                    error = "Selesaikan pemeriksaan sebelum membuat resep."
                elif not visit["has_examination"] or not visit["has_diagnosis"]:
                    error = "Resep memerlukan pemeriksaan dan diagnosis yang lengkap."
                else:
                    existing_rx = con.execute(
                        """SELECT id, nomor_resep, status
                           FROM resep
                           WHERE kunjungan_id=?
                           ORDER BY id
                           LIMIT 1""",
                        (kunjungan_id,),
                    ).fetchone()
                    existing_bill = (
                        con.execute(
                            "SELECT id, status FROM tagihan WHERE resep_id=?",
                            (existing_rx["id"],),
                        ).fetchone()
                        if existing_rx else None
                    )
                    existing_invoice = con.execute(
                        """SELECT id, status FROM billing_invoices
                           WHERE kunjungan_id=?""",
                        (kunjungan_id,),
                    ).fetchone()
                    if existing_rx and existing_rx["status"] != "dikirim":
                        error = (
                            "Resep kunjungan ini sudah diproses Farmasi dan tidak "
                            "dapat ditambah."
                        )
                    elif (
                        existing_rx
                        and visit["cara_bayar"] != "BPJS"
                        and (
                            (existing_invoice and existing_invoice["status"] == "lunas")
                            or (existing_bill and existing_bill["status"] == "lunas")
                        )
                    ):
                        error = (
                            "Resep sudah dibayar. Penambahan obat harus dibuat "
                            "sebelum pembayaran."
                        )
                    requested_stock = {}
                    for item in medicines:
                        code = item["medicine"]["kode_obat"]
                        requested_stock[code] = (
                            requested_stock.get(code, 0) + item["quantity"]
                        )
                    if not error:
                        for code, quantity in requested_stock.items():
                            stock_update = con.execute(
                                """UPDATE obat SET stok=stok-?
                                   WHERE kode_obat=? AND stok>=?""",
                                (quantity, code, quantity),
                            )
                            if stock_update.rowcount != 1:
                                con.rollback()
                                error = (
                                    "Stok obat tidak mencukupi atau berubah saat "
                                    "resep diproses."
                                )
                                break
                    if not error:
                        identity = g.get("auth_claims", {}).get("app_metadata", {})
                        created_by = (
                            identity.get("doctor_name")
                            or session.get("display_name")
                            or session.get("doctor_name")
                            or visit["doctor_name"]
                            or "Dokter"
                        )
                        created_at = datetime.now().astimezone().isoformat(
                            timespec="seconds"
                        )
                        if existing_rx:
                            resep_id = existing_rx["id"]
                            nomor = existing_rx["nomor_resep"]
                        else:
                            nomor = (
                                f"RSP-{date.today().year}-"
                                f"{uuid.uuid4().hex[:12].upper()}"
                            )
                            cursor = con.execute(
                                """INSERT INTO resep
                                (nomor_resep, kunjungan_id, tanggal, status,
                                 dibuat_oleh, dibuat_pada)
                                VALUES (?, ?, ?, 'dikirim', ?, ?)
                                RETURNING id""",
                                (
                                    nomor, kunjungan_id, date.today().isoformat(),
                                    created_by, created_at,
                                ),
                            )
                            resep_id = cursor.fetchone()["id"]
                        for item in medicines:
                            medicine = item["medicine"]
                            detail = con.execute(
                                """INSERT INTO detail_resep
                                (resep_id, kode_obat, jumlah, dosis, frekuensi,
                                 aturan_pakai)
                                VALUES (?, ?, ?, ?, ?, ?)
                                RETURNING id""",
                                (
                                    resep_id, medicine["kode_obat"], item["quantity"],
                                    str(item["dose"]), item["frequency"], item["rule"],
                                ),
                            ).fetchone()
                            store_fhir_resource(con, "MedicationRequest", {
                                "resourceType": "MedicationRequest",
                                "id": f"MR-{detail['id']}",
                                "status": "active",
                                "intent": "order",
                                "medicationCodeableConcept": {
                                    "coding": [{
                                        "system": "https://siraja-rme.local/CodeSystem/obat",
                                        "code": medicine["kode_obat"],
                                        "display": (
                                            f"{medicine['nama_obat']} {medicine['kekuatan']}"
                                        ),
                                    }],
                                    "text": (
                                        f"{medicine['nama_obat']} {medicine['kekuatan']}"
                                    ),
                                },
                                "subject": {"reference": f"Patient/{visit['pasien_id']}"},
                                "encounter": {
                                    "reference": f"Encounter/E-{kunjungan_id:04d}"
                                },
                                "requester": {"display": created_by},
                                "authoredOn": created_at,
                                "dosageInstruction": [{
                                    "text": item["rule"],
                                    "doseAndRate": [{
                                        "doseQuantity": {
                                            "value": item["dose"],
                                            "unit": medicine["satuan"],
                                        }
                                    }],
                                    "timing": {
                                        "repeat": {
                                            "frequency": item["frequency"],
                                            "period": 1,
                                            "periodUnit": "d",
                                        }
                                    },
                                }],
                                "dispenseRequest": {
                                    "quantity": {
                                        "value": item["quantity"],
                                        "unit": medicine["satuan"],
                                    }
                                },
                            })
                        is_bpjs = visit["cara_bayar"] == "BPJS"
                        subtotal = con.execute(
                            """SELECT COALESCE(SUM(d.jumlah * o.harga_satuan), 0)
                                      AS total
                               FROM detail_resep d
                               JOIN obat o ON o.kode_obat=d.kode_obat
                               WHERE d.resep_id=?""",
                            (resep_id,),
                        ).fetchone()["total"]
                        if existing_bill:
                            con.execute(
                                """UPDATE tagihan
                                   SET jumlah_tagihan=?,
                                       jumlah_bayar=0,
                                       status=CASE WHEN ? THEN 'lunas' ELSE 'belum_bayar' END,
                                       metode_pembayaran=CASE WHEN ? THEN 'BPJS' ELSE NULL END,
                                       waktu_bayar=CASE WHEN ? THEN ? ELSE NULL END
                                   WHERE id=?""",
                                (
                                        subtotal, is_bpjs, is_bpjs, is_bpjs,
                                        date.today().isoformat(),
                                        existing_bill["id"],
                                ),
                            )
                        else:
                            con.execute(
                                """INSERT INTO tagihan
                                (resep_id, jumlah_tagihan, jumlah_bayar, status,
                                 metode_pembayaran, waktu_bayar)
                                VALUES (?, ?, ?, ?, ?, ?)""",
                                (
                                    resep_id, subtotal, 0,
                                    "lunas" if is_bpjs else "belum_bayar",
                                    "BPJS" if is_bpjs else None,
                                    date.today().isoformat() if is_bpjs else None,
                                ),
                            )
                        con.commit()
                        con.close()
                        flash(
                            "Resep diperbarui dan ditanggung BPJS."
                            if is_bpjs and existing_rx
                            else "Resep berhasil dibuat dan ditanggung BPJS."
                            if is_bpjs
                            else "Obat berhasil ditambahkan ke resep yang sama."
                            if existing_rx
                            else "Resep berhasil dibuat.",
                            "success",
                        )
                        return redirect(url_for("resep"))
            except (KeyError, TypeError, ValueError) as exc:
                error = f"Data resep tidak valid: {exc}"
        kunjungan_rows = []
        obat_rows = con.execute(
            "SELECT * FROM obat ORDER BY nama_obat"
        ).fetchall()
        if g.get("user_role") != "pharmacist":
            kunjungan_rows = con.execute(
                """SELECT k.id, k.tanggal, k.status,
                      COALESCE(pl.nama_poli, k.kode_poli, 'Poli belum ditentukan') AS nama_poli,
                      p.no_rm, p.nama
               FROM kunjungan k
               JOIN pasien p ON p.id=k.pasien_id
               LEFT JOIN poli pl ON pl.kode_poli=k.kode_poli
               WHERE k.status='finished'
                 AND EXISTS (
                   SELECT 1 FROM pemeriksaan pm WHERE pm.kunjungan_id=k.id
                 )
                 AND EXISTS (
                   SELECT 1 FROM diagnosis dx WHERE dx.kunjungan_id=k.id
                 )""" + visit_scope + """
               ORDER BY k.tanggal DESC, k.id DESC""",
                visit_scope_parameters,
            ).fetchall()
        tagihan_kosong = []
        if not app.config["REMOTE_MODE"]:
            tagihan_kosong = con.execute(
                """SELECT r.id AS resep_id,
                          COALESCE(SUM(d.jumlah * o.harga_satuan), 0) AS total,
                          p.cara_bayar
                   FROM resep r
                   JOIN detail_resep d ON d.resep_id=r.id
                   JOIN obat o ON o.kode_obat=d.kode_obat
                   JOIN kunjungan k ON k.id=r.kunjungan_id
                   JOIN pasien p ON p.id=k.pasien_id
                   LEFT JOIN tagihan t ON t.resep_id=r.id
                   WHERE t.id IS NULL""" + visit_scope + """
                   GROUP BY r.id, p.cara_bayar""",
                visit_scope_parameters,
            ).fetchall()
            for tagihan in tagihan_kosong:
                con.execute(
                    """INSERT INTO tagihan
                       (resep_id, jumlah_tagihan, jumlah_bayar, status,
                        metode_pembayaran, waktu_bayar)
                       VALUES (?, ?, 0, ?, ?, ?)""",
                    (
                        tagihan["resep_id"], tagihan["total"],
                        "lunas" if tagihan["cara_bayar"] == "BPJS" else "belum_bayar",
                        "BPJS" if tagihan["cara_bayar"] == "BPJS" else None,
                        date.today().isoformat() if tagihan["cara_bayar"] == "BPJS" else None,
                    ),
                )
            if tagihan_kosong:
                con.commit()
        resep_rows = con.execute(
            """SELECT r.*, k.id AS kunjungan_id, p.no_rm, p.nama,
                      d.kode_obat, d.jumlah, d.dosis, d.frekuensi,
                      d.aturan_pakai, o.satuan,
                      o.nama_obat, o.kekuatan,
                      r.dibuat_oleh, r.dibuat_pada,
                      COALESCE(bi.total_tagihan, t.jumlah_tagihan, 0) AS jumlah_tagihan,
                      COALESCE(bi.total_bayar, t.jumlah_bayar, 0) AS jumlah_bayar,
                      CASE WHEN p.cara_bayar='BPJS' THEN 'lunas'
                           ELSE COALESCE(bi.status, t.status, 'belum_bayar')
                      END AS status_pembayaran,
                      COALESCE(bi.metode_pembayaran, t.metode_pembayaran)
                        AS metode_pembayaran,
                      COALESCE(bi.waktu_bayar, t.waktu_bayar) AS waktu_bayar,
                      p.cara_bayar
               FROM resep r
               JOIN kunjungan k ON k.id=r.kunjungan_id
               JOIN pasien p ON p.id=k.pasien_id
               JOIN detail_resep d ON d.resep_id=r.id
               JOIN obat o ON o.kode_obat=d.kode_obat
               LEFT JOIN tagihan t ON t.resep_id=r.id
               LEFT JOIN billing_invoices bi ON bi.kunjungan_id=k.id
               ORDER BY r.id DESC"""
        ).fetchall()
        con.close()
        return render_template(
            "resep.html", kunjungan=kunjungan_rows, obat=obat_rows,
            rows=resep_rows, error=error, remote_mode=app.config["REMOTE_MODE"]
        )

    @app.route("/resep/<int:resep_id>/cetak")
    def cetak_resep(resep_id):
        require_exact_remote_role("pharmacist")
        con = open_db()
        items = con.execute(
            """SELECT r.id, r.nomor_resep, r.tanggal, r.status,
                      r.dibuat_oleh, r.dibuat_pada,
                      k.id AS kunjungan_id, k.tanggal AS tanggal_kunjungan,
                      k.doctor_name, p.no_rm, p.nama, p.tanggal_lahir,
                      p.jenis_kelamin, p.alamat, d.kode_obat, d.jumlah,
                      d.dosis, d.frekuensi, d.aturan_pakai, o.nama_obat,
                      o.kekuatan, o.satuan
               FROM resep r
               JOIN kunjungan k ON k.id=r.kunjungan_id
               JOIN pasien p ON p.id=k.pasien_id
               JOIN detail_resep d ON d.resep_id=r.id
               JOIN obat o ON o.kode_obat=d.kode_obat
               WHERE r.id=?
               ORDER BY d.id""",
            (resep_id,),
        ).fetchall()
        if not items:
            con.close()
            abort(404)
        clinic = clinic_profile(con)
        con.close()
        return render_template(
            "resep_cetak.html",
            prescription=items[0],
            items=items,
            clinic=clinic,
        )

    @app.route("/obat/<string:kode_obat>/tambah-stok", methods=["POST"])
    def tambah_stok_obat(kode_obat):
        require_exact_remote_role("pharmacist")
        try:
            jumlah = int(request.form["jumlah_tambah"])
            if jumlah < 1:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            flash("Jumlah penambahan stok minimal 1.", "error")
            return redirect(url_for("resep"))

        con = open_db()
        try:
            updated = con.execute(
                "UPDATE obat SET stok=stok+? WHERE kode_obat=?",
                (jumlah, kode_obat),
            )
            if updated.rowcount != 1:
                con.rollback()
                flash("Obat tidak ditemukan.", "error")
            else:
                con.commit()
                flash(f"Stok obat berhasil ditambah {jumlah}.", "success")
        finally:
            con.close()
        return redirect(url_for("resep"))

    @app.route("/resep/<int:resep_id>/bayar", methods=["POST"])
    def bayar_resep(resep_id):
        require_exact_remote_role("billing")
        con = open_db()
        try:
            jumlah_bayar = float(request.form["jumlah_bayar"])
            metode = request.form["metode_pembayaran"].strip()
        except (KeyError, TypeError, ValueError):
            con.close()
            flash("Data pembayaran tidak valid.", "error")
            return redirect(url_for("resep"))

        tagihan = con.execute(
            "SELECT jumlah_tagihan, status FROM tagihan WHERE resep_id=?",
            (resep_id,),
        ).fetchone()
        if not tagihan:
            con.close()
            flash("Tagihan resep tidak ditemukan.", "error")
            return redirect(url_for("billing" if g.get("user_role") == "billing" else "resep"))
        if not isfinite(jumlah_bayar) or jumlah_bayar < 0:
            con.close()
            flash("Jumlah pembayaran tidak valid.", "error")
            return redirect(url_for("billing"))
        if metode not in {"Tunai", "Debit", "Transfer"}:
            con.close()
            flash("Metode pembayaran tidak valid.", "error")
            return redirect(url_for("billing"))
        if tagihan["status"] == "lunas":
            con.close()
            flash("Tagihan sudah lunas.", "error")
            return redirect(url_for("billing"))
        if jumlah_bayar < float(tagihan["jumlah_tagihan"]) and tagihan["jumlah_tagihan"] > 0:
            con.close()
            flash("Jumlah pembayaran kurang dari tagihan.", "error")
            return redirect(url_for("billing"))

        con.execute(
            """UPDATE tagihan
               SET jumlah_bayar=?, status='lunas', metode_pembayaran=?,
                   waktu_bayar=?
               WHERE resep_id=?""",
            (jumlah_bayar, metode, date.today().isoformat(), resep_id),
        )
        con.commit()
        con.close()
        flash("Pembayaran resep berhasil dicatat.", "success")
        return redirect(url_for("billing"))

    @app.route("/resep/<int:resep_id>/serahkan", methods=["POST"])
    def serahkan_resep(resep_id):
        require_exact_remote_role("pharmacist")
        con = open_db()
        if app.config["REMOTE_MODE"]:
            current = con.execute(
                """SELECT r.status,
                          COALESCE(bi.status, t.status, 'belum_bayar')
                            AS status_pembayaran,
                          p.cara_bayar
                   FROM resep r LEFT JOIN tagihan t ON t.resep_id=r.id
                   JOIN kunjungan k ON k.id=r.kunjungan_id
                   LEFT JOIN billing_invoices bi ON bi.kunjungan_id=k.id
                   JOIN pasien p ON p.id=k.pasien_id
                   WHERE r.id=?""",
                (resep_id,),
            ).fetchone()
            if (
                current
                and current["status"] == "sedang_disiapkan"
                and current["status_pembayaran"] != "lunas"
                and current["cara_bayar"] != "BPJS"
            ):
                con.close()
                flash("Pembayaran harus lunas sebelum obat diserahkan.", "error")
                return redirect(url_for("resep"))
            result = con.execute(
                "SELECT latihan.serahkan_resep(?) AS berhasil", (resep_id,)
            ).fetchone()
            con.commit()
            con.close()
            if result["berhasil"] and current and current["status"] == "dikirim":
                flash("Resep masuk ke tahap sedang disiapkan.", "success")
            elif result["berhasil"]:
                flash("Obat berhasil diserahkan.", "success")
            else:
                flash("Resep tidak ditemukan atau sudah diserahkan.", "error")
            return redirect(url_for("resep"))
        detail = con.execute(
            """SELECT r.status,
                      COALESCE(bi.status, t.status, 'belum_bayar')
                        AS status_pembayaran,
                      p.cara_bayar
               FROM resep r LEFT JOIN tagihan t ON t.resep_id=r.id
               JOIN kunjungan k ON k.id=r.kunjungan_id
               LEFT JOIN billing_invoices bi ON bi.kunjungan_id=k.id
               JOIN pasien p ON p.id=k.pasien_id
               WHERE r.id=?""",
            (resep_id,),
        ).fetchone()
        if detail and detail["status"] == "dikirim":
            con.execute(
                "UPDATE resep SET status='sedang_disiapkan' WHERE id=?",
                (resep_id,),
            )
            con.commit()
            flash("Resep masuk ke tahap sedang disiapkan.", "success")
        elif (
            detail and detail["status"] == "sedang_disiapkan"
            and (
                detail["status_pembayaran"] == "lunas"
                or detail["cara_bayar"] == "BPJS"
            )
        ):
            con.execute(
                "UPDATE resep SET status='diserahkan' WHERE id=?",
                (resep_id,),
            )
            con.commit()
            flash("Obat berhasil diserahkan.", "success")
        elif detail and detail["status"] == "sedang_disiapkan":
            flash("Pembayaran harus lunas sebelum obat diserahkan.", "error")
        else:
            flash("Resep tidak ditemukan atau sudah diserahkan.", "error")
        con.close()
        return redirect(url_for("resep"))

    @app.route("/audit")
    def audit():
        require_remote_role("clinic_staff")
        con = open_db(autocommit=True)
        if g.get("user_role") == "admin":
            rows = con.execute(
                """SELECT id, pengguna, aksi, tabel_tujuan,
                          nilai_lama, nilai_baru, waktu
                   FROM audit_log
                   UNION ALL
                   SELECT id, actor_id::text AS pengguna, action AS aksi,
                          'auth.users' AS tabel_tujuan, target_email AS nilai_lama,
                          details::text AS nilai_baru, created_at AS waktu
                   FROM user_management_audit
                   ORDER BY waktu DESC"""
            ).fetchall()
        else:
            rows = con.execute(
                """SELECT id, pengguna, aksi, tabel_tujuan,
                          nilai_lama, nilai_baru, waktu
                   FROM audit_log ORDER BY id DESC"""
            ).fetchall()
        con.close()
        return render_template("audit.html", rows=rows)

    @app.route("/api/patients", methods=["GET", "POST"])
    def api_patients():
        if request.method == "POST":
            require_remote_role("clinic_staff")
        else:
            require_remote_role(
                "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
            )
        con = open_db()
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            identifier = body.get("identifier", {})
            external_value = identifier.get("value", "")
            external_system = (
                identifier.get("system") or "https://siraja-rme.local/external-mrn"
            ).strip()
            if not external_value or not validate_no_rm(external_value):
                con.close()
                return jsonify(resourceType="OperationOutcome", issue=[
                    {"severity": "error", "code": "invalid", "diagnostics": "identifier.value harus RM + 7 digit"}
                ]), 400
            row = con.execute(
                """SELECT p.* FROM pasien p
                   JOIN patient_external_identifier x ON x.patient_id=p.id
                   WHERE x.system=? AND x.value=?""",
                (external_system, external_value),
            ).fetchone()
            created = row is None
            if created:
                patient_id, no_rm = next_patient_identity(con)
                synthetic_nik = f"9999{patient_id:012d}"[-16:]
                con.execute(
                    """INSERT INTO pasien
                       (id, no_rm, nik, nama, tanggal_lahir, jenis_kelamin,
                        cara_bayar, no_bpjs, alamat)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        patient_id, no_rm, synthetic_nik,
                        body.get("name", "Pasien"), "1980-01-01",
                        "unknown", "UMUM", None, "Alamat",
                    ),
                )
                con.execute(
                    """INSERT INTO patient_external_identifier
                       (patient_id, system, value) VALUES (?, ?, ?)""",
                    (patient_id, external_system, external_value),
                )
                row = con.execute(
                    "SELECT * FROM pasien WHERE id=?", (patient_id,)
                ).fetchone()
            identifiers = [
                {
                    "system": "https://siraja-rme.local/identifier/no-rm",
                    "value": row["no_rm"],
                },
                {"system": external_system, "value": external_value},
            ]
            store_fhir_resource(con, "Patient", {
                "resourceType": "Patient",
                "id": str(row["id"]),
                "identifier": identifiers,
                "name": [{"text": row["nama"]}],
            })
            con.commit()
            con.close()
            return jsonify(
                resourceType="Patient",
                id=str(row["id"]),
                identifier=identifiers,
                name=[{"text": row["nama"]}],
            ), 201 if created else 200
        rows = con.execute("SELECT * FROM pasien").fetchall()
        con.close()
        return jsonify(resourceType="Bundle", type="searchset", total=len(rows),
                       entry=[{"resource": {"resourceType": "Patient", "id": str(r["id"]), "name": r["nama"]}}
                              for r in rows])

    @app.route("/api/encounters", methods=["GET"])
    def api_encounters():
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
        )
        con = open_db()
        rows = con.execute(
            """SELECT k.id, k.tanggal, k.status, k.kode_poli, p.id AS pasien_id
               FROM kunjungan k JOIN pasien p ON p.id=k.pasien_id
               ORDER BY k.id DESC"""
        ).fetchall()
        con.close()
        return jsonify(resourceType="Bundle", type="searchset", total=len(rows),
                       entry=[{"resource": {
                           "resourceType": "Encounter",
                           "id": f"E-{row['id']:04d}",
                           "status": (
                               "finished"
                               if str(row["status"] or "").strip().casefold()
                               in {"finished", "selesai"}
                               else "planned"
                               if str(row["status"] or "").strip().casefold()
                               in {"planned", "antre", "menunggu"}
                               else "in-progress"
                           ),
                           "class": {"code": "AMB", "display": "ambulatory"},
                           "subject": {"reference": f"Patient/{row['pasien_id']}"},
                           "period": {"start": row["tanggal"]},
                       }} for row in rows])

    @app.route("/api/observations", methods=["GET"])
    def api_observations():
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
        )
        con = open_db()
        rows = con.execute(
            """SELECT id, kunjungan_id, loinc_code, nama_pemeriksaan, nilai, satuan
               FROM pemeriksaan_observation ORDER BY id DESC"""
        ).fetchall()
        con.close()
        return jsonify(resourceType="Bundle", type="searchset", total=len(rows),
                       entry=[{"resource": {
                           "resourceType": "Observation",
                           "id": f"O-{row['id']:04d}",
                           "status": "final",
                           "code": {
                               "coding": [{"system": "http://loinc.org",
                                           "code": row["loinc_code"],
                                           "display": row["nama_pemeriksaan"]}],
                           },
                           "subject": {"reference": f"Encounter/E-{row['kunjungan_id']:04d}"},
                           "valueQuantity": {"value": float(row["nilai"]),
                                             "unit": row["satuan"]},
                       }} for row in rows])

    @app.route("/api/satu-sehat/laboratorium/<int:kunjungan_id>", methods=["GET"])
    def api_satu_sehat_laboratorium(kunjungan_id):
        require_remote_role(
            "clinic_staff", "doctor", "lab_technician", "medical_records", "admin"
        )
        con = open_db()
        encounter_reference = f"Encounter/E-{kunjungan_id:04d}"
        allowed_orders = con.execute(
            """SELECT lo.id AS order_id, s.id AS specimen_id
               FROM lab_orders lo
               LEFT JOIN lab_specimen s ON s.order_id=lo.id
               WHERE lo.kunjungan_id=?""",
            (kunjungan_id,),
        ).fetchall()
        allowed_order_ids = [row["order_id"] for row in allowed_orders]
        allowed_specimen_ids = [
            row["specimen_id"]
            for row in allowed_orders
            if row["specimen_id"] is not None
        ]
        rows = con.execute(
            """SELECT jenis_resource, isi FROM fhir_mentah
               WHERE jenis_resource IN
                 ('ServiceRequest', 'Specimen', 'Observation', 'DiagnosticReport')"""
        ).fetchall()
        con.close()

        entries = []
        for row in rows:
            resource = row["isi"]
            if isinstance(resource, str):
                resource = json.loads(resource)
            elif not isinstance(resource, dict):
                resource = dict(resource)
            serialized = json.dumps(resource, ensure_ascii=False)
            matches_encounter = encounter_reference in serialized
            matches_order = any(
                f"SR-{order_id}" in serialized
                for order_id in allowed_order_ids
            )
            matches_specimen = any(
                f"SP-{specimen_id}" in serialized
                for specimen_id in allowed_specimen_ids
            )
            if not matches_encounter and not matches_order and not matches_specimen:
                continue
            entries.append({
                "fullUrl": f"urn:uuid:{resource.get('id', str(uuid.uuid4()))}",
                "resource": resource,
            })

        return jsonify(
            resourceType="Bundle",
            type="searchset",
            identifier={
                "system": "https://siraja-rme.local/satusehat/mapping",
                "value": f"LAB-VISIT-{kunjungan_id}",
            },
            total=len(entries),
            entry=entries,
        )

    @app.route("/api/conditions", methods=["GET"])
    def api_conditions():
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse", "medical_records"
        )
        con = open_db()
        rows = con.execute(
            """SELECT d.id, d.kunjungan_id, d.kode_icd, d.nama_diagnosis
               FROM diagnosis d ORDER BY d.id DESC"""
        ).fetchall()
        con.close()
        return jsonify(resourceType="Bundle", type="searchset", total=len(rows),
                       entry=[{"resource": {
                           "resourceType": "Condition",
                           "id": f"C-{row['id']:04d}",
                           "code": {"coding": [{
                               "system": "http://hl7.org/fhir/sid/icd-10",
                               "code": row["kode_icd"],
                               "display": row["nama_diagnosis"],
                           }]},
                           "encounter": {
                               "reference": f"Encounter/E-{row['kunjungan_id']:04d}"
                           },
                       }} for row in rows])

    @app.route("/api/medication-requests", methods=["GET"])
    def api_medication_requests():
        require_remote_role(
            "clinic_staff", "doctor", "nutritionist", "nurse",
            "pharmacist", "medical_records",
        )
        scope = ""
        parameters = ()
        if app.config["REMOTE_MODE"] and g.get("user_role") == "doctor":
            scope = " AND k.doctor_name=?"
            parameters = (
                g.auth_claims["app_metadata"]["doctor_name"],
            )
        con = open_db()
        rows = con.execute(
            """SELECT r.id, r.kunjungan_id, r.nomor_resep, r.tanggal,
                      r.status, r.dibuat_oleh, r.dibuat_pada,
                      d.id AS detail_id, d.kode_obat, d.jumlah, d.dosis,
                      d.frekuensi, d.aturan_pakai, o.nama_obat, o.kekuatan,
                      o.satuan, k.pasien_id
               FROM resep r
               JOIN kunjungan k ON k.id=r.kunjungan_id
               JOIN detail_resep d ON d.resep_id=r.id
               JOIN obat o ON o.kode_obat=d.kode_obat
               WHERE 1=1""" + scope + """
               ORDER BY r.id DESC, d.id""",
            parameters,
        ).fetchall()
        con.close()

        status_map = {
            "dikirim": "active",
            "sedang_disiapkan": "active",
            "diserahkan": "completed",
        }
        entries = []
        for row in rows:
            try:
                dose_value = float(row["dosis"])
            except (TypeError, ValueError):
                dose_value = None
            authored_on = row["dibuat_pada"] or row["tanggal"]
            if hasattr(authored_on, "isoformat"):
                authored_on = authored_on.isoformat()
            dosage = {
                "text": row["aturan_pakai"],
                "timing": {
                    "repeat": {
                        "frequency": row["frekuensi"],
                        "period": 1,
                        "periodUnit": "d",
                    }
                },
            }
            if dose_value is not None and isfinite(dose_value):
                dosage["doseAndRate"] = [{
                    "doseQuantity": {
                        "value": dose_value,
                        "unit": row["satuan"],
                    }
                }]
            entries.append({"resource": {
                "resourceType": "MedicationRequest",
                "id": f"MR-{row['id']:04d}-{row['detail_id']:04d}",
                "status": status_map.get(row["status"], "unknown"),
                "intent": "order",
                "identifier": [{
                    "system": "https://siraja-rme.local/Prescription",
                    "value": row["nomor_resep"],
                }],
                "medicationCodeableConcept": {
                    "coding": [{
                        "system": "https://siraja-rme.local/CodeSystem/obat",
                        "code": row["kode_obat"],
                        "display": f"{row['nama_obat']} {row['kekuatan']}",
                    }],
                    "text": f"{row['nama_obat']} {row['kekuatan']}",
                },
                "subject": {"reference": f"Patient/{row['pasien_id']}"},
                "encounter": {
                    "reference": f"Encounter/E-{row['kunjungan_id']:04d}"
                },
                "requester": {"display": row["dibuat_oleh"]},
                "authoredOn": authored_on,
                "dosageInstruction": [dosage],
                "dispenseRequest": {
                    "quantity": {
                        "value": row["jumlah"],
                        "unit": row["satuan"],
                    }
                },
            }})
        return jsonify(
            resourceType="Bundle",
            type="searchset",
            total=len(entries),
            entry=entries,
        )
