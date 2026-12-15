"""Integration test cases for preview links (#251).

Event-admin and admin can make a preview link for an unpublished event. A
guest who opens it may see that event's public pages until the link
expires, with a banner, also after moving to other pages without the token.
The link gives nothing for other events or pages that need login, and a
changed, expired or foreign token gives nothing at all.
"""

import time
from http import HTTPStatus
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp.test_utils import TestClient as _TestClient

from event_service_gui.adapters import (
    PhotosAdapter,
    RaceclassesAdapter,
    RaceplansAdapter,
)
from event_service_gui.services import preview_link
from event_service_gui.views.events import NO_ACCESS_PREVIEW
from event_service_gui.views.utils import PREVIEW_INVALID

from .fake_http import FakeHttp
from .test_publish import PUBLIC_PAGES, blocked, events, location, no_backend  # noqa: F401
from .test_system_status import login

BANNER = 'id="preview-banner"'


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """time.time() returns the value in the list, so tests can move the clock."""
    now = [time.time()]
    monkeypatch.setattr(time, "time", lambda: now[0])
    return now


@pytest.fixture
def photos_page(monkeypatch: pytest.MonkeyPatch, events: dict) -> str:  # noqa: F811
    """/photos for e1, which renders without other backend calls."""

    async def empty(*_, **__) -> list:
        return []

    monkeypatch.setattr(RaceclassesAdapter, "get_raceclasses", empty)
    monkeypatch.setattr(PhotosAdapter, "get_all_photos", empty)
    return "/photos?event_id=e1"


async def get_photos(client: _TestClient, path: str) -> str:
    """Get the photos page, and check it was shown (not redirected)."""
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(path)
    assert resp.status == HTTPStatus.OK
    assert resp.url.path == "/photos"
    return await resp.text()


def with_token(page: str, token: str) -> str:
    return f"{page}&preview={token}"


# --- The token ------------------------------------------------------------------


@pytest.mark.integration
def test_token_round_trip() -> None:
    token, expires = preview_link.make_token("e1", now=1000)
    assert expires == 1000 + preview_link.PREVIEW_SECONDS
    assert preview_link.verify_token(token, now=1001) == ("e1", expires)


@pytest.mark.integration
def test_token_expires() -> None:
    token, expires = preview_link.make_token("e1", now=1000)
    assert preview_link.verify_token(token, now=expires - 1) is not None
    assert preview_link.verify_token(token, now=expires) is None


@pytest.mark.integration
def test_token_cannot_be_changed() -> None:
    """Neither another event nor a later expiry can be put in the token."""
    token, expires = preview_link.make_token("e1", now=1000)
    _, signature = token.split(".")
    for payload in (f"e2.{expires}", f"e1.{expires + 10**6}"):
        forged = f"{preview_link._encode(payload.encode())}.{signature}"
        assert preview_link.verify_token(forged, now=1001) is None


@pytest.mark.integration
def test_token_from_other_key(monkeypatch: pytest.MonkeyPatch) -> None:
    token, _ = preview_link.make_token("e1", now=1000)
    monkeypatch.setenv("JWT_SECRET", "another secret")
    assert preview_link.verify_token(token, now=1001) is None


@pytest.mark.integration
@pytest.mark.parametrize("token", ["", "x", "a.b", "a.b.c", "!!!.???", "e1.123"])
def test_not_a_token(token: str) -> None:
    assert preview_link.verify_token(token) is None


@pytest.mark.integration
def test_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    token, _ = preview_link.make_token("e1")
    monkeypatch.delenv("JWT_SECRET")
    assert not preview_link.is_available()
    assert preview_link.verify_token(token) is None
    with pytest.raises(preview_link.PreviewNotAvailableError):
        preview_link.make_token("e1")


# --- Making a link on the event page --------------------------------------------


async def make_link(client: _TestClient, role: str = "event-admin") -> str:
    """Make a preview link for e1 as the role, log out, and return the path."""
    await login(client, role)
    resp = await client.post(
        "/events", data={"preview_link": "1", "event_id": "e1"}, allow_redirects=False
    )
    assert resp.status == HTTPStatus.SEE_OTHER
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        text = await (await client.get("/events?event_id=e1")).text()
    path = text.split('data-path="')[1].split('"')[0].replace("&amp;", "&")
    await client.get("/logout", allow_redirects=False)
    return path


@pytest.mark.integration
@pytest.mark.parametrize("role", ["admin", "event-admin"])
async def test_make_link(client: _TestClient, events: dict, role: str) -> None:
    path = await make_link(client, role)
    url = urlsplit(path)
    assert url.path == "/start"
    query = parse_qs(url.query)
    assert query["event_id"] == ["e1"]
    assert preview_link.verify_token(query["preview"][0]) is not None


@pytest.mark.integration
async def test_link_shown_once(client: _TestClient, events: dict) -> None:
    await login(client, "event-admin")
    await client.post(
        "/events", data={"preview_link": "1", "event_id": "e1"}, allow_redirects=False
    )
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        first = await (await client.get("/events?event_id=e1")).text()
        second = await (await client.get("/events?event_id=e1")).text()
    assert 'id="preview_link"' in first
    assert 'id="preview_link"' not in second
    assert 'value="Lag forhåndsvisningslenke"' in second


@pytest.mark.integration
@pytest.mark.parametrize("role", ["result-admin", "contestant-admin"])
async def test_other_roles_cannot_make_link(
    client: _TestClient, events: dict, role: str
) -> None:
    await login(client, role)
    resp = await client.post(
        "/events", data={"preview_link": "1", "event_id": "e1"}, allow_redirects=False
    )
    assert location(resp)[1]["informasjon"] == NO_ACCESS_PREVIEW
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        text = await (await client.get("/events?event_id=e1")).text()
    assert "Lag forhåndsvisningslenke" not in text
    assert 'id="preview_link"' not in text


@pytest.mark.integration
async def test_no_button_for_published_event(client: _TestClient, events: dict) -> None:
    await login(client, "event-admin")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        text = await (await client.get("/events?event_id=e2")).text()
    assert "Lag forhåndsvisningslenke" not in text


@pytest.mark.integration
async def test_no_button_without_key(
    client: _TestClient, events: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JWT_SECRET")
    await login(client, "event-admin")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        text = await (await client.get("/events?event_id=e1")).text()
    assert 'value="Lag forhåndsvisningslenke"' not in text
    assert "JWT_SECRET er ikke satt" in text


# --- Using the link as a guest --------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("page", PUBLIC_PAGES)
async def test_link_opens_every_public_page(
    client: _TestClient,
    events: dict,
    no_backend: FakeHttp,
    monkeypatch: pytest.MonkeyPatch,
    page: str,
) -> None:
    """Opened once, the link lets the guest move to the other pages without it."""

    async def no_races(*_) -> list:
        return []

    # /csv has no error handling: without event-service it fails with 500,
    # and the session is not saved.
    monkeypatch.setattr(RaceplansAdapter, "get_all_races", no_races)
    token, _ = preview_link.make_token("e1")
    resp = await client.get(with_token(page, token), allow_redirects=False)
    assert not blocked(resp)
    for other in PUBLIC_PAGES:
        assert not blocked(await client.get(other, allow_redirects=False))


@pytest.mark.integration
async def test_link_from_event_page_works(client: _TestClient, events: dict) -> None:
    path = await make_link(client)
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(path, allow_redirects=False)
    assert not blocked(resp)


@pytest.mark.integration
async def test_preview_banner(client: _TestClient, photos_page: str) -> None:
    token, _ = preview_link.make_token("e1")
    assert BANNER in await get_photos(client, with_token(photos_page, token))
    # also on the next page, without the token:
    assert BANNER in await get_photos(client, photos_page)


@pytest.mark.integration
async def test_main_page_lists_previewed_event(
    client: _TestClient, events: dict
) -> None:
    token, _ = preview_link.make_token("e1")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        await client.get(f"/start?event_id=e1&preview={token}", allow_redirects=False)
    text = await (await client.get("/")).text()
    assert "Hemmelig sprint" in text
    assert "Ikke publisert" in text


@pytest.mark.integration
async def test_link_gives_nothing_for_other_events(
    client: _TestClient, events: dict, no_backend: FakeHttp
) -> None:
    events["e3"] = dict(events["e1"], id="e3", name="Annen")
    token, _ = preview_link.make_token("e1")
    await client.get(f"/start?event_id=e1&preview={token}", allow_redirects=False)
    assert blocked(await client.get("/start?event_id=e3", allow_redirects=False))
    # nor with the token on the other event's page:
    resp = await client.get(
        f"/start?event_id=e3&preview={token}", allow_redirects=False
    )
    assert blocked(resp)


@pytest.mark.integration
@pytest.mark.parametrize("path", ["/events?event_id=e1", "/tasks?event_id=e1"])
async def test_link_gives_no_pages_that_need_login(
    client: _TestClient, events: dict, path: str
) -> None:
    token, _ = preview_link.make_token("e1")
    await client.get(f"/start?event_id=e1&preview={token}", allow_redirects=False)
    resp = await client.get(path, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp)[0] == "/login"


@pytest.mark.integration
@pytest.mark.parametrize(
    "token",
    [
        "garbage",
        preview_link.make_token("e1", now=0)[0],  # expired long ago
        preview_link.make_token("e1")[0][:-2] + "AA",  # changed signature
    ],
)
async def test_invalid_link(
    client: _TestClient, events: dict, no_backend: FakeHttp, token: str
) -> None:
    resp = await client.get(
        f"/start?event_id=e1&preview={token}", allow_redirects=False
    )
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp) == ("/", {"informasjon": PREVIEW_INVALID})
    assert no_backend.requests == {}


@pytest.mark.integration
async def test_preview_ends_when_link_expires(
    client: _TestClient, events: dict, no_backend: FakeHttp, frozen: list[float]
) -> None:
    token, expires = preview_link.make_token("e1")
    await client.get(f"/start?event_id=e1&preview={token}", allow_redirects=False)
    assert not blocked(await client.get("/live?event_id=e1", allow_redirects=False))
    frozen[0] = expires + 1
    assert blocked(await client.get("/live?event_id=e1", allow_redirects=False))


@pytest.mark.integration
async def test_published_event_has_no_banner(
    client: _TestClient, events: dict, photos_page: str
) -> None:
    events["e1"]["published"] = True
    token, _ = preview_link.make_token("e1")
    assert BANNER not in await get_photos(client, with_token(photos_page, token))


@pytest.mark.integration
async def test_logged_in_users_get_no_banner(
    client: _TestClient, photos_page: str
) -> None:
    await login(client, "result-admin")
    token, _ = preview_link.make_token("e1")
    assert BANNER not in await get_photos(client, with_token(photos_page, token))
