import json
import re
from uuid import UUID

from flask import abort, flash, g, redirect, render_template, request, url_for

from .auth import (
    MANAGED_ROLE_LABELS,
    ROLE_ACCESS_DESCRIPTIONS,
    SupabaseAuthError,
    admin_api_request,
    send_password_reset,
)
from .models import db_pipeline, get_db, open_scoped_db


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_MAX_LENGTH = 150
PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9 .()-]{5,19}$")


def register_user_management_routes(app):
    def require_admin():
        if not app.config["REMOTE_MODE"]:
            abort(404)
        if g.get("user_role") != "admin":
            abort(403)

    def open_db(autocommit=False):
        previous = getattr(g, "_db_autocommit", False)
        g._db_autocommit = autocommit
        try:
            return get_db(app.config["DATABASE"], g.get("auth_claims"))
        finally:
            g._db_autocommit = previous

    def get_doctor_names():
        con = open_db()
        try:
            return [
                row["nama"]
                for row in con.execute(
                    """SELECT DISTINCT nama
                       FROM tenaga_kesehatan
                       WHERE profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
                       ORDER BY nama"""
                ).fetchall()
            ]
        finally:
            con.close()

    def get_profile(user_id):
        con = open_db()
        try:
            return con.execute(
                """SELECT user_id::text AS user_id, email, username, phone,
                          display_name, role, unit, doctor_name, is_active,
                          created_at
                   FROM user_profiles
                   WHERE user_id=? AND role IS DISTINCT FROM 'patient'""",
                (str(user_id),),
            ).fetchone()
        finally:
            con.close()

    def active_admin_count():
        con = open_db()
        try:
            return con.execute(
                """SELECT COUNT(*) AS total FROM user_profiles
                   WHERE role='admin' AND is_active=true"""
            ).fetchone()["total"]
        finally:
            con.close()

    def render_user_list(error=None, status=200):
        con = open_db(autocommit=True)
        try:
            with db_pipeline(con):
                users_cursor = con.execute(
                    """SELECT user_id::text AS user_id, email, username, phone,
                              display_name, role, unit, doctor_name, is_active,
                              created_at
                       FROM user_profiles
                       WHERE role IS DISTINCT FROM 'patient'
                       ORDER BY display_name, email"""
                )
                doctors_cursor = con.execute(
                    """SELECT DISTINCT nama
                       FROM tenaga_kesehatan
                       WHERE profesi IN ('Dokter', 'Dokter Gigi', 'Dokter KIA')
                       ORDER BY nama"""
                )
                users = users_cursor.fetchall()
                doctor_names = [row["nama"] for row in doctors_cursor.fetchall()]
        finally:
            con.close()
        role_counts = {
            role: sum(1 for user in users if user["role"] == role)
            for role in MANAGED_ROLE_LABELS
        }
        role_counts["unassigned"] = sum(
            1 for user in users if user["role"] == "unassigned"
        )
        return render_template(
            "admin_users.html",
            users=users,
            roles=MANAGED_ROLE_LABELS,
            doctor_names=doctor_names,
            role_access_descriptions=ROLE_ACCESS_DESCRIPTIONS,
            role_counts=role_counts,
            service_role_configured=bool(
                app.config.get("SUPABASE_SERVICE_ROLE_KEY")
            ),
            error=error,
        ), status

    def log_user_management_event(action, target_user_id, email, details):
        con = open_db()
        try:
            con.execute(
                """INSERT INTO user_management_audit
                   (actor_id, target_user_id, action, target_email, details)
                   VALUES (?::uuid, ?::uuid, ?, ?, ?::jsonb)""",
                (
                    str(g.user_id),
                    str(target_user_id) if target_user_id else None,
                    action,
                    email,
                    json.dumps(details),
                ),
            )
            con.commit()
        finally:
            con.close()

    def find_user(user_id):
        profile = get_profile(user_id)
        if not profile:
            abort(404)
        return profile

    def is_last_active_admin(profile):
        return (
            profile["role"] == "admin"
            and profile["is_active"]
            and active_admin_count() <= 1
        )

    def handle_admin_error(error):
        flash(str(error), "error")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users")
    def admin_users():
        require_admin()
        return render_user_list()

    @app.route("/admin/users", methods=["POST"])
    def admin_create_user():
        require_admin()
        email = request.form.get("email", "").strip().lower()
        username = request.form.get("username", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "")
        unit = request.form.get("unit", "").strip()
        status = request.form.get("status", "active")
        doctor_name = request.form.get("doctor_name", "").strip()
        if status not in {"active", "inactive"}:
            return render_user_list("Status akun tidak valid.", 400)

        if len(email) > 320 or not EMAIL_PATTERN.fullmatch(email):
            return render_user_list("Alamat email tidak valid.", 400)
        if not username or len(username) > USERNAME_MAX_LENGTH:
            return render_user_list(
                "Username wajib diisi dan maksimal 150 karakter.", 400
            )
        if phone and not PHONE_PATTERN.fullmatch(phone):
            return render_user_list("Nomor telepon tidak valid.", 400)
        if not display_name or len(display_name) > 150:
            return render_user_list("Nama pengguna wajib diisi.", 400)
        if len(password) < 8 or len(password) > 128:
            return render_user_list(
                "Kata sandi sementara harus terdiri dari 8 sampai 128 karakter.", 400
            )
        if len(unit) > 120:
            return render_user_list("Nama unit/bagian maksimal 120 karakter.", 400)
        if role not in MANAGED_ROLE_LABELS:
            return render_user_list("Peran pengguna tidak valid.", 400)
        if role == "doctor" and not doctor_name:
            return render_user_list("Nama dokter wajib diisi untuk akun Dokter.", 400)
        if role == "doctor" and doctor_name not in get_doctor_names():
            return render_user_list(
                "Pilih nama Dokter yang terdaftar pada data tenaga kesehatan.", 400
            )

        app_metadata = {"role": role}
        if role == "doctor":
            app_metadata["doctor_name"] = doctor_name
        try:
            created_user = admin_api_request(
                app,
                "admin/users",
                method="POST",
                body={
                    "email": email,
                    "password": password,
                    "email_confirm": True,
                    "user_metadata": {
                        "full_name": display_name,
                        "username": username,
                        "phone": phone,
                        "unit": unit,
                    },
                    "app_metadata": app_metadata,
                },
            )
            if status == "inactive":
                created_user_id = created_user.get("id")
                if not created_user_id:
                    return handle_admin_error(
                        SupabaseAuthError(
                            "Akun dibuat, tetapi ID akun tidak diterima untuk menonaktifkannya.",
                            502,
                        )
                    )
                try:
                    admin_api_request(
                        app,
                        f"admin/users/{created_user_id}",
                        method="PUT",
                        body={"ban_duration": "876000h"},
                    )
                except SupabaseAuthError as disable_error:
                    try:
                        admin_api_request(
                            app,
                            f"admin/users/{created_user_id}",
                            method="DELETE",
                        )
                    except SupabaseAuthError as rollback_error:
                        return handle_admin_error(
                            SupabaseAuthError(
                                "Akun sempat dibuat dan gagal dinonaktifkan; "
                                f"penghapusan rollback juga gagal: {rollback_error}",
                                502,
                            )
                        )
                    return handle_admin_error(disable_error)
        except SupabaseAuthError as exc:
            return handle_admin_error(exc)

        log_user_management_event(
            "user_created",
            created_user.get("id"),
            email,
            {"username": username, "role": role, "status": status},
        )
        flash("Akun pengguna berhasil dibuat.", "success")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<uuid:user_id>/update", methods=["POST"])
    def admin_update_user(user_id: UUID):
        require_admin()
        profile = find_user(user_id)
        email = request.form.get("email", "").strip().lower()
        username = request.form.get("username", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        display_name = request.form.get("display_name", "").strip()
        role = request.form.get("role", "")
        unit = request.form.get("unit", "").strip()
        status = request.form.get("status", "")
        doctor_name = request.form.get("doctor_name", "").strip()
        new_password = request.form.get("new_password", "")
        confirm_password = request.form.get("confirm_password", "")

        if status not in {"active", "inactive"}:
            return render_user_list("Status akun tidak valid.", 400)
        if len(email) > 320 or not EMAIL_PATTERN.fullmatch(email):
            return render_user_list("Alamat email tidak valid.", 400)
        if not username or len(username) > USERNAME_MAX_LENGTH:
            return render_user_list(
                "Username wajib diisi dan maksimal 150 karakter.", 400
            )
        if phone and not PHONE_PATTERN.fullmatch(phone):
            return render_user_list("Nomor telepon tidak valid.", 400)
        if not display_name or len(display_name) > 150:
            return render_user_list("Nama pengguna wajib diisi.", 400)
        if len(unit) > 120:
            return render_user_list("Nama unit/bagian maksimal 120 karakter.", 400)
        if new_password or confirm_password:
            if len(new_password) < 8 or len(new_password) > 128:
                return render_user_list(
                    "Password baru harus terdiri dari 8 sampai 128 karakter.", 400
                )
            if new_password != confirm_password:
                return render_user_list("Konfirmasi password baru tidak cocok.", 400)
        if role not in MANAGED_ROLE_LABELS:
            return render_user_list("Peran pengguna tidak valid.", 400)
        if role == "doctor" and not doctor_name:
            return render_user_list("Nama dokter wajib diisi untuk akun Dokter.", 400)
        if role == "doctor" and doctor_name not in get_doctor_names():
            return render_user_list(
                "Pilih nama Dokter yang terdaftar pada data tenaga kesehatan.", 400
            )
        if str(user_id) == str(g.user_id) and role != "admin":
            return handle_admin_error("Admin tidak dapat mengubah peran akunnya sendiri.")
        if profile["role"] == "admin" and profile["is_active"]:
            is_demoting_or_disabling = role != "admin" or status != "active"
            if is_demoting_or_disabling and active_admin_count() <= 1:
                return handle_admin_error(
                    "Tidak dapat menonaktifkan atau menghapus peran Admin terakhir."
                )
        if str(user_id) == str(g.user_id) and status != "active":
            return handle_admin_error("Admin tidak dapat menonaktifkan akunnya sendiri.")

        app_metadata = {"role": role}
        if role == "doctor":
            app_metadata["doctor_name"] = doctor_name
        try:
            update_payload = {
                "email": email,
                "email_confirm": True,
                "user_metadata": {
                    "full_name": display_name,
                    "username": username,
                    "phone": phone,
                    "unit": unit,
                },
                "app_metadata": app_metadata,
                "ban_duration": (
                    "none" if status == "active" else "876000h"
                ),
            }
            if new_password:
                update_payload["password"] = new_password
            admin_api_request(
                app,
                f"admin/users/{user_id}",
                method="PUT",
                body=update_payload,
            )
        except SupabaseAuthError as exc:
            return handle_admin_error(exc)

        log_user_management_event(
            "user_updated",
            user_id,
            email,
            {
                "username": username,
                "role": role,
                "unit": unit,
                "status": status,
                "password_changed": bool(new_password),
            },
        )
        flash(
            "Data pengguna dan password berhasil diperbarui."
            if new_password
            else "Data pengguna berhasil diperbarui.",
            "success",
        )
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<uuid:user_id>/reset-password", methods=["POST"])
    def admin_reset_password(user_id: UUID):
        require_admin()
        profile = find_user(user_id)
        if not profile["is_active"]:
            return handle_admin_error(
                "Aktifkan akun sebelum mengirim tautan reset password."
            )
        if not profile["email"]:
            return handle_admin_error(
                "Akun ini belum memiliki alamat email untuk reset password."
            )
        try:
            send_password_reset(app, profile["email"])
        except SupabaseAuthError as exc:
            return handle_admin_error(exc)

        log_user_management_event(
            "password_reset_requested",
            user_id,
            profile["email"],
            {},
        )
        flash(
            "Tautan reset password telah dikirim ke alamat email pengguna.",
            "success",
        )
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<uuid:user_id>/status", methods=["POST"])
    def admin_update_user_status(user_id: UUID):
        require_admin()
        profile = find_user(user_id)
        action = request.form.get("action", "")
        if action not in {"activate", "deactivate"}:
            abort(400)
        if str(user_id) == str(g.user_id) and action == "deactivate":
            return handle_admin_error("Admin tidak dapat menonaktifkan akunnya sendiri.")
        if action == "deactivate" and is_last_active_admin(profile):
            return handle_admin_error("Tidak dapat menonaktifkan Admin terakhir.")

        try:
            admin_api_request(
                app,
                f"admin/users/{user_id}",
                method="PUT",
                body={
                    "ban_duration": "none" if action == "activate" else "876000h"
                },
            )
        except SupabaseAuthError as exc:
            return handle_admin_error(exc)

        log_user_management_event(
            "user_activated" if action == "activate" else "user_deactivated",
            user_id,
            profile["email"],
            {},
        )
        flash("Status akun berhasil diperbarui.", "success")
        return redirect(url_for("admin_users"))

    @app.route("/admin/users/<uuid:user_id>/delete", methods=["POST"])
    def admin_delete_user(user_id: UUID):
        require_admin()
        profile = find_user(user_id)
        if str(user_id) == str(g.user_id):
            return handle_admin_error("Admin tidak dapat menghapus akunnya sendiri.")
        if is_last_active_admin(profile):
            return handle_admin_error("Tidak dapat menghapus Admin terakhir.")

        try:
            admin_api_request(app, f"admin/users/{user_id}", method="DELETE")
        except SupabaseAuthError as exc:
            return handle_admin_error(exc)

        log_user_management_event(
            "user_deleted",
            user_id,
            profile["email"],
            {"role": profile["role"]},
        )
        flash("Akun pengguna berhasil dihapus.", "success")
        return redirect(url_for("admin_users"))
