"""Integration test cases for contestants' personal data (#253).

Guests must not see contestants' Minidrett-ID on any page or export. The
contestants CSV export, and the contestants page with an action, need login.
Guests keep the plain contestants list and the seeding page, without it.
Logged-in users see it.

Birth date and email are not used (data minimisation): no page or export shows
them to anyone, even if the backend should send them.
"""

from http import HTTPStatus

import pytest
from aiohttp.test_utils import TestClient as _TestClient

from event_service_gui.adapters import (
    ContestantsAdapter,
    RaceclassesAdapter,
    RaceplansAdapter,
)
from event_service_gui.views.utils import PRIVATE_CONTESTANT_FIELDS, public_contestants

from .fake_http import FakeHttp
from .test_publish import events, location  # noqa: F401
from .test_system_status import login

# Made-up contestant; the private values are easy to find in a response.
# Birth date and email are here as if the backend still sent them.
CONTESTANT = {
    "id": "c1",
    "bib": 7,
    "first_name": "Testa",
    "last_name": "Testesen",
    "birth_date": "31.12.2099",
    "gender": "K",
    "ageclass": "J 11 år",
    "club": "Testklubben",
    "team": "",
    "region": "Testkrets",
    "email": "privat@example.invalid",
    "minidrett_id": "MI-0000-TEST",
    "seeding_points": None,
    "registration_date_time": "2026-12-01T12:00:00",
}
PRIVATE_VALUES = [CONTESTANT[field] for field in PRIVATE_CONTESTANT_FIELDS]
UNUSED_VALUES = [CONTESTANT["birth_date"], CONTESTANT["email"]]
GUEST = {"name": "Gjest", "loggedin": False, "token": ""}
LOGGED_IN = {"name": "kari", "loggedin": True, "token": "t"}
CONTESTANT_ACTIONS = [
    "all_attributes",
    "edit_mode",
    "delete_select",
    "update_one&id=c1",
    "new_manual",
    "new_from_file",
]


@pytest.fixture
def contestants(monkeypatch: pytest.MonkeyPatch, events: dict) -> None:  # noqa: F811
    """The backend with event e1, one contestant and no races."""

    async def all_contestants(*_) -> list:
        return [dict(CONTESTANT)]

    async def one_contestant(*_) -> dict:
        return dict(CONTESTANT)

    async def empty(*_) -> list:
        return []

    monkeypatch.setattr(ContestantsAdapter, "get_all_contestants", all_contestants)
    monkeypatch.setattr(
        ContestantsAdapter, "get_contestants_by_raceclass", all_contestants
    )
    monkeypatch.setattr(ContestantsAdapter, "get_contestant", one_contestant)
    monkeypatch.setattr(RaceclassesAdapter, "get_raceclasses", empty)
    monkeypatch.setattr(RaceplansAdapter, "get_all_races", empty)
    monkeypatch.setattr(RaceplansAdapter, "get_races_by_racesclass", empty)


async def page(client: _TestClient, path: str) -> str:
    """Get a page that must be shown (not redirected), and return its text."""
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(path)
    assert resp.status == HTTPStatus.OK
    assert resp.url.path == path.split("?")[0]
    return await resp.text()


def has_private_data(text: str) -> list:
    return [value for value in PRIVATE_VALUES if value in text]


def has_unused_data(text: str) -> list:
    return [value for value in UNUSED_VALUES if value in text]


# --- The helper -----------------------------------------------------------------


@pytest.mark.integration
def test_public_contestants() -> None:
    guest_view = public_contestants(GUEST, [CONTESTANT])
    assert not set(PRIVATE_CONTESTANT_FIELDS) & set(guest_view[0])
    assert guest_view[0]["first_name"] == "Testa"
    assert CONTESTANT["minidrett_id"]  # the original is not changed
    assert public_contestants(LOGGED_IN, [CONTESTANT]) == [CONTESTANT]


# --- CSV export -----------------------------------------------------------------


@pytest.mark.integration
async def test_guest_cannot_export_contestants(
    client: _TestClient, contestants: None
) -> None:
    resp = await client.get(
        "/csv?event_id=e1&action=contestants", allow_redirects=False
    )
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp)[0] == "/login"


@pytest.mark.integration
async def test_logged_in_user_exports_contestants(
    client: _TestClient, contestants: None
) -> None:
    await login(client, "event-admin")
    text = await page(client, "/csv?event_id=e1&action=contestants")
    assert has_private_data(text) == PRIVATE_VALUES
    assert has_unused_data(text) == []


# --- Contestants page -----------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("action", CONTESTANT_ACTIONS)
async def test_guest_gets_login_page_for_contestant_actions(
    client: _TestClient, contestants: None, action: str
) -> None:
    resp = await client.get(
        f"/contestants?event_id=e1&action={action}", allow_redirects=False
    )
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp)[0] == "/login"


@pytest.mark.integration
async def test_guest_sees_plain_list_without_private_data(
    client: _TestClient, contestants: None
) -> None:
    text = await page(client, "/contestants?event_id=e1")
    assert "Testesen" in text
    assert has_private_data(text) == []


@pytest.mark.integration
async def test_logged_in_user_sees_all_attributes(
    client: _TestClient, contestants: None
) -> None:
    await login(client, "contestant-admin")
    text = await page(client, "/contestants?event_id=e1&action=all_attributes")
    assert has_private_data(text) == PRIVATE_VALUES
    assert has_unused_data(text) == []


# --- Seeding page ---------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.parametrize("query", ["", "&klasse=J%2011%20%C3%A5r"])
async def test_guest_sees_seeding_without_private_data(
    client: _TestClient, contestants: None, query: str
) -> None:
    text = await page(client, f"/seeding?event_id=e1{query}")
    assert "Testesen" in text
    assert has_private_data(text) == []
    assert "Idrettsnr" not in text


@pytest.mark.integration
async def test_logged_in_user_sees_seeding_with_id(
    client: _TestClient, contestants: None
) -> None:
    await login(client, "event-admin")
    text = await page(client, "/seeding?event_id=e1")
    assert CONTESTANT["minidrett_id"] in text
    assert has_unused_data(text) == []


@pytest.mark.integration
@pytest.mark.parametrize("action", ["edit_mode", "update_one&id=c1", "new_manual"])
async def test_no_birth_date_or_email_in_contestant_forms(
    client: _TestClient, contestants: None, action: str
) -> None:
    await login(client, "admin")
    text = await page(client, f"/contestants?event_id=e1&action={action}")
    assert has_unused_data(text) == []
    for field in ("birth_date", "email"):
        assert f'name="{field}"' not in text, field
