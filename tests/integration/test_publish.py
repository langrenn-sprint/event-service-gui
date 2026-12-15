"""Integration test cases for unpublished events (#250).

An event is hidden from guests until event-admin publishes it. A guest who
opens one of the public pages of an unpublished event is sent to the main
page with a message, and the main page only lists published events for
guests. Logged-in users of all roles see every event as before.
"""

from collections.abc import AsyncIterator
from http import HTTPStatus

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient as _TestClient
from yarl import URL

from event_service_gui.adapters import EventsAdapter
from event_service_gui.views.utils import (
    NOT_PUBLISHED,
    get_public_event,
    is_visible,
    visible_events,
)

from .fake_http import FakeHttp
from .test_system_status import login

EVENT = {
    "id": "e1",
    "name": "Hemmelig sprint",
    "date_of_event": "2026-12-20",
    "time_of_event": "12:00:00",
    "timezone": "Europe/Oslo",
    "organiser": "Lyn Ski",
    "webpage": "https://example.com",
    "information": "",
    "published": False,
}
PUBLISHED = EVENT | {"id": "e2", "name": "Åpen sprint", "published": True}
GUEST = {"name": "Gjest", "loggedin": False, "token": ""}
LOGGED_IN = {"name": "kari", "loggedin": True, "token": "t"}
ROLES = ["admin", "event-admin", "result-admin", "contestant-admin"]

# The pages guests may open, for event e1:
PUBLIC_PAGES = [
    "/start?event_id=e1",
    "/live?event_id=e1",
    "/resultat?event_id=e1",
    "/photos?event_id=e1",
    "/print_lists?event_id=e1&action=raceplan",
    "/csv?event_id=e1&action=raceplan",
    "/contestants?event_id=e1",
    "/seeding?event_id=e1",
]


def location(resp) -> tuple[str, dict]:
    url = URL(resp.headers["Location"])
    return url.path, dict(url.query)


def blocked(resp) -> bool:
    """True if the response sends the user away because of the unpublished event."""
    return resp.status == HTTPStatus.SEE_OTHER and location(resp) == (
        "/",
        {"informasjon": NOT_PUBLISHED},
    )


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> dict:
    """event-service with the events in the returned dict, by id."""
    stored = {"e1": dict(EVENT), "e2": dict(PUBLISHED)}

    async def get_event(_self, _token: str, event_id: str) -> dict:
        return dict(stored[event_id])

    async def get_event_format(*_) -> dict:
        return {"datatype": "individual_sprint"}

    async def get_all_events(*_) -> list:
        return [dict(event) for event in stored.values()]

    monkeypatch.setattr(EventsAdapter, "get_event", get_event)
    monkeypatch.setattr(EventsAdapter, "get_event_format", get_event_format)
    monkeypatch.setattr(EventsAdapter, "get_all_events", get_all_events)
    return stored


@pytest.fixture
async def no_backend() -> AsyncIterator[FakeHttp]:
    """Other calls to the backend fail, as a service that is down.

    The pages then end with some other error, which is fine here: the tests
    only check whether the page is blocked for an unpublished event.
    """
    async with FakeHttp(passthrough=["http://127.0.0.1"]) as mocked:
        yield mocked


# --- The rule -------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize(
    ("user", "event", "visible"),
    [
        (GUEST, EVENT, False),
        (GUEST, PUBLISHED, True),
        (GUEST, {"id": "e3"}, False),  # no flag: not published
        (LOGGED_IN, EVENT, True),
        (LOGGED_IN, PUBLISHED, True),
    ],
)
def test_is_visible(user: dict, event: dict, visible: bool) -> None:  # noqa: FBT001
    assert is_visible(user, event) is visible


@pytest.mark.integration
def test_visible_events() -> None:
    assert visible_events(GUEST, [EVENT, PUBLISHED]) == [PUBLISHED]
    assert visible_events(LOGGED_IN, [EVENT, PUBLISHED]) == [EVENT, PUBLISHED]


@pytest.mark.integration
async def test_get_public_event(events: dict) -> None:
    with pytest.raises(web.HTTPSeeOther) as e:
        await get_public_event(GUEST, "e1")
    assert e.value.location == f"/?informasjon={NOT_PUBLISHED}"
    assert (await get_public_event(GUEST, "e2"))["id"] == "e2"
    assert (await get_public_event(LOGGED_IN, "e1"))["id"] == "e1"


@pytest.mark.integration
async def test_get_public_event_without_event_id() -> None:
    """Without an event there is nothing to hide; the page decides what to do."""
    event = await get_public_event(GUEST, "")
    assert event["id"] == ""


# --- The public pages -----------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("page", PUBLIC_PAGES)
async def test_guest_is_sent_away_from_unpublished_event(
    client: _TestClient, events: dict, no_backend: FakeHttp, page: str
) -> None:
    resp = await client.get(page, allow_redirects=False)
    assert blocked(resp)
    # Nothing else about the event is read:
    assert no_backend.requests == {}


@pytest.mark.integration
@pytest.mark.parametrize("page", PUBLIC_PAGES)
async def test_guest_sees_published_event(
    client: _TestClient, events: dict, no_backend: FakeHttp, page: str
) -> None:
    events["e1"]["published"] = True
    resp = await client.get(page, allow_redirects=False)
    assert not blocked(resp)


@pytest.mark.integration
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("page", PUBLIC_PAGES)
async def test_logged_in_user_sees_unpublished_event(
    client: _TestClient, events: dict, page: str, role: str
) -> None:
    await login(client, role)
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(page, allow_redirects=False)
    assert not blocked(resp)


# --- The main page --------------------------------------------------------------


@pytest.mark.integration
async def test_main_page_lists_only_published_events_for_guests(
    client: _TestClient, events: dict
) -> None:
    resp = await client.get("/")
    assert resp.status == HTTPStatus.OK
    text = await resp.text()
    assert PUBLISHED["name"] in text
    assert EVENT["name"] not in text
    assert "Ikke publisert" not in text


@pytest.mark.integration
async def test_main_page_rest_lists_only_published_events_for_guests(
    client: _TestClient, events: dict
) -> None:
    resp = await client.get("/?action=REST")
    assert resp.status == HTTPStatus.OK
    assert [event["id"] for event in await resp.json()] == ["e2"]


@pytest.mark.integration
async def test_main_page_shows_message_for_unpublished_event(
    client: _TestClient, events: dict
) -> None:
    resp = await client.get("/start?event_id=e1")  # follows the redirect
    assert resp.status == HTTPStatus.OK
    assert NOT_PUBLISHED in await resp.text()


@pytest.mark.integration
@pytest.mark.parametrize("role", ROLES)
async def test_main_page_marks_unpublished_events_for_logged_in_users(
    client: _TestClient, events: dict, role: str
) -> None:
    await login(client, role)
    resp = await client.get("/")
    assert resp.status == HTTPStatus.OK
    text = await resp.text()
    assert PUBLISHED["name"] in text
    assert EVENT["name"] in text
    assert text.count("Ikke publisert") == 1


# --- Publishing on the event page -----------------------------------------------


def event_form(**fields: str) -> dict:
    return {
        "update": "1",
        "event_id": "e1",
        "name": EVENT["name"],
        "date_of_event": EVENT["date_of_event"],
        "time_of_event": EVENT["time_of_event"],
        "timezone": EVENT["timezone"],
        "organiser": EVENT["organiser"],
        "webpage": EVENT["webpage"],
        "information": "",
        **fields,
    }


@pytest.mark.integration
@pytest.mark.parametrize(
    ("form", "published"),
    [(event_form(published="true"), True), (event_form(), False)],
)
async def test_event_page_publishes_and_unpublishes(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
    events: dict,
    form: dict,
    published: bool,  # noqa: FBT001
) -> None:
    """PUT replaces the event, so the flag is always sent: unchecked is False."""
    sent: list[dict] = []

    async def update_event(_self, _token: str, _event_id: str, body: dict) -> int:
        sent.append(body)
        return HTTPStatus.NO_CONTENT

    monkeypatch.setattr(EventsAdapter, "update_event", update_event)
    await login(client, "event-admin")
    resp = await client.post("/events", data=form, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert sent[0]["published"] is published


@pytest.mark.integration
@pytest.mark.parametrize(("event_id", "checked"), [("e1", False), ("e2", True)])
async def test_event_page_shows_published_checkbox(
    client: _TestClient,
    events: dict,
    event_id: str,
    checked: bool,  # noqa: FBT001
) -> None:
    await login(client, "event-admin")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(f"/events?event_id={event_id}")
    assert resp.status == HTTPStatus.OK
    text = await resp.text()
    assert 'name=published id="published"' in text
    assert ('value="true" checked' in text) is checked
