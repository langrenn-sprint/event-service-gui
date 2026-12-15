"""Integration test cases for pausing and resuming backups (#245).

Format of the control file and backup.pause: langrenn-sprint/deploy#23.
"""

import datetime
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp.test_utils import TestClient as _TestClient

from event_service_gui.adapters import BackupControlAdapter
from event_service_gui.services import SystemStatusService

from .test_system_status import (  # noqa: F401 (fixtures)
    NOW,
    instance,
    login,
    no_health_checks,
    status_doc,
    status_file,
    warning_texts,
)

# 2026-12-11 15:30 in Norway
PAUSE_NOW = datetime.datetime(2026, 12, 11, 14, 30, 0, tzinfo=datetime.UTC)


@pytest.fixture(autouse=True)
def no_control_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """No control file unless a test sets one."""
    monkeypatch.delenv("BACKUP_CONTROL_FILE", raising=False)


@pytest.fixture
def control_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point BACKUP_CONTROL_FILE to backup.json in a writable temp folder."""
    folder = tmp_path / "control"
    folder.mkdir()
    path = folder / "backup.json"
    monkeypatch.setenv("BACKUP_CONTROL_FILE", str(path))
    return path


def write_control(path: Path, **fields) -> None:
    doc = {
        "paused": True,
        "by": "admin",
        "at": "2026-11-05T12:00:30+01:00",  # after generated_at in status_doc
        "until": "2026-11-06T12:00:30+01:00",
    }
    doc.update(fields)
    path.write_text(json.dumps(doc))


def pause_doc(**overrides) -> dict:
    """Return backup.pause as status.sh writes it."""
    doc = {
        "active": True,
        "by": "admin",
        "at": "2026-11-05T11:30:00+01:00",
        "until": "2026-11-06T11:30:00+01:00",
        "error": None,
    }
    doc.update(overrides)
    return doc


def status_with_pause(**pause) -> dict:
    doc = status_doc()
    doc["backup"]["pause"] = pause_doc(**pause)
    return doc


# --- Writing the control file -------------------------------------------------


@pytest.mark.integration
def test_write_is_atomic_and_readable(control_file: Path) -> None:
    control_file.write_text('{"paused": false}')
    BackupControlAdapter().write({"paused": True, "by": "admin"})
    assert json.loads(control_file.read_text()) == {"paused": True, "by": "admin"}
    # readable by the deploy scripts on the host, and no temporary file left
    assert stat.S_IMODE(control_file.stat().st_mode) == 0o644
    assert [p.name for p in control_file.parent.iterdir()] == ["backup.json"]


@pytest.mark.integration
def test_write_failure_keeps_old_file(control_file: Path) -> None:
    control_file.write_text('{"paused": false}')
    with pytest.raises(TypeError):
        BackupControlAdapter().write({"paused": object()})
    assert control_file.read_text() == '{"paused": false}'
    assert [p.name for p in control_file.parent.iterdir()] == ["backup.json"]


@pytest.mark.integration
def test_write_without_env() -> None:
    with pytest.raises(RuntimeError):
        BackupControlAdapter().write({"paused": True})


@pytest.mark.integration
def test_unavailable_reason(
    control_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert BackupControlAdapter().unavailable_reason() == ""

    monkeypatch.setenv("BACKUP_CONTROL_FILE", str(tmp_path / "missing" / "b.json"))
    assert "finnes ikke" in BackupControlAdapter().unavailable_reason()

    monkeypatch.delenv("BACKUP_CONTROL_FILE")
    assert "ikke satt" in BackupControlAdapter().unavailable_reason()


@pytest.mark.integration
@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_unavailable_reason_read_only_folder(control_file: Path) -> None:
    control_file.parent.chmod(0o555)
    try:
        assert "ikke skrivbar" in BackupControlAdapter().unavailable_reason()
    finally:
        control_file.parent.chmod(0o755)


@pytest.mark.integration
@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_read_invalid(control_file: Path, content: str) -> None:
    control_file.write_text(content)
    assert BackupControlAdapter().read() is None


@pytest.mark.integration
def test_pause_backup_24_hours(control_file: Path) -> None:
    message = SystemStatusService().pause_backup("admin", 24, now=PAUSE_NOW)
    assert json.loads(control_file.read_text()) == {
        "paused": True,
        "by": "admin",
        "at": "2026-12-11T15:30:00+01:00",
        "until": "2026-12-12T15:30:00+01:00",
    }
    assert message == "Backup pauset til 12.12 15:30."


@pytest.mark.integration
def test_pause_backup_until_resumed(control_file: Path) -> None:
    message = SystemStatusService().pause_backup("admin", None, now=PAUSE_NOW)
    assert json.loads(control_file.read_text())["until"] is None
    assert message == "Backup pauset til den slås på igjen."


@pytest.mark.integration
def test_resume_backup(control_file: Path) -> None:
    write_control(control_file)
    message = SystemStatusService().resume_backup("admin", now=PAUSE_NOW)
    assert json.loads(control_file.read_text()) == {
        "paused": False,
        "by": "admin",
        "at": "2026-12-11T15:30:00+01:00",
        "until": None,
    }
    assert message.startswith("Backup slått på igjen")


# --- Pause in the system info ---------------------------------------------------


@pytest.mark.integration
def test_no_pause(status_file) -> None:
    status_file(status_doc())  # older status file without backup.pause
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["active"] is False
    assert info["pause"]["text"] == "Nei, backup går som normalt"
    assert info["backup_control"] == {
        "available": False,
        "reason": "BACKUP_CONTROL_FILE er ikke satt.",
    }
    assert SystemStatusService().get_backup_banner(now=NOW) is None


@pytest.mark.integration
def test_pause_from_status_file(status_file) -> None:
    status_file(status_with_pause())
    later = NOW + datetime.timedelta(hours=2)  # backup is 2 hours old
    info = SystemStatusService().get_system_info(now=later)
    assert info["pause"]["active"] is True
    assert info["pause"]["text"] == "Pauset av admin til 06.11.2026 11:30"
    # "pauset" instead of red "too old"
    assert info["backup"]["last_success"]["stale"] is False
    assert not any("gammel" in t for t in warning_texts(info))
    assert "Backup er pauset av admin til 06.11.2026 11:30." in warning_texts(
        info, "warning"
    )
    banner = SystemStatusService().get_backup_banner(now=later)
    assert banner == {"text": "BACKUP ER PAUSET til 06.11 11:30 (av admin)"}


@pytest.mark.integration
def test_pause_until_resumed_from_status_file(status_file) -> None:
    status_file(status_with_pause(until=None))
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["text"] == "Pauset av admin til den slås på igjen"
    banner = SystemStatusService().get_backup_banner(now=NOW)
    assert banner == {"text": "BACKUP ER PAUSET til den slås på igjen (av admin)"}


@pytest.mark.integration
def test_expired_pause_counts_as_on(status_file) -> None:
    # The status file still says active, but the pause has expired since.
    status_file(status_with_pause())
    later = NOW + datetime.timedelta(days=2)
    info = SystemStatusService().get_system_info(now=later)
    assert info["pause"]["active"] is False
    assert info["backup"]["last_success"]["stale"] is True
    assert SystemStatusService().get_backup_banner(now=later) is None


@pytest.mark.integration
def test_pause_error_shown(status_file) -> None:
    error = "control/backup.json is invalid, backups continue: bad"
    status_file(
        status_with_pause(active=False, by=None, at=None, until=None, error=error)
    )
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["active"] is False
    assert info["pause"]["error"] == error
    assert any(error in t for t in warning_texts(info, "warning"))


@pytest.mark.integration
def test_newer_control_file_is_used(status_file, control_file: Path) -> None:
    # Just paused: the status file is not updated yet.
    status_file(status_doc())
    write_control(control_file)
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["active"] is True
    assert info["backup_control"] == {"available": True, "reason": ""}

    # Just resumed
    status_file(status_with_pause())
    write_control(control_file, paused=False, until=None)
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["active"] is False


@pytest.mark.integration
def test_control_file_same_second_is_used(status_file, control_file: Path) -> None:
    # status.sh ran in the same second, just before the file was written
    status_file(status_doc())
    write_control(control_file, at=status_doc()["generated_at"])
    assert SystemStatusService().get_system_info(now=NOW)["pause"]["active"] is True


@pytest.mark.integration
def test_older_control_file_is_not_used(status_file, control_file: Path) -> None:
    status_file(status_doc())
    write_control(control_file, at="2026-11-05T11:00:00+01:00")
    info = SystemStatusService().get_system_info(now=NOW)
    assert info["pause"]["active"] is False


@pytest.mark.integration
@pytest.mark.parametrize(
    "fields",
    [
        {"paused": "yes"},
        {"at": "not a time"},
        {"at": None},
        {"until": "tomorrow"},
        # deploy rejects times without zone, and takes backups
        {"at": "2026-11-05T12:00:30"},
        {"until": "2026-11-06T12:00:30"},
    ],
)
def test_invalid_control_file_is_not_used(
    status_file, control_file: Path, fields: dict
) -> None:
    # The status file says what deploy does: not paused, file invalid.
    error = "control/backup.json is invalid, backups continue: no time zone"
    status_file(
        status_with_pause(active=False, by=None, at=None, until=None, error=error)
    )
    write_control(control_file, **fields)
    pause = SystemStatusService().get_system_info(now=NOW)["pause"]
    assert pause["active"] is False
    assert pause["error"] == error  # not hidden by the invalid control file


# --- Endpoint -------------------------------------------------------------------


async def csrf_token(client: _TestClient) -> str:
    resp = await client.get("/system")
    assert resp.status == 200
    match = re.search(r'name="csrf_token" value="([^"]+)"', await resp.text())
    assert match, "no CSRF token in the page"
    return match.group(1)


def informasjon(location: str) -> str:
    parts = urlsplit(location)
    assert parts.path == "/system"
    return parse_qs(parts.query)["informasjon"][0]


@pytest.mark.integration
async def test_post_requires_login(client: _TestClient, control_file: Path) -> None:
    resp = await client.post(
        "/system/backup", data={"action": "pause"}, allow_redirects=False
    )
    assert resp.status == 303
    assert resp.headers["Location"].startswith("/login")
    assert not control_file.exists()


@pytest.mark.integration
async def test_post_requires_admin(client: _TestClient, control_file: Path) -> None:
    await login(client, "event-admin")
    resp = await client.post(
        "/system/backup",
        data={"action": "pause", "hours": "24", "csrf_token": "x"},
        allow_redirects=False,
    )
    assert resp.status == 303
    assert resp.headers["Location"].startswith("/login")
    assert not control_file.exists()


@pytest.mark.integration
@pytest.mark.parametrize("token", [None, "", "wrong"])
async def test_post_requires_csrf_token(
    client: _TestClient, control_file: Path, token: str | None
) -> None:
    await login(client, "admin")
    await csrf_token(client)  # the session has a token
    data = {"action": "pause", "hours": "24"}
    if token is not None:
        data["csrf_token"] = token
    resp = await client.post("/system/backup", data=data, allow_redirects=False)
    assert resp.status == 403
    assert not control_file.exists()


@pytest.mark.integration
async def test_post_csrf_token_without_session_token(
    client: _TestClient, control_file: Path
) -> None:
    # Logged in, but the system page has not been shown: no token in session.
    await login(client, "admin")
    resp = await client.post(
        "/system/backup",
        data={"action": "resume", "csrf_token": ""},
        allow_redirects=False,
    )
    assert resp.status == 403
    assert not control_file.exists()


@pytest.mark.integration
@pytest.mark.parametrize(
    "data", [{"action": "stop"}, {"action": "pause", "hours": "2"}, {}]
)
async def test_post_invalid_choice(
    client: _TestClient, control_file: Path, data: dict
) -> None:
    await login(client, "admin")
    data = {**data, "csrf_token": await csrf_token(client)}
    resp = await client.post("/system/backup", data=data, allow_redirects=False)
    assert resp.status == 400
    assert not control_file.exists()


@pytest.mark.integration
async def test_pause_and_resume(
    client: _TestClient, instance, status_file, control_file: Path
) -> None:
    instance("Laptop reserve", "standby")
    status_file(status_doc())
    await login(client, "admin")
    token = await csrf_token(client)

    # Not paused: pause form with 24 hours as default, no banner
    text = await (await client.get("/system")).text()
    assert 'id="backup-pause-form"' in text
    assert 'value="24" checked' in text
    assert 'id="backup-resume-form"' not in text
    assert 'id="backup-banner"' not in text
    assert 'data-show="pause.active" hidden>Pauset</span>' in text

    resp = await client.post(
        "/system/backup",
        data={"action": "pause", "hours": "1", "csrf_token": token},
        allow_redirects=False,
    )
    assert resp.status == 303
    assert informasjon(resp.headers["Location"]).startswith("Backup pauset til ")
    control = json.loads(control_file.read_text())
    assert control["paused"] is True
    assert control["by"] == "tester"
    at = datetime.datetime.fromisoformat(control["at"])
    until = datetime.datetime.fromisoformat(control["until"])
    assert at.tzinfo is not None
    assert until - at == datetime.timedelta(hours=1)

    # Shown at once, from the file just written (status file is older)
    text = await (await client.get(resp.headers["Location"])).text()
    assert 'id="backup-resume-form"' in text
    assert 'id="backup-pause-form"' not in text
    assert 'id="backup-banner"' in text
    assert "BACKUP ER PAUSET til " in text
    assert "(av tester)" in text
    assert 'id="instance-banner"' in text  # together with the instance banner
    assert 'data-pause-active="true"' in text
    assert 'data-show="pause.active" >Pauset</span>' in text
    # The JSON polled by the page says the same
    status = await (await client.get("/system/status")).json()
    assert status["pause"]["active"] is True

    # Banner on other pages too
    assert 'id="backup-banner"' in await (await client.get("/login")).text()

    resp = await client.post(
        "/system/backup",
        data={"action": "resume", "csrf_token": token},
        allow_redirects=False,
    )
    assert resp.status == 303
    assert informasjon(resp.headers["Location"]).startswith("Backup slått på igjen")
    assert json.loads(control_file.read_text())["paused"] is False
    text = await (await client.get("/system")).text()
    assert 'id="backup-pause-form"' in text
    assert 'id="backup-banner"' not in text


@pytest.mark.integration
async def test_pause_until_resumed_endpoint(
    client: _TestClient, status_file, control_file: Path
) -> None:
    status_file(status_doc())
    await login(client, "admin")
    resp = await client.post(
        "/system/backup",
        data={
            "action": "pause",
            "hours": "none",
            "csrf_token": await csrf_token(client),
        },
        allow_redirects=False,
    )
    assert resp.status == 303
    assert json.loads(control_file.read_text())["until"] is None
    assert "til den slås på igjen" in informasjon(resp.headers["Location"])


@pytest.mark.integration
async def test_control_not_available(
    client: _TestClient, status_file, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    status_file(status_doc())
    await login(client, "admin")
    text = await (await client.get("/system")).text()
    # No buttons, and why
    assert 'id="backup-control-unavailable"' in text
    assert "BACKUP_CONTROL_FILE er ikke satt." in text
    assert 'id="backup-pause-form"' not in text
    assert 'id="backup-resume-form"' not in text

    # A post (e.g. from a page shown before) says why, and writes nothing
    token = re.search(r'name="csrf_token" value="([^"]+)"', text)
    assert token is None  # no forms, so no token in the page
    folder = tmp_path / "missing"
    monkeypatch.setenv("BACKUP_CONTROL_FILE", str(folder / "backup.json"))
    resp = await client.post(
        "/system/backup",
        data={"action": "resume", "csrf_token": await session_token(client)},
        allow_redirects=False,
    )
    assert resp.status == 303
    assert "finnes ikke" in informasjon(resp.headers["Location"])
    assert not folder.exists()


async def session_token(client: _TestClient) -> str:
    """The CSRF token of the session, from the page when the forms are shown."""
    folder = Path(os.environ["BACKUP_CONTROL_FILE"]).parent
    folder.mkdir(parents=True)
    try:
        return await csrf_token(client)
    finally:
        folder.rmdir()


@pytest.mark.integration
async def test_pause_shown_without_status_file(
    client: _TestClient, control_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SYSTEM_STATUS_FILE", raising=False)
    await login(client, "admin")
    resp = await client.post(
        "/system/backup",
        data={"action": "pause", "hours": "24", "csrf_token": await csrf_token(client)},
        allow_redirects=False,
    )
    assert resp.status == 303
    text = await (await client.get("/system")).text()
    assert 'id="backup-resume-form"' in text
    assert 'id="backup-banner"' in text


@pytest.mark.integration
async def test_banner_only_for_logged_in_users(
    client: _TestClient, instance, status_file
) -> None:
    instance("Laptop reserve", "standby")
    status_file(status_with_pause(until=None))

    # Visitors do not see the backup banner; on the login page they see the
    # instance banner (see test_system_status for the other pages).
    text = await (await client.get("/login")).text()
    assert 'id="backup-banner"' not in text
    assert 'id="instance-banner"' in text

    # Logged in, not admin: the banner, without the link to the System page
    await login(client, "event-admin")
    text = await (await client.get("/login")).text()
    assert "BACKUP ER PAUSET til den slås på igjen (av admin)" in text
    assert 'href="/system#backup"' not in text
