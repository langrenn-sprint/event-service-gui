"""Integration test cases for the event's own format and the format templates.

A new event gets its own copy of the chosen template (formatmal) with PUT
/events/{id}/format; all edits under "Rediger oppsett" change only that
copy, and admin can save it as a new template. Formatmaler (admin only) has
the templates; those from the files in config/standard_formats are created
when missing. Changing or editing the event's format is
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
from event_service_gui.views.utils import change_event_format, get_format_templates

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
    """The new event gets its own copy of the chosen template."""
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
    # The name is set from the copy, by event-service:
    assert "competition_format" not in created[0]
    assert backend.calls == ["copy Sprint kompakt"]
    assert backend.event_format == {**SPRINT, "based_on": "Sprint kompakt"}


def kompakt() -> dict:
    """The standard format kompakt, stored as "Sprint kompakt" in a service."""
    c_format = json.loads(
        Path(
            "event_service_gui/config/standard_formats/individual_sprint/kompakt.json"
        ).read_text()
    )
    return {**c_format, "id": "f1", "name": "Sprint kompakt"}


@pytest.fixture
def events_page(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The pages' backend: event, its copy ({} if none) and the templates.

    Templates created in competition-format-service (the file-based ones,
    when admin reads the list) are added to "templates" and "created".
    """
    page = {
        "event": {
            "id": EVENT_ID,
            "name": "Test",
            "competition_format": "Sprint kompakt",
            "timezone": "Europe/Oslo",
            "organiser": "Lyn",
        },
        "copy": {**kompakt(), "based_on": "Sprint kompakt", "description": "Kort."},
        "templates": [
            kompakt(),
            {"id": "f2", "name": "Interval Start", "datatype": "interval_start"},
        ],
        "created": [],
    }

    async def get_event(self, token, event_id):  # noqa: ANN001, ANN202
        return dict(page["event"])

    async def get_event_format(self, token, event_id):  # noqa: ANN001, ANN202
        return page["copy"]

    async def get_competition_formats(self, token):  # noqa: ANN001, ANN202
        return list(page["templates"])

    async def get_by_name(self, token, name):  # noqa: ANN001, ANN202
        return next((t for t in page["templates"] if t["name"] == name), {})

    async def create(self, token, body):  # noqa: ANN001, ANN202
        page["created"].append(body)
        page["templates"].append({**body, "id": f"new{len(page['created'])}"})
        return "201"

    monkeypatch.setattr(EventsAdapter, "get_event", get_event)
    monkeypatch.setattr(EventsAdapter, "get_event_format", get_event_format)
    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_formats", get_competition_formats
    )
    monkeypatch.setattr(
        CompetitionFormatAdapter, "get_competition_format_by_name", get_by_name
    )
    monkeypatch.setattr(CompetitionFormatAdapter, "create_competition_format", create)
    return page


@pytest.mark.integration
async def test_events_page_links_to_rediger_oppsett(
    admin: _TestClient, events_page: dict
) -> None:
    """The event page shows the format name and links to Rediger oppsett."""
    html = await (await admin.get(f"/events?event_id={EVENT_ID}")).text()
    assert "<b>Sprint kompakt</b>" in html
    assert f'<a href="/event_format?event_id={EVENT_ID}">Rediger oppsett</a>' in html
    assert "name=competition_format " not in html  # the update keeps the name
    for gone in ["change_format", "update_format", "save_as_template"]:
        assert gone not in html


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


# --- Rediger oppsett ---------------------------------------------------------------


def edit_form(c_format: dict, **extra: str) -> dict:
    """The format form on Rediger oppsett, as the browser posts it."""
    form = {
        "update_format": "1",
        "event_id": EVENT_ID,
        "id": c_format["id"],
        "name": c_format["name"],
        "description": c_format.get("description") or "",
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


OPPSETT = f"/event_format?event_id={EVENT_ID}"


async def post_oppsett(client: _TestClient, data: dict) -> str:
    """Post to Rediger oppsett and return the message it redirects with."""
    resp = await client.post("/event_format", data=data, allow_redirects=False)
    assert resp.status == web.HTTPSeeOther.status_code
    location = URL(resp.headers["Location"])
    assert location.path == "/event_format"
    assert location.query["event_id"] == EVENT_ID
    return location.query["informasjon"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("copy_change", "expected"),
    [
        ({}, "Basert på malen <b>Sprint kompakt</b>."),
        (
            {"time_between_heats": "00:09:00"},
            "Basert på malen <b>Sprint kompakt</b>, endret.",
        ),
        ({"description": "Endret bare beskrivelsen."}, "<b>Sprint kompakt</b>."),
        ({"based_on": "Slettet mal"}, "<b>Slettet mal</b> (finnes ikke"),
    ],
)
async def test_rediger_oppsett_shows_the_copy(
    admin: _TestClient, events_page: dict, copy_change: dict, expected: str
) -> None:
    """The copy's fields, a read-only name, where it came from, the description."""
    events_page["copy"] |= copy_change
    html = await (await admin.get(OPPSETT)).text()
    assert expected in html
    # "endret" is about the settings; the description documents the format:
    assert ("endret" in html) == ("endret" in expected)
    assert 'type=hidden name=name value="Sprint kompakt"' in html
    assert 'name=time_between_heats value="' in html
    assert ">" + events_page["copy"]["description"] + "</textarea>" in html
    assert (
        'name=update_format value="  Lagre oppsett  " class="btn btn-default" data-save>'
    ) in html
    assert '<form action=/event_format method=post class="track-changes">' in html
    assert "name=confirm_delete_raceplan data-no-change>" in html
    assert (
        'name=choose_template value="  Bytt mal  " class="btn btn-default" data-save>'
    ) in html
    # Like a template's page, in the event pages' colour; Bytt mal on its own:
    assert "<td colspan=3 id=headerblue>Bytt mal</td>" in html
    assert "<td colspan=2 id=headerblue>Andre handlinger</td>" in html
    assert html.index("Bytt mal</td>") < html.index("Andre handlinger</td>")


@pytest.mark.integration
async def test_rediger_oppsett_first_time(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """Without a copy, the event chooses a template, which is copied to it."""
    events_page["copy"] = {}
    events_page["templates"][0]["description"] = "Passer for små klasser."
    html = await (await admin.get(OPPSETT)).text()
    assert "Velg oppsett" in html
    assert '<option value="Sprint kompakt">' in html
    assert "Passer for små klasser." in html
    assert "update_format" not in html

    informasjon = await post_oppsett(
        admin,
        {"choose_template": "1", "event_id": EVENT_ID, "template": "Sprint kompakt"},
    )
    assert informasjon == "Formatet er byttet til Sprint kompakt."
    assert backend.calls == ["copy Sprint kompakt"]


@pytest.mark.integration
async def test_rediger_oppsett_saves_the_copy(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """Edits go to the event's copy only, without based_on (event-service keeps it)."""
    data = edit_form(
        events_page["copy"], time_between_heats="00:09:00", description=" Ny tekst. "
    )
    informasjon = await post_oppsett(admin, data)
    assert informasjon == "Formatet for arrangementet er lagret."
    assert backend.calls == ["copy Sprint kompakt"]  # stored as the event's copy
    assert backend.event_format is not None
    assert backend.event_format["time_between_heats"] == "00:09:00"
    assert backend.event_format["description"] == "Ny tekst."
    assert "based_on" not in backend.event_format
    assert backend.event_format["race_config_ranked"] == kompakt()["race_config_ranked"]
    assert events_page["created"] == []  # no template is changed or created


@pytest.mark.integration
async def test_rediger_oppsett_is_guarded(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """Editing has the same guard as changing the template."""
    backend.raceplans = [{"id": "rp1"}]
    data = edit_form(events_page["copy"], time_between_heats="00:09:00")
    assert "Bekreft" in await post_oppsett(admin, data)
    assert backend.calls == []

    backend.time_events = [FINISH]
    data["confirm_delete_raceplan"] = "on"
    assert "har resultater" in await post_oppsett(admin, data)
    assert backend.calls == []


@pytest.mark.integration
async def test_rediger_oppsett_change_template(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """Bytt mal: without confirmation the user gets the reason, then it changes."""
    backend.raceplans = [{"id": "rp1"}]
    data = {"choose_template": "1", "event_id": EVENT_ID, "template": "Sprint kompakt"}
    assert "Bekreft" in await post_oppsett(admin, data)
    assert backend.calls == []

    informasjon = await post_oppsett(admin, {**data, "confirm_delete_raceplan": "on"})
    assert informasjon.startswith("Formatet er byttet til Sprint kompakt.")
    assert backend.calls == ["copy Sprint kompakt", "delete raceplans"]


@pytest.mark.integration
async def test_rediger_oppsett_ranked_configs_without_non_ranked(
    admin: _TestClient, events_page: dict, backend: FakeBackend
) -> None:
    """The ranked configs show, and it saves, with no non-ranked configs."""
    events_page["copy"]["race_config_non_ranked"] = []
    html = await (await admin.get(OPPSETT)).text()
    assert "name=ranked_new_max_no_of_contestants" in html
    assert "name=ranked_1_max_no_of_contestants" in html

    data = edit_form(events_page["copy"])
    del data["non_ranked_new_max_no_of_contestants"]  # as if the row were missing
    assert await post_oppsett(admin, data) == "Formatet for arrangementet er lagret."
    assert backend.event_format is not None
    assert backend.event_format["race_config_non_ranked"] == []


@pytest.mark.integration
async def test_save_oppsett_as_template(admin: _TestClient, events_page: dict) -> None:
    """Admin saves the event's copy as a new template; nothing is overwritten."""
    events_page["copy"]["time_between_heats"] = "00:09:00"
    await admin.get(OPPSETT)  # (seeds the file-based templates as admin)
    events_page["created"].clear()
    data = {"save_as_template": "1", "event_id": EVENT_ID}

    informasjon = await post_oppsett(admin, {**data, "new_name": "Sprint kompakt"})
    assert "er i bruk" in informasjon
    assert events_page["created"] == []

    informasjon = await post_oppsett(admin, {**data, "new_name": " Sprint Lyn "})
    assert informasjon == "Formatet er lagret som ny mal: Sprint Lyn."
    [created] = events_page["created"]
    assert created["name"] == "Sprint Lyn"
    assert created["time_between_heats"] == "00:09:00"
    assert created["description"] == "Kort."
    assert "id" not in created
    assert "based_on" not in created


@pytest.mark.integration
async def test_save_oppsett_as_template_admin_only(
    admin: _TestClient, events_page: dict
) -> None:
    """Event-admin edits the event's copy, but can't save it as a template."""
    await login(admin, "event-admin")  # the same client, now as event-admin
    html = await (await admin.get(OPPSETT)).text()
    assert "name=update_format" in html
    assert 'name=choose_template value="  Bytt mal  "' in html
    assert "save_as_template" not in html
    assert "Andre handlinger" not in html  # only admin actions there
    assert "Formatmaler" not in html  # no menu item or link

    informasjon = await post_oppsett(
        admin, {"save_as_template": "1", "event_id": EVENT_ID, "new_name": "X"}
    )
    assert "Kun admin kan lagre oppsettet som ny mal." in informasjon
    assert events_page["created"] == []


# --- Step 1b on the tasks page -----------------------------------------------------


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
        ("none", "Ingen oppsett valgt"),
    ],
)
async def test_tasks_page_shows_the_event_format(
    admin: _TestClient, tasks_page: dict, copy: str, expected: str
) -> None:
    """Step 1b shows the event's format and leads to Rediger oppsett."""
    if copy == "changed":
        tasks_page["copy"]["time_between_heats"] = "00:09:00"
    elif copy == "none":
        tasks_page["copy"] = {}
    html = await (await admin.get(f"/tasks?event_id={EVENT_ID}")).text()
    assert "1b. Arrangement: Rennformat" in html
    assert expected in html
    button = "Velg oppsett" if copy == "none" else "Rediger oppsett"
    assert f'href="/event_format?event_id={EVENT_ID}" class="btn' in html
    assert f"  {button}  </a>" in html
    row = html.split("1b. Arrangement")[1].split("</tr>")[0]
    status = "<td id=red>Mangler</td>" if copy == "none" else "<td id=green>Utført</td>"
    assert status in row
    assert "/settings" not in html.split("1b. Arrangement")[1].split("</tr>")[0]


# --- Formatmaler -------------------------------------------------------------------


@pytest.mark.integration
async def test_formatmaler_for_admin_only(
    admin: _TestClient, events_page: dict
) -> None:
    """Admin has Formatmaler in the menu; other roles get the login page."""
    html = await (await admin.get(OPPSETT)).text()
    assert '<a id="myFormats" href="/settings">Formatmaler</a>' in html

    await login(admin, "event-admin")  # the same client, now as event-admin
    html = await (await admin.get(OPPSETT)).text()
    assert "myFormats" not in html
    resp = await admin.get("/settings", allow_redirects=False)
    assert resp.status == web.HTTPSeeOther.status_code
    assert URL(resp.headers["Location"]).path == "/login"


@pytest.mark.integration
async def test_formatmaler_seeds_the_file_templates(
    admin: _TestClient, events_page: dict
) -> None:
    """The templates from the files are created when missing, and only then."""
    standard = CompetitionFormatAdapter().get_standard_competition_formats()
    html = await (await admin.get("/settings")).text()
    assert sorted(c["name"] for c in events_page["created"]) == sorted(
        f["name"] for f in standard
    )
    for f in standard:
        assert f'data-name="{f["name"].lower()}"' in html
    assert "load_standard" not in html

    events_page["created"].clear()
    await admin.get("/settings")
    assert events_page["created"] == []  # all are there now


@pytest.mark.integration
async def test_format_templates_not_seeded_for_other_roles(events_page: dict) -> None:
    """Only admin may create templates, so only admin seeds them."""
    templates = await get_format_templates({"token": "t", "role": "event-admin"})
    assert [t["name"] for t in templates] == ["Interval Start", "Sprint kompakt"]
    assert events_page["created"] == []


# --- Export as JSON -----------------------------------------------------------------


@pytest.mark.integration
async def test_export_unknown_format(admin: _TestClient, events_page: dict) -> None:
    resp = await admin.get("/format_export?id=finnes-ikke", allow_redirects=False)
    assert resp.status == web.HTTPSeeOther.status_code
    location = URL(resp.headers["Location"])
    assert location.path == "/settings"
    assert "Fant ikke malen" in location.query["informasjon"]


@pytest.mark.integration
async def test_export_admin_only(admin: _TestClient, events_page: dict) -> None:
    await login(admin, "event-admin")  # the same client, now as event-admin
    html = await (await admin.get(OPPSETT)).text()
    assert "format_export" not in html
    resp = await admin.get("/format_export?id=f1", allow_redirects=False)
    assert resp.status == web.HTTPSeeOther.status_code
    assert URL(resp.headers["Location"]).path == "/login"


@pytest.mark.integration
async def test_tasks_page_with_raceplan(
    admin: _TestClient, tasks_page: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a raceplan, 1b is done and the oppsett is under se/endre."""

    async def get_task_status(token, event_id):  # noqa: ANN001, ANN202
        return {"done_6": True}

    monkeypatch.setattr(tasks, "get_task_status", get_task_status)
    html = await (await admin.get(f"/tasks?event_id={EVENT_ID}")).text()
    row = html.split("1b. Arrangement")[1].split("</tr>")[0]
    assert "<td id=green>Utført</td>" in row
    assert 'class="btn' not in row
    assert f'<a href="/event_format?event_id={EVENT_ID}">se/endre</a>' in row


# --- Deleting the event -----------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("page", ["/tasks", "/events"])
async def test_delete_event_asks_first(
    admin: _TestClient, tasks_page: dict, page: str
) -> None:
    """Deleting the event asks for confirmation, with the name as text, never code."""
    tasks_page["event"]["name"] = """Lyn's "sprint" <b>"""
    html = await (await admin.get(f"{page}?event_id={EVENT_ID}")).text()
    form = html[: html.index("name=delete value=")]
    form = form[form.rindex("<form action=/events method=post") :]
    assert "onsubmit='return confirm_delete(" in form
    handler = form[form.index("onsubmit='") + len("onsubmit='") :]
    handler = handler[: handler.index("'")]
    assert "\\u0027" in handler  # the apostrophe can't end the attribute
    assert "<b>" not in handler
    assert "blir slettet. Dette kan ikke angres." in handler


# --- Formatmaler: the list, and a page for each template ---------------------------


@pytest.mark.integration
async def test_formatmaler_lists_the_templates(
    admin: _TestClient, events_page: dict
) -> None:
    """A list to search and filter, sorted on name; each name links to its page."""
    events_page["templates"] = [
        {
            **kompakt(),
            "id": "f1",
            "name": "sprint b",
            "description": "Linje 1\nLinje 2",
        },
        {"id": "f2", "name": "Interval Start", "datatype": "interval_start"},
        {**kompakt(), "id": "f3", "name": "Sprint A"},
    ]
    html = await (await admin.get("/settings")).text()
    assert "Klikk på en mal" in html
    assert "id=format-search" in html
    assert '<option value="interval_start">Intervallstart</option>' in html
    links = [
        html.index(f'<a href="/format_template?id={i}">') for i in ["f2", "f3", "f1"]
    ]
    assert links == sorted(links)
    assert (
        '<tr class="format-block" data-name="sprint a" data-type="individual_sprint">'
    ) in html
    assert ">Linje 1\nLinje 2</td>" in html
    # The file-based templates (seeded) are marked; the others are made here:
    assert html.count("<td>fil</td>") == len(
        CompetitionFormatAdapter().get_standard_competition_formats()
    )
    assert html.count("<td>laget her</td>") == 3  # noqa: PLR2004
    # The editing is on each template's page:
    for gone in ["name=update", "name=copy", "name=delete", "format_export"]:
        assert gone not in html


TEMPLATE_PAGE = "/format_template?id=f1"


@pytest.mark.integration
async def test_template_page(admin: _TestClient, events_page: dict) -> None:
    """One template: its fields with an editable name, and all actions."""
    events_page["templates"][0]["description"] = "Beskrivelse av kompakt."
    html = await (await admin.get(TEMPLATE_PAGE)).text()
    assert "Mal: <b>Sprint kompakt</b>" in html
    assert "(sprint)" in html
    assert 'name=name value="Sprint kompakt" required' in html
    assert ">Beskrivelse av kompakt.</textarea>" in html
    assert 'name=update value="  Lagre  " class="btn btn-default" data-save>' in html
    assert '<form action=/format_template method=post class="track-changes">' in html
    assert 'name=copy value="  Kopier  " class="btn btn-default" data-save>' in html
    assert '<a href="/format_export?id=f1" class="btn btn-default">' in html
    # The browser saves the file; it has to be put in the repo by hand:
    assert "til nedlastingsmappen din" in html
    assert "legg fila i <code>config/standard_formats/individual_sprint/</code>" in html
    assert 'name=delete value="  Slett  "' in html
    assert "Malen er laget her." in html
    assert '<a href="/settings">Tilbake til Formatmaler</a>' in html


@pytest.mark.integration
async def test_template_page_for_a_file_template(
    admin: _TestClient, events_page: dict
) -> None:
    """A file-based template says which file, and that it comes back if deleted."""
    await admin.get("/settings")  # seeds the file-based templates
    template = next(
        c
        for c in events_page["templates"]
        if c["name"].endswith("kompakt") and c["id"] != "f1"
    )
    html = await (await admin.get(f"/format_template?id={template['id']}")).text()
    assert "config/standard_formats/individual_sprint/kompakt.json" in html
    assert "opprettes den igjen fra fila" in html


@pytest.mark.integration
async def test_template_page_saves(
    admin: _TestClient, events_page: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lagre saves the template and stays on its page."""
    saved = []

    async def update(self, token, body):  # noqa: ANN001, ANN202
        saved.append(body)
        return "Oppdatert competition format 204."

    monkeypatch.setattr(CompetitionFormatAdapter, "update_competition_format", update)
    form = edit_form(kompakt(), description="Om kompakt.")
    form.pop("update_format")
    form.pop("event_id")
    resp = await admin.post(
        "/format_template", data={**form, "update": "1"}, allow_redirects=False
    )
    location = URL(resp.headers["Location"])
    assert location.path == "/format_template"
    assert location.query["id"] == "f1"
    assert location.query["informasjon"] == "Oppdatert competition format 204."
    assert saved[0]["description"] == "Om kompakt."


@pytest.mark.integration
async def test_template_page_copies_and_opens_the_copy(
    admin: _TestClient, events_page: dict
) -> None:
    resp = await admin.post(
        "/format_template",
        data={"copy": "1", "id": "f1", "new_name": " Sprint Lyn "},
        allow_redirects=False,
    )
    location = URL(resp.headers["Location"])
    [created] = [c for c in events_page["created"] if c["name"] == "Sprint Lyn"]
    new = next(t for t in events_page["templates"] if t["name"] == "Sprint Lyn")
    assert location.query["id"] == new["id"] != "f1"
    assert location.query["informasjon"] == "Kopierte Sprint kompakt til Sprint Lyn."
    assert created["race_config_ranked"] == kompakt()["race_config_ranked"]


@pytest.mark.integration
async def test_template_page_deletes_and_goes_to_the_list(
    admin: _TestClient, events_page: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    deleted = []

    async def delete(self, token, my_id):  # noqa: ANN001, ANN202
        deleted.append(my_id)
        return "204"

    monkeypatch.setattr(CompetitionFormatAdapter, "delete_competition_format", delete)
    resp = await admin.post(
        "/format_template", data={"delete": "1", "id": "f1"}, allow_redirects=False
    )
    location = URL(resp.headers["Location"])
    assert location.path == "/settings"
    assert location.query["informasjon"] == "Malen Sprint kompakt er slettet."
    assert deleted == ["f1"]


@pytest.mark.integration
async def test_template_page_delete_asks_first(
    admin: _TestClient, events_page: dict
) -> None:
    """The name is text in the confirm dialog, never code."""
    name = """Sprint '); alert(1); //" <b>"""
    events_page["templates"] = [
        {"id": "f1", "name": name, "datatype": "interval_start"}
    ]
    html = await (await admin.get(TEMPLATE_PAGE)).text()
    start = html.index("onsubmit='return confirm(")
    handler = html[start + len("onsubmit='") :]
    handler = handler[: handler.index("'")]
    assert handler.startswith('return confirm("Slette malen Sprint \\u0027);')
    assert "<b>" not in handler


@pytest.mark.integration
async def test_template_page_unknown_template(
    admin: _TestClient, events_page: dict
) -> None:
    resp = await admin.get("/format_template?id=finnes-ikke", allow_redirects=False)
    location = URL(resp.headers["Location"])
    assert location.path == "/settings"
    assert "Fant ikke malen" in location.query["informasjon"]


@pytest.mark.integration
async def test_template_page_admin_only(admin: _TestClient, events_page: dict) -> None:
    await login(admin, "event-admin")  # the same client, now as event-admin
    for resp in [
        await admin.get(TEMPLATE_PAGE, allow_redirects=False),
        await admin.post(
            "/format_template", data={"delete": "1", "id": "f1"}, allow_redirects=False
        ),
    ]:
        assert URL(resp.headers["Location"]).path == "/login"


@pytest.mark.integration
async def test_export_template_as_json(admin: _TestClient, events_page: dict) -> None:
    """Admin downloads a template as a standard format file."""
    resp = await admin.get("/format_export?id=f1")
    assert resp.status == 200  # noqa: PLR2004
    assert resp.content_type == "application/json"
    assert resp.headers["Content-Disposition"] == (
        "attachment; filename=\"sprint_kompakt.json\"; filename*=UTF-8''sprint_kompakt.json"
    )
    content = json.loads(await resp.text())
    assert "id" not in content
    assert "name" not in content
    assert content["race_config_ranked"] == kompakt()["race_config_ranked"]


@pytest.mark.integration
async def test_rediger_oppsett_has_no_export(
    admin: _TestClient, events_page: dict
) -> None:
    """An event's format is exported by saving it as a template first."""
    html = await (await admin.get(OPPSETT)).text()
    assert "format_export" not in html
    assert "Fra malens side kan den eksporteres som JSON-fil." in html
    resp = await admin.get(f"/format_export?event_id={EVENT_ID}", allow_redirects=False)
    location = URL(resp.headers["Location"])
    assert location.path == "/settings"
    assert "Fant ikke malen" in location.query["informasjon"]


# --- Copilot review of #244 --------------------------------------------------------


@pytest.mark.integration
async def test_subheadings_are_readable(admin: _TestClient, events_page: dict) -> None:
    """Dark text on the grey configuration sub-headings (white was 1.5:1)."""
    html = await (await admin.get(OPPSETT)).text()
    assert ".format-subheading { color: #333; background-color: lightgray;" in html


@pytest.mark.integration
@pytest.mark.parametrize("source_exists", [True, False])
async def test_bytt_mal_when_the_source_template_is_gone(
    admin: _TestClient, events_page: dict, *, source_exists: bool
) -> None:
    """Without the source template, nothing is chosen, so any choice is a change."""
    if not source_exists:
        events_page["copy"]["based_on"] = "Slettet mal"
    html = await (await admin.get(OPPSETT)).text()
    form = html[html.index("Bytt mal</td>") :]
    form = form[: form.index("</select>")]
    placeholder = '<option value="" selected disabled>Velg mal</option>'
    assert (placeholder in form) == (not source_exists)
    assert (" selected>" in form) == source_exists  # the source template, if any


@pytest.mark.integration
@pytest.mark.parametrize("created_meanwhile", [True, False])
async def test_seeding_when_another_admin_creates_the_template(
    events_page: dict, monkeypatch: pytest.MonkeyPatch, *, created_meanwhile: bool
) -> None:
    """A duplicate refused because another admin page created it is no error."""
    standard = CompetitionFormatAdapter().get_standard_competition_formats()

    async def create(self, token, body):  # noqa: ANN001, ANN202
        if created_meanwhile:  # the other request was first
            events_page["templates"].append({**body, "id": f"other-{body['name']}"})
        raise web.HTTPBadRequest(reason="Error - 400: already exist.")

    monkeypatch.setattr(CompetitionFormatAdapter, "create_competition_format", create)
    admin_user = {"token": "t", "role": "admin"}
    if created_meanwhile:
        templates = await get_format_templates(admin_user)
        assert {f["name"] for f in standard} <= {t["name"] for t in templates}
    else:
        with pytest.raises(web.HTTPBadRequest, match="already exist"):
            await get_format_templates(admin_user)
