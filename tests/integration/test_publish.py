"""Integration test cases for published and unpublished events.

The main page lists only published events for guests; logged-in users get
all events listed, with unpublished ones marked. Direct links to an
unpublished event's pages still work for guests. Event-admin publishes and
unpublishes on "Sette renn" (#249).
"""

from http import HTTPStatus

import pytest
from aiohttp.test_utils import TestClient as _TestClient
from yarl import URL

from event_service_gui.adapters import EventsAdapter, PhotosAdapter, RaceclassesAdapter
from event_service_gui.views import tasks
from event_service_gui.views.utils import is_visible, visible_events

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


def location(resp) -> tuple[str, dict]:
    url = URL(resp.headers["Location"])
    return url.path, dict(url.query)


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


# --- The public pages -----------------------------------------------------------


@pytest.fixture
def photos_page(monkeypatch: pytest.MonkeyPatch, events: dict) -> str:
    """/photos for e1, which renders without other backend calls."""

    async def empty(*_, **__) -> list:
        return []

    monkeypatch.setattr(RaceclassesAdapter, "get_raceclasses", empty)
    monkeypatch.setattr(PhotosAdapter, "get_all_photos", empty)
    return "/photos?event_id=e1"


@pytest.mark.integration
@pytest.mark.parametrize("published", [False, True])
async def test_guest_opens_event_page_with_direct_link(
    client: _TestClient,
    events: dict,
    photos_page: str,
    published: bool,  # noqa: FBT001
) -> None:
    """A direct link works for guests whether or not the event is published."""
    events["e1"]["published"] = published
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(photos_page)
    assert resp.status == HTTPStatus.OK
    assert resp.url.path == "/photos"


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


# --- Saving the event page keeps the published flag --------------------------


def event_form(event_id: str, **fields: str) -> dict:
    return {
        "update": "1",
        "event_id": event_id,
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
@pytest.mark.parametrize(("event_id", "published"), [("e1", False), ("e2", True)])
@pytest.mark.parametrize("extra", [{}, {"published": "true"}, {"published": ""}])
async def test_saving_event_keeps_published(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
    events: dict,
    event_id: str,
    published: bool,  # noqa: FBT001
    extra: dict,
) -> None:
    """PUT replaces the event, so the stored flag is sent; the form can't change it.

    Publishing is done on "Sette renn" only.
    """
    sent: list[dict] = []

    async def update_event(_self, _token: str, _event_id: str, body: dict) -> int:
        sent.append(body)
        return HTTPStatus.NO_CONTENT

    monkeypatch.setattr(EventsAdapter, "update_event", update_event)
    await login(client, "event-admin")
    resp = await client.post(
        "/events", data=event_form(event_id, **extra), allow_redirects=False
    )
    assert resp.status == HTTPStatus.SEE_OTHER
    assert sent[0]["published"] is published


@pytest.mark.integration
async def test_event_page_has_no_publish_checkbox(
    client: _TestClient, events: dict
) -> None:
    await login(client, "event-admin")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get("/events?event_id=e1")
    assert resp.status == HTTPStatus.OK
    assert "name=published" not in await resp.text()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("event_id", "published", "button_label"),
    [
        ("e1", True, "Publiser arrangement"),
        ("e2", False, "Av-publiser arrangement"),
    ],
)
async def test_tasks_page_shows_publish_action(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
    events: dict,
    event_id: str,
    published: bool,  # noqa: FBT001
    button_label: str,
) -> None:
    async def get_task_status(*_) -> dict:
        return {}

    monkeypatch.setattr(tasks, "get_task_status", get_task_status)
    await login(client, "event-admin")
    resp = await client.get(f"/tasks?event_id={event_id}")

    assert resp.status == HTTPStatus.OK
    text = await resp.text()
    expected_value = "true" if published else "false"
    assert f'name="publish_event" value="{expected_value}"' in text
    assert button_label in text


@pytest.mark.integration
@pytest.mark.parametrize(("event_id", "published"), [("e1", True), ("e2", False)])
async def test_tasks_page_publishes_and_unpublishes_event(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
    events: dict,
    event_id: str,
    published: bool,  # noqa: FBT001
) -> None:
    sent: list[dict] = []

    async def update_event(_self, _token: str, _event_id: str, body: dict) -> int:
        sent.append(body)
        return HTTPStatus.NO_CONTENT

    monkeypatch.setattr(EventsAdapter, "update_event", update_event)
    await login(client, "event-admin")
    resp = await client.post(
        "/tasks",
        data={"event_id": event_id, "publish_event": str(published).lower()},
        allow_redirects=False,
    )

    assert resp.status == HTTPStatus.SEE_OTHER
    assert sent[0]["published"] is published
