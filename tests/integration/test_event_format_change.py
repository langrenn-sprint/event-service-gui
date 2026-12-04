"""Integration test cases for the event's own copy of its format (#235).

A new event gets its own copy of the chosen format (PUT
/events/{id}/format), so editing the format on the settings page doesn't
change it. Changing the event's format is
- allowed before the raceplan,
- with a raceplan, startlists or next-race templates, only after the user has
  confirmed that they are deleted,
- refused once the event has results (passings or raceclass results).
"""

import json
from pathlib import Path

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
from event_service_gui.views import tasks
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
    assert backend.event_format == {**SPRINT, "based_on": "Sprint kompakt"}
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
    """The copy is stored first, then templates, startlists and raceplans go."""
    backend.time_events = [TEMPLATE]
    backend.startlists = [{"id": "sl1"}]
    backend.raceplans = [{"id": "rp1"}]

    informasjon = await change_event_format(
        "t", EVENT_ID, "Sprint kompakt", confirmed=True
    )

    assert backend.calls == [
        "copy Sprint kompakt",
        "delete time event t1",
        "delete startlist sl1",
        "delete raceplans",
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
    assert backend.calls == ["copy Sprint kompakt", "delete startlist sl1"]


@pytest.mark.integration
async def test_passing_recorded_meanwhile_is_kept(
    backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the templates found in the check are deleted, never a passing."""
    backend.time_events = [TEMPLATE]
    store = EventsAdapter.set_event_format

    async def set_event_format(self, token, event_id, competition_format):  # noqa: ANN001, ANN202
        backend.time_events.append(FINISH)  # recorded while the change runs
        await store(self, token, event_id, competition_format)

    monkeypatch.setattr(EventsAdapter, "set_event_format", set_event_format)
    await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=True)
    assert backend.calls == ["copy Sprint kompakt", "delete time event t1"]
    assert backend.time_events == [FINISH]


@pytest.mark.integration
async def test_rejected_format_deletes_nothing(
    backend: FakeBackend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If event-service rejects the format (e.g. an invalid time), the
    raceplan, startlists and templates are kept."""
    backend.time_events = [TEMPLATE]
    backend.startlists = [{"id": "sl1"}]
    backend.raceplans = [{"id": "rp1"}]

    async def set_event_format(self, token, event_id, competition_format):  # noqa: ANN001, ANN202
        raise web.HTTPBadRequest(reason="Error - 422: invalid time_between_heats.")

    monkeypatch.setattr(EventsAdapter, "set_event_format", set_event_format)
    with pytest.raises(web.HTTPBadRequest):
        await change_event_format("t", EVENT_ID, "Sprint kompakt", confirmed=True)
    assert backend.calls == []
    assert backend.time_events == [TEMPLATE]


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
    assert backend.calls == ["copy Sprint kompakt", "delete raceplans"]


def kompakt() -> dict:
    """The standard format "Sprint kompakt", as stored in a service."""
    c_format = json.loads(
        Path(
            "event_service_gui/config/competition_format_individual_sprint.json"
        ).read_text()
    )
    return {**c_format, "id": "f1"}


@pytest.fixture
def events_page(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The event page's backend: event, its copy (or none) and the templates."""
    page = {
        "event": {
            "id": EVENT_ID,
            "name": "Test",
            "competition_format": "Sprint kompakt",
            "timezone": "Europe/Oslo",
            "organiser": "Lyn",
        },
        "copy": {**kompakt(), "based_on": "Sprint kompakt"},
        "templates": [kompakt(), {"id": "f2", "name": "Interval Start"}],
    }

    async def get_event(self, token, event_id):  # noqa: ANN001, ANN202
        return dict(page["event"])

    async def get_event_format(self, token, event_id):  # noqa: ANN001, ANN202
        return page["copy"]

    async def get_competition_formats(self, token):  # noqa: ANN001, ANN202
        return page["templates"]

    async def get_by_name(self, token, name):  # noqa: ANN001, ANN202
        return next((t for t in page["templates"] if t["name"] == name), {})

    monkeypatch.setattr(EventsAdapter, "get_event", get_event)
    monkeypatch.setattr(EventsAdapter, "get_event_format", get_event_format)
    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_formats", get_competition_formats
    )
    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_format_by_name", get_by_name
    )
    return page


@pytest.mark.integration
async def test_events_page_shows_format_change(
    admin: _TestClient, events_page: dict
) -> None:
    """The format name is read-only; "Bytt format" lists the formats."""
    resp = await admin.get(f"/events?event_id={EVENT_ID}")
    assert resp.status == 200  # noqa: PLR2004
    html = await resp.text()
    assert "<b>Sprint kompakt</b>" in html
    assert "name=competition_format " not in html  # the update keeps the name
    assert 'name=change_format value="  Bytt format  "' in html
    assert '<option value="Sprint kompakt" selected>' in html
    assert '<option value="Interval Start" >' in html


@pytest.mark.integration
@pytest.mark.parametrize(
    ("copy_change", "expected"),
    [
        ({}, "Basert på <b>Sprint kompakt</b>."),
        (
            {"time_between_heats": "00:09:00"},
            "Basert på <b>Sprint kompakt</b>, endret.",
        ),
        ({"based_on": "Slettet mal"}, "Basert på <b>Slettet mal</b> (finnes ikke"),
        ({"based_on": None}, "ikke lagret hvilken mal"),
    ],
)
async def test_events_page_shows_format_origin(
    admin: _TestClient, events_page: dict, copy_change: dict, expected: str
) -> None:
    events_page["copy"] |= copy_change
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    assert expected in html
    assert ("endret" in html) == ("endret" in expected)
    # The copy's fields, without an editable name, and "Lagre som ny mal":
    assert 'name=update_format value="  Lagre formatet  "' in html
    assert 'name=time_between_heats value="' in html
    assert 'type=hidden name=name value="Sprint kompakt"' in html
    assert 'name=save_as_template value="  Lagre som ny mal  "' in html


@pytest.mark.integration
async def test_events_page_without_own_copy(
    admin: _TestClient, events_page: dict
) -> None:
    """An older event shows the global format; saving gives it its own copy."""
    events_page["copy"] = {}
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    assert "har ingen egen kopi" in html
    assert 'name=update_format value="  Lagre formatet  "' in html


def edit_form(c_format: dict, **extra: str) -> dict:
    """The event page's format form, as the browser posts it."""
    form = {
        "update_format": "1",
        "event_id": EVENT_ID,
        "id": c_format["id"],
        "name": c_format["name"],
        "datatype": c_format["datatype"],
        "starting_order": c_format["starting_order"],
        "start_procedure": c_format["start_procedure"],
        "time_between_groups": c_format["time_between_groups"],
        "time_between_rounds": c_format["time_between_rounds"],
        "time_between_heats": c_format["time_between_heats"],
        "max_no_of_contestants_in_raceclass": str(
            c_format["max_no_of_contestants_in_raceclass"]
        ),
        "max_no_of_contestants_in_race": str(c_format["max_no_of_contestants_in_race"]),
        "rounds_ranked_classes": str(c_format["rounds_ranked_classes"]),
        "rounds_non_ranked_classes": str(c_format["rounds_non_ranked_classes"]),
        "ranked_new_max_no_of_contestants": "",
        "non_ranked_new_max_no_of_contestants": "",
    }
    for rank_type in ["ranked", "non_ranked"]:
        for i, race_config in enumerate(c_format[f"race_config_{rank_type}"], 1):
            form[f"{rank_type}_{i}_max_no_of_contestants"] = str(
                race_config["max_no_of_contestants"]
            )
            for key in ["rounds", "no_of_heats", "from_to"]:
                form[f"{rank_type}_{i}_{key}"] = str(race_config[key])
    return form | extra


@pytest.mark.integration
async def test_edit_event_format(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """The edited copy is saved without based_on, which event-service keeps."""
    data = edit_form(events_page["copy"], time_between_heats="00:09:00")
    resp = await admin.post("/events", data=data, allow_redirects=False)
    query = URL(resp.headers["Location"]).query
    assert query["informasjon"] == "Formatet for arrangementet er lagret."
    assert backend.calls == ["copy Sprint kompakt"]
    assert backend.event_format is not None
    assert backend.event_format["time_between_heats"] == "00:09:00"
    assert "based_on" not in backend.event_format
    assert backend.event_format["race_config_ranked"] == kompakt()["race_config_ranked"]


@pytest.mark.integration
async def test_edit_event_format_is_guarded(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """Editing the copy has the same guard as changing the format."""
    backend.raceplans = [{"id": "rp1"}]
    data = edit_form(events_page["copy"], time_between_heats="00:09:00")
    resp = await admin.post("/events", data=data, allow_redirects=False)
    assert "Bekreft" in URL(resp.headers["Location"]).query["informasjon"]
    assert backend.calls == []

    backend.time_events = [FINISH]
    data["confirm_delete_raceplan"] = "on"
    resp = await admin.post("/events", data=data, allow_redirects=False)
    assert "har resultater" in URL(resp.headers["Location"]).query["informasjon"]
    assert backend.calls == []


@pytest.mark.integration
async def test_edit_event_format_without_own_copy(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """An older event gets its own copy, based on the format with its name."""
    events_page["copy"] = {}
    await admin.post("/events", data=edit_form(kompakt()), allow_redirects=False)
    assert backend.event_format is not None
    assert backend.event_format["based_on"] == "Sprint kompakt"


@pytest.mark.integration
async def test_save_event_format_as_template(
    admin: _TestClient, events_page: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = []

    async def create(self, token, body):  # noqa: ANN001, ANN202
        created.append(body)
        return "201"

    async def get_competition_format(self, token, event):  # noqa: ANN001, ANN202
        return events_page["copy"]

    monkeypatch.setattr(CompetitionFormatAdapter, "create_competition_format", create)
    monkeypatch.setattr(EventsAdapter, "get_competition_format", get_competition_format)
    events_page["copy"]["time_between_heats"] = "00:09:00"
    data = {"save_as_template": "1", "event_id": EVENT_ID}

    # A taken name is refused; nothing is overwritten:
    resp = await admin.post(
        "/events", data={**data, "new_name": "Sprint kompakt"}, allow_redirects=False
    )
    assert "er i bruk" in URL(resp.headers["Location"]).query["informasjon"]
    assert created == []

    resp = await admin.post(
        "/events", data={**data, "new_name": " Sprint Lyn "}, allow_redirects=False
    )
    query = URL(resp.headers["Location"]).query
    assert query["informasjon"] == "Formatet er lagret som ny mal: Sprint Lyn."
    assert len(created) == 1
    assert created[0]["name"] == "Sprint Lyn"
    assert created[0]["time_between_heats"] == "00:09:00"
    assert "id" not in created[0]
    assert "based_on" not in created[0]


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


@pytest.mark.integration
async def test_ranked_configs_shown_without_non_ranked(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """The ranked configs don't depend on the non-ranked ones, and the format
    can be saved with no non-ranked configs."""
    events_page["copy"]["race_config_non_ranked"] = []
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    assert "name=ranked_new_max_no_of_contestants" in html
    assert "name=ranked_1_max_no_of_contestants" in html

    data = edit_form(events_page["copy"])
    del data["non_ranked_new_max_no_of_contestants"]  # as if the row were missing
    resp = await admin.post("/events", data=data, allow_redirects=False)
    query = URL(resp.headers["Location"]).query
    assert query["informasjon"] == "Formatet for arrangementet er lagret."
    assert backend.event_format is not None
    assert backend.event_format["race_config_non_ranked"] == []


# --- Finding the templates and the event's format (teammate feedback) -------------


@pytest.fixture
def tasks_page(events_page: dict, monkeypatch: pytest.MonkeyPatch) -> dict:
    """The tasks page, without its task status lookups."""

    async def get_task_status(token, event_id):  # noqa: ANN001, ANN202
        return {"done_6": False}

    monkeypatch.setattr(tasks, "get_task_status", get_task_status)
    return events_page


@pytest.mark.integration
@pytest.mark.parametrize(
    ("copy", "expected"),
    [
        ("same", "Format: <b>Sprint kompakt</b>, basert på Sprint kompakt<br>"),
        (
            "changed",
            "Format: <b>Sprint kompakt</b>, basert på Sprint kompakt, endret<br>",
        ),
        ("none", "Format: <b>Sprint kompakt</b> (bruker malen, ingen egen kopi)<br>"),
    ],
)
async def test_tasks_page_shows_the_event_format(
    admin: _TestClient, tasks_page: dict, copy: str, expected: str
) -> None:
    """Step 1b shows the event's format and leads to it, not to the templates."""
    if copy == "changed":
        tasks_page["copy"]["time_between_heats"] = "00:09:00"
    elif copy == "none":
        tasks_page["copy"] = {}
    html = await (await admin.get(f"/tasks?event_id={EVENT_ID}")).text()
    assert "1b. Arrangement: Rennformat" in html
    assert expected in html
    assert f'href="/events?event_id={EVENT_ID}#format" class="btn' in html
    assert "action=/settings" not in html


@pytest.mark.integration
async def test_templates_menu_and_links_for_admin_only(
    admin: _TestClient, events_page: dict
) -> None:
    """Only admin may change templates in competition-format-service."""
    url = f"/events?event_id={EVENT_ID}"
    html = await (await admin.get(url)).text()
    assert '<a id="myFormats" href="/settings">Formatmaler</a>' in html
    assert '<a href="/settings">Administrer maler</a>' in html
    assert "name=save_as_template" in html
    assert "id=format" in html

    await login(admin, "event-admin")  # the same client, now as event-admin
    html = await (await admin.get(url)).text()
    assert "myFormats" not in html
    assert "Administrer maler" not in html
    assert "name=save_as_template" not in html
    assert "name=change_format" in html  # event-admin still chooses the format


@pytest.mark.integration
async def test_missing_standard_formats_hint(
    admin: _TestClient, events_page: dict
) -> None:
    """Standard formats that aren't templates yet are named, with where to load them."""
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    hint = "Standardformat som ikke er lastet inn: Individual Sprint, Sprint alle til finale."
    assert hint in html
    assert 'Last dem inn under <a href="/settings">Formatmaler</a>' in html

    events_page["templates"] = [
        {"id": f"f{i}", **f}
        for i, f in enumerate(
            CompetitionFormatAdapter().get_standard_competition_formats()
        )
    ]
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    assert "Standardformat som ikke er lastet inn" not in html


@pytest.mark.integration
async def test_templates_page_explains_itself(
    admin: _TestClient, events_page: dict
) -> None:
    html = await (await admin.get("/settings")).text()
    assert "<title>Formatmaler" in html or ">Formatmaler<" in html
    assert "Et arrangement får sin egen kopi av malen det velger" in html


@pytest.mark.integration
async def test_templates_page_search_filter_and_menu(
    admin: _TestClient, events_page: dict
) -> None:
    """Search on name, filter on type, and a menu with a link to each format.

    The filtering itself runs in the browser; this checks what it works on.
    """
    events_page["templates"] = [
        {**kompakt(), "id": "f1", "name": "sprint b"},
        {"id": "f2", "name": "Interval Start", "datatype": "interval_start"},
        {**kompakt(), "id": "f3", "name": "Sprint A"},
    ]
    html = await (await admin.get("/settings")).text()
    assert "id=format-search" in html
    assert '<option value="interval_start">Intervallstart</option>' in html
    # Sorted on name, ignoring case; each menu item links to its format:
    links = [
        html.index(f'<a href="#format-{i}">{name}</a>')
        for i, name in [
            ("f2", "Interval Start"),
            ("f3", "Sprint A"),
            ("f1", "sprint b"),
        ]
    ]
    assert links == sorted(links)
    assert (
        '<section class="format-block" id="format-f3" data-name="sprint a" '
        'data-type="individual_sprint">'
    ) in html
    assert "3 formater" in html


@pytest.mark.integration
async def test_templates_page_save_returns_to_the_format(
    admin: _TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def update(self, token, body):  # noqa: ANN001, ANN202
        return "Oppdatert competition format 204."

    monkeypatch.setattr(CompetitionFormatAdapter, "update_competition_format", update)
    form = edit_form(kompakt())
    form.pop("update_format")
    form.pop("event_id")
    resp = await admin.post(
        "/settings", data={**form, "update": "1"}, allow_redirects=False
    )
    location = resp.headers["Location"]
    assert location.endswith("#format-f1")
    assert URL(location).query["informasjon"] == "Oppdatert competition format 204."
