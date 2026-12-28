import hmac
import json
import secrets
import socket
import time
from urllib.parse import quote

import requests
from flask import abort, flash, g, redirect, render_template, request, session, url_for
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.poolmanager import PoolManager, ProxyManager


ROLE_LABELS = {
    "admin": "Admin",
    "clinic_staff": "Staf/Pendaftaran",
    "doctor": "Dokter",
    "nurse": "Perawat",
    "pharmacist": "Farmasi",
    "billing": "Billing",
    "lab_technician": "Petugas Laboratorium",
    "medical_records": "Rekam Medis",
    "nutritionist": "Nutrision/Ahli Gizi",
    "patient": "Pasien",
}
VALID_APP_ROLES = set(ROLE_LABELS)
MANAGED_ROLE_LABELS = {
    role: label for role, label in ROLE_LABELS.items() if role != "patient"
}
ROLE_ACCESS_DESCRIPTIONS = {
    "admin": "Akses seluruh modul, audit, serta pembuatan dan pengaturan akun.",
    "clinic_staff": "Pendaftaran dan koreksi pasien/kunjungan, pembayaran melalui Billing, laporan, dan audit; tidak mengisi pemeriksaan, diagnosis, atau resep.",
    "doctor": "Melihat pasien dan kunjungan yang ditugaskan, mengisi pemeriksaan, diagnosis, dan resep.",
    "nurse": "Melihat antrean dan riwayat pasien, mengisi SOAP, tanda vital, serta skrining.",
    "pharmacist": "Melihat resep dan mengonfirmasi penyerahan obat; tidak mengubah resep atau pembayaran.",
    "billing": "Melihat tagihan dan riwayat transaksi serta mencatat pembayaran; tanpa akses modul klinis.",
    "lab_technician": "Memproses permintaan pemeriksaan laboratorium dan mencatat hasil untuk kunjungan terkait.",
    "medical_records": "Akses baca-saja ke daftar pasien dan riwayat klinis.",
    "nutritionist": "Dashboard poli gizi dan pemeriksaan/skrining kunjungan poli gizi.",
}


class SupabaseAuthError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


class _IPv4PreferredHTTPSConnection(HTTPSConnection):
    def _new_conn(self):
        try:
            addresses = socket.getaddrinfo(
                self._dns_host, self.port, socket.AF_INET, socket.SOCK_STREAM
            )
        except OSError:
            return super()._new_conn()

        for family, socktype, proto, _, sockaddr in addresses:
            try:
                sock = socket.socket(family, socktype, proto)
                if isinstance(self.timeout, (int, float)):
                    sock.settimeout(self.timeout)
                if self.source_address:
                    sock.bind(self.source_address)
                sock.connect(sockaddr)
                for option in self.socket_options or ():
                    sock.setsockopt(*option)
                return sock
            except OSError:
                if "sock" in locals():
                    sock.close()
                    del sock
        return super()._new_conn()


class _IPv4PreferredHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = _IPv4PreferredHTTPSConnection


class _AuthPoolManager(PoolManager):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pool_classes_by_scheme = dict(self.pool_classes_by_scheme)
        self.pool_classes_by_scheme["https"] = _IPv4PreferredHTTPSConnectionPool


class _AuthProxyManager(ProxyManager):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.pool_classes_by_scheme = dict(self.pool_classes_by_scheme)
        self.pool_classes_by_scheme["https"] = _IPv4PreferredHTTPSConnectionPool


class _AuthHTTPAdapter(HTTPAdapter):
    proxy_manager_class = _AuthProxyManager

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block
        self.poolmanager = _AuthPoolManager(
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            **pool_kwargs,
        )


_auth_http_adapter = _AuthHTTPAdapter(
    pool_connections=2,
    pool_maxsize=4,
    pool_block=True,
)


def _auth_request(app, path, method="GET", body=None, access_token=None, api_key=None):
    headers = {
        "apikey": api_key or app.config["SUPABASE_ANON_KEY"],
        "Content-Type": "application/json",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    auth_url = app.config["SUPABASE_URL"].rstrip("/") + "/auth/v1/" + path
    request_session = requests.Session()
    try:
        prepared_request = request_session.prepare_request(
            requests.Request(method, auth_url, json=body, headers=headers)
        )
        request_settings = request_session.merge_environment_settings(
            prepared_request.url,
            {},
            False,
            None,
            None,
        )
        with _auth_http_adapter.send(
            prepared_request,
            timeout=10,
            **request_settings,
        ) as response:
            payload = response.content
            if response.status_code >= 400:
                if response.status_code not in {400, 401}:
                    app.logger.warning(
                        "Supabase Auth returned HTTP %s for %s",
                        response.status_code,
                        path.split("?", 1)[0],
                    )
                try:
                    error_payload = json.loads(payload)
                except json.JSONDecodeError:
                    error_payload = {}
                message = (
                    error_payload.get("msg")
                    or error_payload.get("message")
                    or "Permintaan autentikasi ditolak."
                )
                raise SupabaseAuthError(message, response.status_code)
            if not payload:
                return {}
            try:
                return json.loads(payload)
            except json.JSONDecodeError as exc:
                app.logger.warning(
                    "Supabase Auth returned invalid JSON for %s",
                    path.split("?", 1)[0],
                )
                raise SupabaseAuthError("Respons autentikasi tidak valid.", 502) from exc
    except requests.RequestException as exc:
        app.logger.warning(
            "Supabase Auth transport failed for %s (%s)",
            path.split("?", 1)[0],
            type(exc).__name__,
        )
        raise SupabaseAuthError("Layanan autentikasi tidak dapat dihubungi.", 503) from exc
    finally:
        request_session.cookies.clear()
        request_session.close()


def admin_api_request(app, path, method="GET", body=None):
    service_key = app.config.get("SUPABASE_SERVICE_ROLE_KEY", "")
    if not service_key:
        raise SupabaseAuthError(
            "SUPABASE_SERVICE_ROLE_KEY belum dikonfigurasi untuk manajemen pengguna.",
            503,
        )
    return _auth_request(
        app,
        path,
        method=method,
        body=body,
        access_token=service_key,
        api_key=service_key,
    )


def resolve_login_email(app, identifier):
    if "@" in identifier:
        return identifier

    if not app.config.get("SUPABASE_SERVICE_ROLE_KEY"):
        raise SupabaseAuthError(
            "Login dengan username memerlukan konfigurasi manajemen akun di server.",
            503,
        )

    page = 1
    page_size = 1000
    while True:
        result = admin_api_request(
            app, f"admin/users?page={page}&per_page={page_size}"
        )
        users = result.get("users") or []
        for user in users:
            metadata = user.get("user_metadata") or {}
            if (metadata.get("username") or "").casefold() == identifier.casefold():
                email = user.get("email")
                if email:
                    return email
        if len(users) < page_size:
            break
        page += 1

    raise SupabaseAuthError("Email/username atau kata sandi tidak sesuai.", 401)


def sign_in(app, identifier, password):
    return _auth_request(
        app,
        "token?grant_type=password",
        method="POST",
        body={"email": resolve_login_email(app, identifier), "password": password},
    )


def refresh_session(app, refresh_token):
    return _auth_request(
        app,
        "token?grant_type=refresh_token",
        method="POST",
        body={"refresh_token": refresh_token},
    )


def get_auth_user(app, access_token):
    return _auth_request(app, "user", access_token=access_token)


def sign_out(app, access_token):
    return _auth_request(app, "logout", method="POST", access_token=access_token)


def send_password_reset(app, email):
    body = {"email": email}
    redirect_url = app.config.get("SUPABASE_PASSWORD_RESET_REDIRECT_URL", "")
    path = "recover"
    if redirect_url:
        path += "?redirect_to=" + quote(redirect_url, safe="")
    return _auth_request(app, path, method="POST", body=body)


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def register_auth_routes(app):
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def authenticate_request():
        if not app.config["REMOTE_MODE"]:
            return None
        if request.endpoint in {"login", "forgot_password", "static"}:
            if request.endpoint == "forgot_password" and request.method == "POST":
                expected = session.get("csrf_token", "")
                supplied = (
                    request.form.get("csrf_token")
                    or request.headers.get("X-CSRF-Token", "")
                )
                if not expected or not hmac.compare_digest(expected, supplied):
                    abort(400)
            return None

        auth_session = session.get("supabase_session")
        if not auth_session:
            return _login_redirect()

        try:
            ttl = (
                0.0
                if (
                    app.config.get("TESTING")
                    and not app.config.get("AUTH_USER_CACHE_IN_TESTS")
                )
                else float(app.config.get("AUTH_USER_CACHE_TTL_SECONDS", 45) or 0)
            )
            now = time.time()
            expires_at = auth_session.get("expires_at")
            try:
                token_fresh = not expires_at or now < (float(expires_at) - 30.0)
            except (TypeError, ValueError):
                token_fresh = True
            verified_at = session.get("auth_verified_at")
            cached_user = session.get("auth_verified_user")
            if (
                ttl > 0
                and token_fresh
                and isinstance(cached_user, dict)
                and verified_at is not None
                and (now - float(verified_at)) < ttl
            ):
                user = cached_user
            else:
                user = get_auth_user(app, auth_session["access_token"])
                session["auth_verified_user"] = user
                session["auth_verified_at"] = time.time()
        except SupabaseAuthError as exc:
            if exc.status_code == 401:
                try:
                    auth_session = refresh_session(app, auth_session["refresh_token"])
                    user = auth_session["user"]
                    session["supabase_session"] = auth_session
                    session["auth_verified_user"] = user
                    session["auth_verified_at"] = time.time()
                except SupabaseAuthError as refresh_error:
                    if refresh_error.status_code in {400, 401, 403}:
                        session.clear()
                        return _login_redirect()
                    return "Layanan autentikasi sedang tidak tersedia.", 503
            elif exc.status_code == 403:
                session.clear()
                flash("Akun tidak aktif atau sesi telah dicabut.", "error")
                return _login_redirect()
            else:
                return "Layanan autentikasi sedang tidak tersedia.", 503

        app_metadata = user.get("app_metadata") or {}
        role = app_metadata.get("role")
        if role not in VALID_APP_ROLES:
            abort(403)
        if role == "doctor" and not app_metadata.get("doctor_name"):
            session.clear()
            flash(
                "Akun Dokter belum ditautkan ke data tenaga kesehatan. "
                "Minta Admin memilih nama dokter pada Manajemen Pengguna.",
                "error",
            )
            return _login_redirect()

        session["user_id"] = user["id"]
        session["user_role"] = role
        session["doctor_name"] = app_metadata.get("doctor_name", "")
        user_metadata = user.get("user_metadata") or {}
        session["display_name"] = user_metadata.get("full_name", "")
        session["user_email"] = user.get("email", "")
        g.user_id = user["id"]
        g.user_role = role
        g.auth_claims = {
            "sub": user["id"],
            "role": "authenticated",
            "app_metadata": app_metadata,
        }

        if role == "patient" and request.endpoint not in {
            "portal_pasien", "logout", "static"
        }:
            if request.method == "GET" and not request.path.startswith("/api/"):
                return redirect(url_for("portal_pasien"))
            abort(403)
        if request.method == "POST":
            expected = session.get("csrf_token", "")
            supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
            if not expected or not hmac.compare_digest(expected, supplied):
                abort(400)
        return None

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")

        expected = session.get("csrf_token", "")
        supplied = request.form.get("csrf_token", "")
        if not expected or not hmac.compare_digest(expected, supplied):
            abort(400)

        identifier = (
            request.form.get("identifier")
            or request.form.get("email", "")
        ).strip()
        password = request.form.get("password", "")
        if not identifier or not password:
            return render_template(
                "login.html", error="Email/username dan kata sandi wajib diisi."
            ), 400

        try:
            auth_session = sign_in(app, identifier, password)
        except SupabaseAuthError as exc:
            if exc.status_code in {400, 401}:
                return render_template("login.html", error="Email atau kata sandi tidak sesuai."), 401
            if exc.status_code == 503 and "username" in str(exc).lower():
                return render_template("login.html", error=str(exc)), 503
            return render_template(
                "login.html", error="Layanan login sedang tidak tersedia. Coba kembali."
            ), 503

        user = auth_session.get("user") or {}
        app_metadata = user.get("app_metadata") or {}
        role = app_metadata.get("role")
        if role not in VALID_APP_ROLES:
            return render_template(
                "login.html",
                error="Akun belum memiliki peran akses SiRaJa-RME.",
            ), 403
        if role == "doctor" and not app_metadata.get("doctor_name"):
            return render_template(
                "login.html",
                error=(
                    "Akun Dokter belum ditautkan ke data tenaga kesehatan. "
                    "Minta Admin memilih nama dokter pada Manajemen Pengguna."
                ),
            ), 403
        app.session_interface.regenerate(session)
        session.clear()
        session["csrf_token"] = secrets.token_urlsafe(32)
        session["supabase_session"] = auth_session
        session["auth_verified_user"] = user
        session["auth_verified_at"] = time.time()
        flash("Berhasil masuk.", "success")
        destination = {
            "admin": "dashboard",
            "medical_records": "dashboard",
            "patient": "portal_pasien",
            "nurse": "dashboard",
            "pharmacist": "dashboard",
            "billing": "dashboard",
            "lab_technician": "laboratorium",
        }.get(role, "dashboard")
        return redirect(url_for(destination))

    @app.route("/forgot-password", methods=["GET", "POST"])
    def forgot_password():
        if not app.config["REMOTE_MODE"]:
            return render_template(
                "forgot_password.html",
                error="Pemulihan kata sandi melalui email tersedia saat Supabase aktif.",
            ), 503

        if request.method == "GET":
            return render_template("forgot_password.html")

        email = request.form.get("email", "").strip()
        if (
            not email
            or "@" not in email
            or any(character.isspace() for character in email)
        ):
            return render_template(
                "forgot_password.html",
                error="Masukkan alamat email akun yang valid.",
                email=email,
            ), 400

        try:
            send_password_reset(app, email)
        except SupabaseAuthError as exc:
            app.logger.warning(
                "Password recovery request failed with status %s.",
                exc.status_code,
            )
            return render_template(
                "forgot_password.html",
                error=(
                    "Email pemulihan belum dapat dikirim. Coba kembali beberapa "
                    "saat lagi."
                ),
                email=email,
            ), 503

        flash(
            "Jika email tersebut terdaftar, tautan pemulihan kata sandi akan dikirim.",
            "success",
        )
        return redirect(url_for("login"))

    @app.route("/logout", methods=["POST"])
    def logout():
        auth_session = session.get("supabase_session") or {}
        logout_error = None
        try:
            if auth_session.get("access_token"):
                sign_out(app, auth_session["access_token"])
        except SupabaseAuthError:
            logout_error = "Sesi lokal ditutup, tetapi sesi Supabase belum dapat diakhiri."
        session.clear()
        if logout_error:
            flash(logout_error, "error")
        else:
            flash("Anda telah keluar.", "success")
        return redirect(url_for("login"))


def _login_redirect():
    if request.path.startswith("/api/"):
        return {"error": "Autentikasi diperlukan."}, 401
    return redirect(url_for("login", next=quote(request.full_path)))
