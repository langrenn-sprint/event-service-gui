"""Integration tests for raceplan rest-time warnings across views."""

from http import HTTPStatus

import pytest
from aiohttp.test_utils import TestClient as _TestClient

from event_service_gui.views import raceplans

from .test_system_status import login

EVENT = {
    "id": "e1",
    "name": "Test",
    "timezone": "Europe/Oslo",
    "organiser": "Test",
}
RACECLASS = {"name": "G11", "no_of_contestants": 6, "ranking": True}
RACES = [
    {
        "id": "q1",
        "raceclass": "G11",
        "round": "Q",
        "index": "A",
        "heat": 1,
        "order": 1,
        "start_time": "2026-12-15T09:00:00",
        "datatype": "individual_sprint",
        "no_of_contestants": 6,
        "max_no_of_contestants": 6,
    },
    {
        "id": "s1",
        "raceclass": "G11",
        "round": "S",
        "index": "A",
        "heat": 1,
        "order": 2,
        "start_time": "2026-12-15T09:05:00",
        "datatype": "individual_sprint",
        "no_of_contestants": 6,
        "max_no_of_contestants": 6,
    },
    {
        "id": "f1",
        "raceclass": "G11",
        "round": "F",
        "index": "A",
        "heat": 1,
        "order": 3,
        "start_time": "2026-12-15T09:10:00",
        "datatype": "individual_sprint",
        "no_of_contestants": 6,
        "max_no_of_contestants": 6,
    },
]


@pytest.mark.integration
@pytest.mark.parametrize("action", ["", "edit_mode", "edit_time", "edit_heat_interval"])
async def test_rest_time_warnings_are_shown_in_raceplan_views(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    async def get_event(*_) -> dict:
        return EVENT

    async def get_raceclasses(*_) -> list:
        return [RACECLASS]

    async def get_all_races(*_) -> list:
        return [dict(race) for race in RACES]

    async def get_all_raceplans(*_) -> list:
        return []

    monkeypatch.setattr(raceplans, "get_event", get_event)
    monkeypatch.setattr(
        raceplans.RaceclassesAdapter, "get_raceclasses", get_raceclasses
    )
    monkeypatch.setattr(raceplans.RaceplansAdapter, "get_all_races", get_all_races)
    monkeypatch.setattr(
        raceplans.RaceplansAdapter, "get_all_raceplans", get_all_raceplans
    )
    monkeypatch.setattr(raceplans, "get_qualification_text", lambda *_: "")
    await login(client, "admin")

    path = "/raceplans?event_id=e1"
    if action:
        path += f"&action={action}"
    response = await client.get(path)

    assert response.status == HTTPStatus.OK
    text = await response.text()
    assert "warning.png" in text
    assert 'title="For kort hviletid før semifinalene"' in text


@pytest.mark.integration
async def test_rest_time_warnings_are_shown_while_editing_one_heat(
    client: _TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def get_event(*_) -> dict:
        return EVENT

    async def get_raceclasses(*_) -> list:
        return [RACECLASS]

    async def get_all_races(*_) -> list:
        return [dict(race) for race in RACES]

    async def get_race_by_id(*_) -> dict:
        return dict(RACES[0])

    async def get_all_raceplans(*_) -> list:
        return []

    monkeypatch.setattr(raceplans, "get_event", get_event)
    monkeypatch.setattr(
        raceplans.RaceclassesAdapter, "get_raceclasses", get_raceclasses
    )
    monkeypatch.setattr(raceplans.RaceplansAdapter, "get_all_races", get_all_races)
    monkeypatch.setattr(raceplans.RaceplansAdapter, "get_race_by_id", get_race_by_id)
    monkeypatch.setattr(
        raceplans.RaceplansAdapter, "get_all_raceplans", get_all_raceplans
    )
    monkeypatch.setattr(raceplans, "get_qualification_text", lambda *_: "")
    await login(client, "admin")

    response = await client.get("/raceplans?event_id=e1&action=edit_one&race_id=q1")

    assert response.status == HTTPStatus.OK
    text = await response.text()
    assert "warning.png" in text
    assert 'title="For kort hviletid før semifinalene"' in text
