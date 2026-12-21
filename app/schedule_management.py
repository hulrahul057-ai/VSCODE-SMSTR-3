from datetime import time
import json

from flask import abort, flash, g, redirect, render_template, request, url_for

from .models import PostgresConnection, get_db


PRACTICE_DAYS = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
DOCTOR_TYPES = ("Dokter Umum", "Dokter Gigi", "Dokter KIA")


def register_schedule_routes(app):
    def require_schedule_access():
        if app.config["REMOTE_MODE"] and g.get("user_role") not in ("admin", "clinic_staff"):
            abort(403)

    def require_admin():
        if app.config["REMOTE_MODE"] and g.get("user_role") != "admin":
            abort(403)

    def open_db(autocommit=False):
        previous = getattr(g, "_db_autocommit", False)
        g._db_autocommit = autocommit
        try:
            return get_db(app.config["DATABASE"], g.get("auth_claims"))
        finally:
            g._db_autocommit = previous

    def format_time(value):
        if hasattr(value, "strftime"):
            return value.strftime("%H:%M")
        return str(value)[:5]

    def schedule_columns(con):
        if isinstance(con, PostgresConnection):
            rows = con.execute(
                """SELECT column_name FROM information_schema.columns
                   WHERE table_schema='latihan' AND table_name='jadwal_praktik'"""
            ).fetchall()
            return {row["column_name"] for row in rows}
        return {row["name"] for row in con.execute("PRAGMA table_info(jadwal_praktik)").fetchall()}

    def table_exists(con, table_name):
        if isinstance(con, PostgresConnection):
            row = con.execute(
                """SELECT 1 FROM information_schema.tables
                   WHERE table_schema='latihan' AND table_name=?""",
                (table_name,),
            ).fetchone()
            return bool(row)
        row = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        return bool(row)

    def get_schedule_rows(con, filters):
        query = """
            SELECT j.*, n.nama AS nama_dokter, n.profesi, n.no_str, n.kode_dokter,
                   p.nama_poli
            FROM jadwal_praktik j
            JOIN tenaga_kesehatan n ON n.id_nakes=j.id_nakes
            JOIN poli p ON p.kode_poli=j.kode_poli
            WHERE 1=1
        """
        params = []
        if filters.get("q"):
            query += " AND LOWER(n.nama) LIKE ?"
            params.append("%" + filters["q"].lower() + "%")
        if filters.get("poli"):
            query += " AND j.kode_poli=?"
            params.append(filters["poli"])
        if filters.get("jenis"):
            query += " AND j.jenis_dokter=?"
            params.append(filters["jenis"])
        if filters.get("hari"):
            query += " AND j.hari=?"
            params.append(filters["hari"])
        if filters.get("status"):
            query += " AND j.status=?"
            params.append(filters["status"])
        query += " ORDER BY CASE j.hari "
        for index, day in enumerate(PRACTICE_DAYS, start=1):
            query += f"WHEN '{day}' THEN {index} "
        query += "ELSE 8 END, j.jam_mulai, n.nama"
        rows = [dict(row) for row in con.execute(query, tuple(params)).fetchall()]
        for row in rows:
            row["jam_mulai"] = format_time(row["jam_mulai"])
            row["jam_selesai"] = format_time(row["jam_selesai"])
        return rows

    def render_schedule_page(error=None, status=200):
        try:
            con = open_db(autocommit=True)
        except Exception as exc:
            app.logger.exception("Gagal membuka database jadwal dokter")
            return render_template(
                "admin_schedules.html",
                doctors=[],
                clinics=[],
                schedules=[],
                practice_days=PRACTICE_DAYS,
                doctor_types=DOCTOR_TYPES,
                filters={},
                can_manage_schedules=not app.config["REMOTE_MODE"] or g.get("user_role") == "admin",
                error="Data jadwal belum dapat dimuat. Jalankan migrasi database terbaru atau periksa koneksi Supabase.",
            ), 500
        try:
            columns = schedule_columns(con)
            doctors = con.execute(
                """SELECT id_nakes, nama, profesi, no_str, kode_dokter
                   FROM tenaga_kesehatan
                   WHERE profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
                   ORDER BY nama"""
            ).fetchall()
            clinics = con.execute(
                "SELECT kode_poli, nama_poli FROM poli ORDER BY nama_poli"
            ).fetchall()
            filters = {
                "q": request.values.get("q", "").strip(),
                "poli": request.values.get("poli", "").strip(),
                "jenis": request.values.get("jenis", "").strip(),
                "hari": request.values.get("hari", "").strip(),
                "status": request.values.get("status", "").strip(),
            }
            if "jenis_dokter" not in columns:
                schedules = [
                    dict(row) for row in con.execute(
                        """SELECT j.id_jadwal, j.hari, j.jam_mulai, j.jam_selesai,
                                  n.nama AS nama_dokter, n.profesi, n.no_str, n.kode_dokter,
                                  p.nama_poli, 'Aktif' AS status,
                                  15 AS durasi_pelayanan, 40 AS kuota_pasien,
                                  '' AS jenis_dokter, '' AS keterangan, '' AS ruang_praktik
                           FROM jadwal_praktik j
                           JOIN tenaga_kesehatan n ON n.id_nakes=j.id_nakes
                           JOIN poli p ON p.kode_poli=j.kode_poli
                           ORDER BY j.hari, j.jam_mulai, n.nama"""
                    ).fetchall()
                ]
            else:
                schedules = get_schedule_rows(con, filters)
        finally:
            con.close()
        for schedule in schedules:
            schedule["jam_mulai"] = format_time(schedule["jam_mulai"])
            schedule["jam_selesai"] = format_time(schedule["jam_selesai"])
        return render_template(
            "admin_schedules.html",
            doctors=doctors,
            clinics=clinics,
            schedules=schedules,
            practice_days=PRACTICE_DAYS,
            doctor_types=DOCTOR_TYPES,
            filters=filters if "filters" in locals() else {},
            can_manage_schedules=not app.config["REMOTE_MODE"] or g.get("user_role") == "admin",
            error=error,
        ), status

    @app.route("/admin/schedules")
    def admin_schedules():
        require_schedule_access()
        return render_schedule_page()

    def validate_schedule(con, data, schedule_id=None):
        columns = schedule_columns(con)
        try:
            doctor_id = int(data.get("id_nakes", ""))
            start = time.fromisoformat(data.get("jam_mulai", ""))
            end = time.fromisoformat(data.get("jam_selesai", ""))
            duration = int(data.get("durasi_pelayanan", "15"))
            quota = int(data.get("kuota_pasien", "40"))
        except (TypeError, ValueError):
            return None, "Pilih dokter, jam praktik, durasi, dan kuota yang valid."
        if start >= end:
            return None, "Jam selesai harus lebih besar daripada jam mulai."
        if duration <= 0:
            return None, "Durasi pelayanan harus lebih dari nol menit."
        if quota <= 0:
            return None, "Kuota pasien harus berupa angka positif."
        day = data.get("hari", "").strip()
        if day not in PRACTICE_DAYS:
            return None, "Hari praktik tidak valid."
        doctor_type = data.get("jenis_dokter", "Dokter Umum").strip()
        if doctor_type not in DOCTOR_TYPES:
            doctor_type = "Dokter Umum"
        status = data.get("status", "Aktif").strip()
        if status not in ("Aktif", "Nonaktif"):
            status = "Aktif"
        doctor = con.execute(
            """SELECT id_nakes FROM tenaga_kesehatan
               WHERE id_nakes=? AND profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')""",
            (doctor_id,),
        ).fetchone()
        if not doctor:
            return None, "Dokter tidak ditemukan pada data tenaga kesehatan."
        clinic_code = data.get("kode_poli", "").strip()
        if not con.execute("SELECT 1 FROM poli WHERE kode_poli=?", (clinic_code,)).fetchone():
            return None, "Poli tidak ditemukan."
        start_value = start if isinstance(con, PostgresConnection) else start.strftime("%H:%M:%S")
        end_value = end if isinstance(con, PostgresConnection) else end.strftime("%H:%M:%S")
        params = (doctor_id, day, end_value, start_value)
        overlap_query = """SELECT 1 FROM jadwal_praktik
                           WHERE id_nakes=? AND hari=?"""
        if "status" in columns:
            overlap_query += " AND status='Aktif'"
        overlap_query += " AND jam_mulai < ? AND jam_selesai > ?"
        if schedule_id:
            overlap_query += " AND id_jadwal<>?"
            params += (schedule_id,)
        if con.execute(overlap_query, params).fetchone():
            return None, "Jadwal dokter bertabrakan dengan jadwal lain pada hari tersebut."

        room = data.get("ruang_praktik", "").strip()
        if "ruang_praktik" in columns:
            room_params = (day, room, end_value, start_value)
            room_query = """SELECT 1 FROM jadwal_praktik
                            WHERE hari=? AND status='Aktif' AND ruang_praktik<>''"""
            if room:
                room_query += " AND LOWER(TRIM(ruang_praktik))=LOWER(?)"
            else:
                room_query += " AND 1=0"
            room_query += " AND jam_mulai < ? AND jam_selesai > ?"
            if schedule_id:
                room_query += " AND id_jadwal<>?"
                room_params += (schedule_id,)
            if room and con.execute(room_query, room_params).fetchone():
                return None, "Jadwal bertabrakan dengan jadwal dokter lain pada ruang praktik yang sama."

        return {
            "id_nakes": doctor_id, "kode_poli": clinic_code, "hari": day,
            "jam_mulai": start_value, "jam_selesai": end_value,
            "jenis_dokter": doctor_type, "durasi_pelayanan": duration,
            "kuota_pasien": quota, "status": status,
            "keterangan": data.get("keterangan", "").strip(),
            "ruang_praktik": room,
        }, None

    @app.route("/admin/schedules", methods=["POST"])
    def admin_add_schedule():
        require_admin()
        try:
            con = open_db()
        except Exception:
            app.logger.exception("Gagal membuka database saat menambah jadwal")
            return render_schedule_page(
                "Jadwal gagal disimpan. Periksa koneksi dan migrasi database Supabase.",
                500,
            )
        try:
            columns = schedule_columns(con)
            if "jenis_dokter" not in columns:
                # Lokasi lama tetap dapat menambah jadwal dasar; migrasi akan menambah kolom lengkap.
                try:
                    doctor_id = int(request.form["id_nakes"])
                    start = time.fromisoformat(request.form["jam_mulai"])
                    end = time.fromisoformat(request.form["jam_selesai"])
                except (KeyError, ValueError):
                    return render_schedule_page("Pilih dokter dan jam praktik yang valid.", 400)
                day = request.form.get("hari", "")
                clinic_code = request.form.get("kode_poli", "")
                if start >= end:
                    return render_schedule_page("Jam selesai harus lebih besar daripada jam mulai.", 400)
                start_value = start if isinstance(con, PostgresConnection) else start.strftime("%H:%M:%S")
                end_value = end if isinstance(con, PostgresConnection) else end.strftime("%H:%M:%S")
                con.execute(
                    """INSERT INTO jadwal_praktik (id_nakes,kode_poli,hari,jam_mulai,jam_selesai)
                       VALUES (?, ?, ?, ?, ?)""",
                    (doctor_id, clinic_code, day, start_value, end_value),
                )
                con.commit()
            else:
                payload, error = validate_schedule(con, request.form)
                if error:
                    return render_schedule_page(error, 400)
                con.execute(
                    """INSERT INTO jadwal_praktik
                       (id_nakes,kode_poli,hari,jam_mulai,jam_selesai,jenis_dokter,
                        durasi_pelayanan,kuota_pasien,status,keterangan,ruang_praktik)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        payload["id_nakes"], payload["kode_poli"], payload["hari"],
                        payload["jam_mulai"], payload["jam_selesai"], payload["jenis_dokter"],
                        payload["durasi_pelayanan"], payload["kuota_pasien"], payload["status"],
                        payload["keterangan"], payload["ruang_praktik"],
                    ),
                )
                con.commit()
        except Exception:
            con.rollback()
            app.logger.exception("Gagal menyimpan jadwal praktik")
            return render_schedule_page(
                "Jadwal gagal disimpan. Periksa data dan migrasi database.",
                500,
            )
        finally:
            con.close()
        flash("Jadwal praktik berhasil ditambahkan.", "success")
        return redirect(url_for("admin_schedules"))

    @app.route("/admin/schedules/<int:schedule_id>/edit", methods=["POST"])
    def admin_edit_schedule(schedule_id):
        require_admin()
        con = open_db()
        try:
            columns = schedule_columns(con)
            payload, error = validate_schedule(con, request.form, schedule_id)
            if error:
                return render_schedule_page(error, 400)
            old = con.execute(
                "SELECT * FROM jadwal_praktik WHERE id_jadwal=?", (schedule_id,)
            ).fetchone()
            if not old:
                abort(404)
            if "jenis_dokter" in columns:
                con.execute(
                    """UPDATE jadwal_praktik SET id_nakes=?, kode_poli=?, hari=?,
                       jam_mulai=?, jam_selesai=?, jenis_dokter=?, durasi_pelayanan=?,
                       kuota_pasien=?, status=?, keterangan=?, ruang_praktik=?,
                       updated_at=CURRENT_TIMESTAMP
                       WHERE id_jadwal=?""",
                    (
                        payload["id_nakes"], payload["kode_poli"], payload["hari"],
                        payload["jam_mulai"], payload["jam_selesai"], payload["jenis_dokter"],
                        payload["durasi_pelayanan"], payload["kuota_pasien"], payload["status"],
                        payload["keterangan"], payload["ruang_praktik"], schedule_id,
                    ),
                )
            else:
                con.execute(
                    """UPDATE jadwal_praktik SET id_nakes=?, kode_poli=?, hari=?,
                       jam_mulai=?, jam_selesai=? WHERE id_jadwal=?""",
                    (
                        payload["id_nakes"], payload["kode_poli"], payload["hari"],
                        payload["jam_mulai"], payload["jam_selesai"], schedule_id,
                    ),
                )
            if table_exists(con, "riwayat_jadwal"):
                con.execute(
                    """INSERT INTO riwayat_jadwal (id_jadwal,aksi,nilai_lama,nilai_baru)
                       VALUES (?, 'edit', ?, ?)""",
                    (
                        schedule_id,
                        json.dumps(dict(old), ensure_ascii=False, default=str),
                        json.dumps(payload, ensure_ascii=False, default=str),
                    ),
                )
            con.commit()
        finally:
            con.close()
        flash("Jadwal praktik berhasil diperbarui.", "success")
        return redirect(url_for("admin_schedules"))

    @app.route("/admin/schedules/<int:schedule_id>/toggle", methods=["POST"])
    def admin_toggle_schedule(schedule_id):
        require_admin()
        con = open_db()
        try:
            columns = schedule_columns(con)
            if "status" not in columns:
                flash("Jalankan migrasi Supabase terbaru sebelum mengubah status jadwal.", "error")
                return redirect(url_for("admin_schedules"))
            row = con.execute(
                "SELECT status FROM jadwal_praktik WHERE id_jadwal=?", (schedule_id,)
            ).fetchone()
            if not row:
                abort(404)
            new_status = "Nonaktif" if row["status"] == "Aktif" else "Aktif"
            con.execute(
                "UPDATE jadwal_praktik SET status=?, updated_at=CURRENT_TIMESTAMP WHERE id_jadwal=?",
                (new_status, schedule_id),
            )
            con.execute(
                """INSERT INTO riwayat_jadwal (id_jadwal,aksi,nilai_lama,nilai_baru)
                   VALUES (?, 'status', ?, ?)""",
                (schedule_id, row["status"], new_status),
            )
            con.commit()
        finally:
            con.close()
        flash("Status jadwal berhasil diubah.", "success")
        return redirect(url_for("admin_schedules"))

    @app.route("/admin/schedules/<int:schedule_id>/duplicate", methods=["POST"])
    def admin_duplicate_schedule(schedule_id):
        require_admin()
        con_check = open_db()
        try:
            duplicate_columns = schedule_columns(con_check)
        finally:
            con_check.close()
        if "jenis_dokter" not in duplicate_columns:
            flash("Jalankan migrasi Supabase terbaru sebelum menduplikasi jadwal.", "error")
            return redirect(url_for("admin_schedules"))
        target_day = request.form.get("hari", "").strip()
        if target_day not in PRACTICE_DAYS:
            flash("Hari duplikasi tidak valid.", "error")
            return redirect(url_for("admin_schedules"))
        con = open_db()
        try:
            old = con.execute(
                "SELECT * FROM jadwal_praktik WHERE id_jadwal=?", (schedule_id,)
            ).fetchone()
            if not old:
                abort(404)
            overlap = con.execute(
                """SELECT 1 FROM jadwal_praktik
                   WHERE id_nakes=? AND hari=? AND status='Aktif'
                     AND jam_mulai < ? AND jam_selesai > ?""",
                (old["id_nakes"], target_day, old["jam_selesai"], old["jam_mulai"]),
            ).fetchone()
            if overlap:
                flash("Duplikasi dibatalkan karena jadwal berbenturan.", "error")
                return redirect(url_for("admin_schedules"))
            con.execute(
                """INSERT INTO jadwal_praktik
                   (id_nakes,kode_poli,hari,jam_mulai,jam_selesai,jenis_dokter,
                    durasi_pelayanan,kuota_pasien,status,keterangan,ruang_praktik)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    old["id_nakes"], old["kode_poli"], target_day, old["jam_mulai"],
                    old["jam_selesai"], old["jenis_dokter"], old["durasi_pelayanan"],
                    old["kuota_pasien"], old["status"], old["keterangan"], old["ruang_praktik"],
                ),
            )
            con.commit()
        finally:
            con.close()
        flash("Jadwal berhasil diduplikasi.", "success")
        return redirect(url_for("admin_schedules"))

    @app.route("/admin/schedules/<int:schedule_id>/libur", methods=["POST"])
    def admin_schedule_leave(schedule_id):
        require_admin()
        tanggal = request.form.get("tanggal", "").strip()
        jenis = request.form.get("jenis", "Libur").strip()
        keterangan = request.form.get("keterangan", "").strip()
        if not tanggal:
            flash("Tanggal perubahan jadwal wajib diisi.", "error")
            return redirect(url_for("admin_schedules"))
        con = open_db()
        try:
            if not table_exists(con, "jadwal_perubahan"):
                flash("Jalankan migrasi Supabase terbaru sebelum mengatur jadwal libur.", "error")
                return redirect(url_for("admin_schedules"))
            con.execute(
                """INSERT INTO jadwal_perubahan
                   (id_jadwal,tanggal,jenis,jam_mulai,jam_selesai,keterangan)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    schedule_id, tanggal, jenis,
                    request.form.get("jam_mulai") or None,
                    request.form.get("jam_selesai") or None,
                    keterangan,
                ),
            )
            con.commit()
        finally:
            con.close()
        flash("Perubahan jadwal dokter berhasil disimpan.", "success")
        return redirect(url_for("admin_schedules"))

    @app.route("/admin/schedules/<int:schedule_id>/delete", methods=["POST"])
    def admin_delete_schedule(schedule_id):
        require_admin()
        con = open_db()
        try:
            schedule = con.execute(
                "SELECT id_jadwal FROM jadwal_praktik WHERE id_jadwal=?",
                (schedule_id,),
            ).fetchone()
            if not schedule:
                abort(404)
            if table_exists(con, "jadwal_perubahan"):
                con.execute("DELETE FROM jadwal_perubahan WHERE id_jadwal=?", (schedule_id,))
            if table_exists(con, "riwayat_jadwal"):
                con.execute(
                    """INSERT INTO riwayat_jadwal (id_jadwal,aksi,nilai_lama)
                       VALUES (?, 'hapus', ?)""",
                    (schedule_id, str(schedule_id)),
                )
            con.execute("DELETE FROM jadwal_praktik WHERE id_jadwal=?", (schedule_id,))
            con.commit()
        finally:
            con.close()
        flash("Jadwal praktik berhasil dihapus.", "success")
        return redirect(url_for("admin_schedules"))
