"""Integration test cases for the event's own copy of its format (#235).

A new event gets its own copy of the chosen format (PUT
/events/{id}/format), so editing the format on the settings page doesn't
change it. Changing the event's format is
- allowed before the raceplan,
- with a raceplan, startlists or next-race templates, only after the user has
  confirmed that they are deleted,
- refused once the event has results (passings or raceclass results).
"""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient as _TestClient
from yarl import URL

from event_service_gui.adapters import (
    CompetitionFormatAdapter,
    EventsAdapter,
    RaceclassResultsAdapter,
    RaceplansAdapter,
    StartAdapter,
    TimeEventsAdapter,
)
from event_service_gui.views.utils import change_event_format

from .test_system_status import login

EVENT_ID = "e1"
SPRINT = {"id": "f1", "name": "Sprint kompakt", "datatype": "individual_sprint"}
TEMPLATE = {"id": "t1", "timing_point": "Template"}
FINISH = {"id": "t2", "timing_point": "Finish"}


class FakeBackend:
    """What the event has, and what the GUI did to it."""

    def __init__(self) -> None:
        self.time_events: list[dict] = []
        self.raceclass_results: list[dict] = []
        self.raceplans: list[dict] = []
        self.startlists: list[dict] = []
        self.formats = {SPRINT["name"]: SPRINT}
        self.calls: list[str] = []
        self.event_format: dict | None = None


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> FakeBackend:
    fake = FakeBackend()

    def patch(adapter: type, name: str, method) -> None:  # noqa: ANN001
        monkeypatch.setattr(adapter, name, method)

    async def get_time_events(self, token, event_id):  # noqa: ANN001, ANN202
        return fake.time_events

    async def delete_time_event(self, token, t_id):  # noqa: ANN001, ANN202
        fake.calls.append(f"delete time event {t_id}")
        fake.time_events = [t for t in fake.time_events if t["id"] != t_id]
        return 204

    async def get_raceclass_results(self, event_id):  # noqa: ANN001, ANN202
        return fake.raceclass_results

    async def get_raceplans(self, token, event_id):  # noqa: ANN001, ANN202
        return fake.raceplans

    async def delete_raceplans(self, token, event_id):  # noqa: ANN001, ANN202
        fake.calls.append("delete raceplans")
        fake.raceplans = []
        return "204"

    async def get_startlists(self, token, event_id):  # noqa: ANN001, ANN202
        return fake.startlists

    async def delete_startlist(self, token, startlist_id):  # noqa: ANN001, ANN202
        fake.calls.append(f"delete startlist {startlist_id}")
        fake.startlists = [s for s in fake.startlists if s["id"] != startlist_id]
        return "204"

    async def get_format_by_name(self, token, name):  # noqa: ANN001, ANN202
        return fake.formats.get(name, {})

    async def set_event_format(self, token, event_id, competition_format):  # noqa: ANN001, ANN202
        fake.calls.append(f"copy {competition_format['name']}")
        fake.event_format = competition_format

    patch(TimeEventsAdapter, "get_time_events_by_event_id", get_time_events)
    patch(TimeEventsAdapter, "delete_time_event", delete_time_event)
    patch(RaceclassResultsAdapter, "get_all_raceclass_results", get_raceclass_results)
    patch(RaceplansAdapter, "get_all_raceplans", get_raceplans)
    patch(RaceplansAdapter, "delete_raceplans", delete_raceplans)
    patch(StartAdapter, "get_all_starts_by_event", get_startlists)
    patch(StartAdapter, "delete_start_list", delete_startlist)
    patch(
        CompetitionFormatAdapter, "get_competition_format_by_name", get_format_by_name
    )
    patch(EventsAdapter, "set_event_format", set_event_format)
    return fake


# --- The guard --------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("confirmed", [False, True])
async def test_change_before_raceplan(backend: FakeBackend, *, confirmed: bool) -> None:
    informasjon = await change_event_format(
        "t", EVENT_ID, "Sprint kompakt", confirmed=confirmed
    )
    assert backend.calls == ["copy Sprint kompakt"]
    assert backend.event_format == SPRINT
    assert informasjon == "Formatet er byttet til Sprint kompakt."


@pytest.mark.integration
@pytest.mark.parametrize(
    "has",
    [
        {"raceplans": [{"id": "rp1"}]},
        {"startlists": [{"id": "sl1"}]},
        {"time_events": [TEMPLATE]},  # next-race templates, no results yet
    ],
)
async def test_change_with_raceplan_needs_confirmation(
    backend: FakeBackend, has: dict
) -> None:
    for key, value in has.items():
        setattr(backend, key, value)
    with pytest.raises(Exception, match="Bekreft"):
        await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=False)
    assert backend.calls == []


@pytest.mark.integration
async def test_change_with_raceplan_confirmed(backend: FakeBackend) -> None:
    """Templates, startlists and raceplans are deleted before the copy."""
    backend.time_events = [TEMPLATE]
    backend.startlists = [{"id": "sl1"}]
    backend.raceplans = [{"id": "rp1"}]

    informasjon = await change_event_format(
        "t", EVENT_ID, "Sprint kompakt", confirmed=True
    )

    assert backend.calls == [
        "delete time event t1",
        "delete startlist sl1",
        "delete raceplans",
        "copy Sprint kompakt",
    ]
    assert "må lages på nytt" in informasjon


@pytest.mark.integration
@pytest.mark.parametrize(
    "has",
    [
        {"time_events": [TEMPLATE, FINISH]},
        {"raceclass_results": [{"raceclass": "G15"}]},
    ],
)
async def test_change_with_results_is_refused(backend: FakeBackend, has: dict) -> None:
    for key, value in has.items():
        setattr(backend, key, value)
    backend.raceplans = [{"id": "rp1"}]
    with pytest.raises(Exception, match="har resultater"):
        await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=True)
    assert backend.calls == []


@pytest.mark.integration
async def test_change_to_unknown_format(backend: FakeBackend) -> None:
    """The format is looked up first, so nothing is deleted if it is gone."""
    backend.time_events = [TEMPLATE]
    backend.startlists = [{"id": "sl1"}]
    backend.raceplans = [{"id": "rp1"}]
    with pytest.raises(Exception, match="Fant ikke formatet"):
        await change_event_format("t", EVENT_ID, "Borte", confirmed=True)
    assert backend.calls == []
    assert backend.event_format is None


@pytest.mark.integration
async def test_change_with_startlists_but_no_raceplan(backend: FakeBackend) -> None:
    """Raceplans are deleted only if there is one (deleting none failed)."""
    backend.startlists = [{"id": "sl1"}]
    await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=True)
    assert backend.calls == ["delete startlist sl1", "copy Sprint kompakt"]


@pytest.mark.integration
async def test_passing_after_check_stops_the_change(
    backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A passing recorded after the check is not deleted, and stops the change."""
    reads = iter([[TEMPLATE], [TEMPLATE, FINISH]])

    async def get_time_events(self, token, event_id):  # noqa: ANN001, ANN202
        return next(reads)

    monkeypatch.setattr(
        TimeEventsAdapter, "get_time_events_by_event_id", get_time_events
    )
    with pytest.raises(Exception, match="har resultater"):
        await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=True)
    assert backend.calls == []


# --- The events page --------------------------------------------------------------


@pytest.fixture
async def admin(client: _TestClient) -> _TestClient:
    await login(client, "admin")
    return client


@pytest.mark.integration
async def test_create_event_copies_format(
    admin: _TestClient, backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = []

    async def create_event(self, token, event):  # noqa: ANN001, ANN202
        created.append(event)
        return EVENT_ID

    monkeypatch.setattr(EventsAdapter, "create_event", create_event)
    resp = await admin.post(
        "/events",
        data={
            "create_manual": "1",
            "name": "Test",
            "date_of_event": "2026-12-02",
            "time_of_event": "09:00:00",
            "timezone": "Europe/Oslo",
            "competition_format": "Sprint kompakt",
            "organiser": "",
            "webpage": "",
            "information": "",
        },
        allow_redirects=False,
    )
    assert resp.status == web.HTTPSeeOther.status_code
    assert URL(resp.headers["Location"]).path == "/tasks"
    assert created[0]["competition_format"] == "Sprint kompakt"
    assert backend.calls == ["copy Sprint kompakt"]


@pytest.mark.integration
async def test_change_format_on_events_page(
    admin: _TestClient, backend: FakeBackend
) -> None:
    """Without confirmation the user gets the reason, and nothing is changed."""
    backend.raceplans = [{"id": "rp1"}]
    data = {
        "change_format": "1",
        "event_id": EVENT_ID,
        "new_competition_format": "Sprint kompakt",
    }

    resp = await admin.post("/events", data=data, allow_redirects=False)
    assert resp.status == web.HTTPSeeOther.status_code
    assert "Bekreft" in URL(resp.headers["Location"]).query["informasjon"]
    assert backend.calls == []

    resp = await admin.post(
        "/events",
        data={**data, "confirm_delete_raceplan": "on"},
        allow_redirects=False,
    )
    query = URL(resp.headers["Location"]).query
    assert query["event_id"] == EVENT_ID
    assert query["informasjon"].startswith("Formatet er byttet til Sprint kompakt.")
    assert backend.calls == ["delete raceplans", "copy Sprint kompakt"]


@pytest.mark.integration
async def test_events_page_shows_format_change(
    admin: _TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The format name is read-only; "Bytt format" lists the formats."""
    event = {
        "id": EVENT_ID,
        "name": "Test",
        "competition_format": "Sprint kompakt",
        "timezone": "Europe/Oslo",
        "organiser": "Lyn",
    }
    formats = [SPRINT, {"id": "f2", "name": "Interval Start", "datatype": "x"}]

    async def get_event(self, token, event_id):  # noqa: ANN001, ANN202
        return dict(event)

    async def get_competition_format(self, token, event):  # noqa: ANN001, ANN202
        return SPRINT

    async def get_competition_formats(self, token):  # noqa: ANN001, ANN202
        return formats

    monkeypatch.setattr(EventsAdapter, "get_event", get_event)
    monkeypatch.setattr(EventsAdapter, "get_competition_format", get_competition_format)
    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_formats", get_competition_formats
    )

    resp = await admin.get(f"/events?event_id={EVENT_ID}")
    assert resp.status == 200  # noqa: PLR2004
    html = await resp.text()
    assert "<b>Sprint kompakt</b>" in html
    assert "name=competition_format" not in html  # the update keeps the name
    assert 'name=change_format value="  Bytt format  "' in html
    assert '<option value="Sprint kompakt" selected>' in html
    assert '<option value="Interval Start" >' in html


@pytest.mark.integration
async def test_update_event_keeps_the_format_name(
    admin: _TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stale or edited form can't change the format name past the guard."""
    updates = []

    async def get_event(self, token, event_id):  # noqa: ANN001, ANN202
        return {"id": EVENT_ID, "competition_format": "Sprint kompakt"}

    async def update_event(self, token, event_id, request_body):  # noqa: ANN001, ANN202
        updates.append(request_body)
        return "204"

    monkeypatch.setattr(EventsAdapter, "get_event", get_event)
    monkeypatch.setattr(EventsAdapter, "update_event", update_event)
    resp = await admin.post(
        "/events",
        data={
            "update": "1",
            "event_id": EVENT_ID,
            "name": "Test",
            "date_of_event": "2026-12-02",
            "time_of_event": "09:00:00",
            "timezone": "Europe/Oslo",
            "competition_format": "Interval Start",
            "organiser": "",
            "webpage": "",
            "information": "",
        },
        allow_redirects=False,
    )
    assert resp.status == web.HTTPSeeOther.status_code
    assert updates[0]["competition_format"] == "Sprint kompakt"


@pytest.mark.integration
async def test_settings_delete_confirmation_escapes_the_name(
    admin: _TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A format name is text in the confirm dialog, never code."""
    name = """Sprint '); alert(1); //" <b>"""

    async def get_competition_formats(self, token):  # noqa: ANN001, ANN202
        return [{"id": "f1", "name": name, "datatype": "interval_start"}]

    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_formats", get_competition_formats
    )
    resp = await admin.get("/settings")
    assert resp.status == 200  # noqa: PLR2004
    html = await resp.text()
    start = html.index("onsubmit='") + len("onsubmit='")
    handler = html[start : html.index("'", start)]
    assert handler.startswith('return confirm("Slette formatet Sprint \\u0027);')
    assert "<b>" not in handler
    assert handler.endswith('");')
