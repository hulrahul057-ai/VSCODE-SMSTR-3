import atexit
import gzip
import os
import socket
from threading import Lock
from urllib.parse import urlsplit, urlunsplit

from flask import Flask, request
from cachelib.file import FileSystemCache
from flask_session import Session
from dotenv import load_dotenv

from .auth import register_auth_routes
from .models import init_db
from .routes import register_routes
from .schedule_management import register_schedule_routes
from .user_management import register_user_management_routes


def _supports_session_database_pooling(database):
    try:
        return (urlsplit(database).port or 5432) == 5432
    except ValueError:
        return False


def _resolve_postgres_hostaddr(database):
    parsed = urlsplit(database)
    if not parsed.hostname:
        return None
    addresses = socket.getaddrinfo(
        parsed.hostname,
        parsed.port or 5432,
        socket.AF_INET,
        socket.SOCK_STREAM,
    )
    return addresses[0][4][0] if addresses else None


def _normalize_supabase_url(value):
    value = value.strip()
    if not value:
        return value

    parsed = urlsplit(value)
    path = parsed.path.rstrip("/")
    for api_path in ("/rest/v1", "/auth/v1"):
        if path.endswith(api_path):
            path = path[:-len(api_path)]
            break
    return urlunsplit(parsed._replace(path=path.rstrip("/")))


def create_app(test_config=None):
    load_dotenv()
    app = Flask(__name__, instance_relative_config=True)
    instance_path = app.instance_path
    project_root = os.path.dirname(app.root_path)
    supabase_url = _normalize_supabase_url(os.getenv("SUPABASE_URL", ""))
    supabase_anon_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    supabase_db_url = os.getenv("SUPABASE_DB_URL", "").strip()
    supabase_service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    supabase_password_reset_redirect_url = os.getenv(
        "SUPABASE_PASSWORD_RESET_REDIRECT_URL", ""
    ).strip()
    remote_mode = bool(supabase_url or supabase_anon_key or supabase_db_url)
    running_on_vercel = bool(os.getenv("VERCEL"))

    if running_on_vercel and not remote_mode:
        raise RuntimeError(
            "Supabase belum dikonfigurasi di Vercel. Atur SUPABASE_URL, "
            "SUPABASE_ANON_KEY, SUPABASE_DB_URL, dan SECRET_KEY di Project Settings > Environment Variables."
        )

    if remote_mode and not all((supabase_url, supabase_anon_key, supabase_db_url)):
        raise RuntimeError(
            "Supabase memerlukan SUPABASE_URL, SUPABASE_ANON_KEY, dan SUPABASE_DB_URL."
        )

    secret_key = os.getenv("SECRET_KEY")
    if remote_mode and (not secret_key or len(secret_key) < 32):
        raise RuntimeError("SECRET_KEY Supabase harus diatur dan memiliki minimal 32 karakter.")

    cookie_secure_setting = os.getenv("SESSION_COOKIE_SECURE", "").strip().lower()
    if cookie_secure_setting not in {"", "true", "false"}:
        raise RuntimeError("SESSION_COOKIE_SECURE hanya boleh bernilai true atau false.")
    cookie_secure = remote_mode if not cookie_secure_setting else cookie_secure_setting == "true"

    session_dir = os.getenv("SESSION_FILE_DIR", "").strip()
    if not session_dir:
        session_dir = (
            os.path.join("/tmp", "siraja-flask-session")
            if running_on_vercel
            else os.path.join(instance_path, "flask_session")
        )
    database_url = os.getenv("DATABASE_URL", "").strip()
    if supabase_db_url:
        database = supabase_db_url
    elif database_url.startswith("sqlite:///"):
        local_path = database_url[len("sqlite:///"):]
        database = local_path if os.path.isabs(local_path) else os.path.join(project_root, local_path)
    else:
        if database_url:
            raise RuntimeError("DATABASE_URL lokal harus menggunakan format sqlite:///...")
        database = os.path.join(instance_path, "siraja.db")

    app.config.from_mapping(
        SECRET_KEY=secret_key or "local-development-only",
        DATABASE=database,
        REMOTE_MODE=remote_mode,
        SUPABASE_URL=supabase_url,
        SUPABASE_ANON_KEY=supabase_anon_key,
        SUPABASE_SERVICE_ROLE_KEY=supabase_service_role_key,
        SUPABASE_PASSWORD_RESET_REDIRECT_URL=supabase_password_reset_redirect_url,
        SESSION_TYPE="cachelib",
        SESSION_CACHELIB=FileSystemCache(session_dir, threshold=500, mode=0o600),
        SESSION_PERMANENT=False,
        SEND_FILE_MAX_AGE_DEFAULT=604800,
        STATIC_IMAGE_VERSION="20261221-1",
        AUTH_USER_CACHE_TTL_SECONDS=45,
        DATABASE_POOL_MAX_SIZE=5,
        DATABASE_POOL_TIMEOUT=10,
        POSTGRES_HOSTADDR=None,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=cookie_secure,
    )

    if test_config:
        app.config.update(test_config)

    if app.config["REMOTE_MODE"] and not app.config["TESTING"]:
        try:
            app.config["POSTGRES_HOSTADDR"] = (
                app.config.get("POSTGRES_HOSTADDR")
                or _resolve_postgres_hostaddr(app.config["DATABASE"])
            )
        except (OSError, ValueError):
            app.logger.warning(
                "Resolusi IPv4 database Supabase gagal; libpq akan memakai resolusi alamat bawaan."
            )
        if not app.config.get("POSTGRES_HOSTADDR"):
            app.logger.warning(
                "Database Supabase tidak memiliki alamat IPv4; libpq akan memakai resolusi alamat bawaan."
            )

    if not running_on_vercel:
        os.makedirs(instance_path, exist_ok=True)
    if not app.config["REMOTE_MODE"]:
        os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    os.makedirs(session_dir, exist_ok=True)
    app.jinja_env.globals["remote_mode"] = app.config["REMOTE_MODE"]
    Session(app)

    @app.after_request
    def compress_text_response(response):
        compressible_types = {
            "application/javascript",
            "application/json",
            "application/xml",
            "image/svg+xml",
            "text/css",
            "text/html",
            "text/javascript",
            "text/plain",
            "text/xml",
        }
        if (
            response.mimetype not in compressible_types
            or request.accept_encodings.best_match(["gzip"]) != "gzip"
        ):
            return response

        response.vary.add("Accept-Encoding")
        if (
            response.status_code != 200
            or request.method not in {"GET", "HEAD"}
            or request.headers.get("Range")
            or response.headers.get("Content-Encoding")
        ):
            return response

        response.direct_passthrough = False
        body = response.get_data()
        if len(body) < 32 * 1024:
            return response

        compressed_body = gzip.compress(body, compresslevel=1, mtime=0)
        if len(compressed_body) >= len(body):
            return response

        etag, is_weak = response.get_etag()
        response.set_data(compressed_body)
        if etag and not is_weak:
            response.set_etag(etag, weak=True)
        response.headers["Content-Encoding"] = "gzip"
        response.headers.pop("Accept-Ranges", None)
        return response

    if not app.config["REMOTE_MODE"]:
        init_db(app.config["DATABASE"])
    elif (
        not app.config["TESTING"]
        and _supports_session_database_pooling(app.config["DATABASE"])
    ):
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        from .models import configure_postgres_connection

        connection_kwargs = {
            "row_factory": dict_row,
            "sslmode": "require",
        }
        if app.config["POSTGRES_HOSTADDR"]:
            connection_kwargs["hostaddr"] = app.config["POSTGRES_HOSTADDR"]
        pool = ConnectionPool(
            conninfo=app.config["DATABASE"],
            kwargs=connection_kwargs,
            min_size=1,
            max_size=app.config["DATABASE_POOL_MAX_SIZE"],
            timeout=app.config["DATABASE_POOL_TIMEOUT"],
            max_lifetime=1800,
            max_idle=300,
            configure=configure_postgres_connection,
            open=False,
        )
        app.extensions["postgres_pool"] = pool
        app.extensions["postgres_pool_lock"] = Lock()
        atexit.register(pool.close)
    register_auth_routes(app)
    register_user_management_routes(app)
    register_schedule_routes(app)
    register_routes(app)
    return app
