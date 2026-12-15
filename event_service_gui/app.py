"""Package for exposing validation endpoint."""

import base64
import binascii
import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

import aiohttp_jinja2
import jinja2
from aiohttp import web
from aiohttp_session import get_session, setup
from aiohttp_session.cookie_storage import EncryptedCookieStorage
from dotenv import load_dotenv

from .adapters import UserAdapter
from .middleware import token_renewal_middleware
from .services import SystemStatusService
from .views import (
    Activate,
    Config,
    Contestants,
    Control,
    Corrections,
    CsvList,
    EventFormat,
    Events,
    FormatExport,
    FormatTemplate,
    Live,
    Login,
    Logout,
    Main,
    PhotoFinish,
    Photos,
    PhotosEdit,
    PhotoUpdate,
    Ping,
    PrintContestants,
    PrintDash,
    PrintLists,
    Raceclasses,
    Raceplans,
    Resultat,
    ResultatEditNew,
    ResultatUpdate,
    Seeding,
    Settings,
    Start,
    StartEdit,
    System,
    SystemBackup,
    SystemStatus,
    Tasks,
    TdReport,
    Timing,
    TimingDash,
    TimingInfo,
    Users,
    VideoEvents,
)
from .views.utils import ADMIN_ROLE

load_dotenv()
LOGGING_LEVEL = os.getenv("LOGGING_LEVEL", "INFO")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "27017"))
DB_NAME = os.getenv("DB_NAME", "test")
DB_USER = os.getenv("DB_USER")
ERROR_FILE = str(os.getenv("ERROR_FILE"))
DB_PASSWORD = os.getenv("DB_PASSWORD")
PROJECT_ROOT = f"{Path.cwd()}/event_service_gui"

FERNET_KEY_LENGTH = 32
FERNET_KEY_HELP = (
    "Set FERNET_KEY to 32 url-safe base64-encoded bytes, e.g. generated with: "
    "python3 -c 'import base64, os; "
    "print(base64.urlsafe_b64encode(os.urandom(32)).decode())'"
)


def get_session_secret_key() -> bytes:
    """Return the key that encrypts the session cookie, from FERNET_KEY.

    There is no default: a key in the source code would let anyone make a
    valid session cookie. A missing or invalid key stops the app.
    """
    fernet_key = os.getenv("FERNET_KEY", "").strip()
    if not fernet_key:
        msg = f"FERNET_KEY is not set. {FERNET_KEY_HELP}"
        raise RuntimeError(msg)
    try:
        secret_key = base64.urlsafe_b64decode(fernet_key)
    except (binascii.Error, ValueError):
        secret_key = b""
    if len(secret_key) != FERNET_KEY_LENGTH:
        msg = f"FERNET_KEY is not valid. {FERNET_KEY_HELP}"
        raise RuntimeError(msg)
    return secret_key


def get_session_storage() -> EncryptedCookieStorage:
    """Return the session cookie storage.

    max_age is the maximum session length (JWT_MAX_SESSION_SECONDS, same as in
    user-service), so the session survives a browser restart. The cookie is
    only sent over https when SESSION_COOKIE_SECURE is true, which should be
    set when the GUI runs behind https.
    """
    max_age = int(os.getenv("JWT_MAX_SESSION_SECONDS", "86400"))
    secure = os.getenv("SESSION_COOKIE_SECURE", "false").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    return EncryptedCookieStorage(
        get_session_secret_key(),
        max_age=max_age,
        secure=secure,
        httponly=True,
        samesite="Lax",
    )


# Pages for users who are about to log in: the instance banner is shown here
# also when nobody is logged in.
BEFORE_LOGIN_PATHS = ("/login", "/activate")


async def instance_context_processor(request: web.Request) -> dict:
    """Add banners and admin flag to the context of all templates.

    The banners concern those who run the event, not visitors following the
    results, so they are only shown to logged-in users. The instance banner
    is also shown on the login and activation pages, so an operator sees
    which instance this is before logging in.
    """
    logged_in = False
    is_admin = False
    try:
        session = await get_session(request)
        logged_in = UserAdapter().isloggedin(session)
        is_admin = session.get("role") == ADMIN_ROLE
    except Exception:
        logging.exception("Error reading login from session")
    instance_banner = None
    backup_banner = None
    service = SystemStatusService()
    if logged_in or request.path in BEFORE_LOGIN_PATHS:
        try:
            instance_banner = service.get_banner()
        except Exception:
            logging.exception("Error creating instance banner")
    if logged_in:
        try:
            backup_banner = service.get_backup_banner()
        except Exception:
            logging.exception("Error creating backup banner")
    return {
        "instance_banner": instance_banner,
        "backup_banner": backup_banner,
        "is_admin": is_admin,
    }


async def create_app() -> web.Application:
    """Create an web application."""
    app = web.Application()

    # session handling
    setup(app, get_session_storage())
    # after the session middleware, so it can read and update the session
    app.middlewares.append(token_renewal_middleware)

    # Set up logging - errors to separate file
    logging.basicConfig(level=LOGGING_LEVEL)
    logging.getLogger().setLevel(
        LOGGING_LEVEL
    )  # always applies, even if handlers pre-exist
    file_handler = RotatingFileHandler(ERROR_FILE, maxBytes=1024 * 1024, backupCount=5)
    file_handler.setLevel(logging.ERROR)
    formatter = logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    file_handler.setFormatter(formatter)
    logging.getLogger().addHandler(file_handler)

    # Set up template path
    template_path = Path(PROJECT_ROOT) / "templates"
    aiohttp_jinja2.setup(
        app,
        enable_async=True,
        loader=jinja2.FileSystemLoader(str(template_path)),
        context_processors=[instance_context_processor],
    )
    logging.debug(f"template_path: {template_path}")

    app.add_routes(
        [
            web.view("/", Main),
            web.view("/activate", Activate),
            web.view("/config", Config),
            web.view("/contestants", Contestants),
            web.view("/control", Control),
            web.view("/corrections", Corrections),
            web.view("/csv", CsvList),
            web.view("/event_format", EventFormat),
            web.view("/events", Events),
            web.view("/format_export", FormatExport),
            web.view("/format_template", FormatTemplate),
            web.view("/live", Live),
            web.view("/login", Login),
            web.view("/logout", Logout),
            web.view("/ping", Ping),
            web.view("/photo_finish", PhotoFinish),
            web.view("/photo_update", PhotoUpdate),
            web.view("/photos", Photos),
            web.view("/photos_edit", PhotosEdit),
            web.view("/print_contestants", PrintContestants),
            web.view("/print_dash", PrintDash),
            web.view("/print_lists", PrintLists),
            web.view("/raceclasses", Raceclasses),
            web.view("/raceplans", Raceplans),
            web.view("/resultat", Resultat),
            web.view("/resultat_edit_new", ResultatEditNew),
            web.view("/resultat_update", ResultatUpdate),
            web.view("/seeding", Seeding),
            web.view("/settings", Settings),
            web.view("/start", Start),
            web.view("/start_edit", StartEdit),
            web.view("/system", System),
            web.view("/system/backup", SystemBackup),
            web.view("/system/status", SystemStatus),
            web.view("/tasks", Tasks),
            web.view("/td_report", TdReport),
            web.view("/timing", Timing),
            web.view("/timing_dash", TimingDash),
            web.view("/timing_info", TimingInfo),
            web.view("/users", Users),
            web.view("/video_events", VideoEvents),
        ]
    )

    # Set up static path
    static_dir = Path(PROJECT_ROOT) / "static"
    logging.debug(f"static_dir: {static_dir}")
    # append_version: url('static', filename=...) in the templates adds
    # ?v=<hash of the file>, so browsers fetch a changed file after a deploy
    # instead of using a cached copy.
    app.router.add_static(
        "/static/", path=str(static_dir), name="static", append_version=True
    )

    files_dir = Path(PROJECT_ROOT) / "files"
    logging.info(f"files_dir: {files_dir}")
    app.router.add_static("/files/", path=files_dir, name="files")

    return app
