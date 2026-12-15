"""Integration test cases for the CSV export /csv (#252).

Errors on /csv are handled as on the other pages: an expired login sends
the user to the login page, other errors send the user to the main page
with a message, and the redirect for an unpublished event passes through.
Before, any error gave a bare 500 page.
"""

from http import HTTPStatus

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient as _TestClient

from event_service_gui.adapters import RaceplansAdapter
from event_service_gui.adapters.login_errors import LoginExpiredError
from event_service_gui.views.utils import NOT_PUBLISHED, error_text

from .fake_http import FakeHttp
from .test_publish import events, location  # noqa: F401
from .test_system_status import login

PAGE = "/csv?event_id=e1&action=raceplan"


@pytest.fixture
def races(monkeypatch: pytest.MonkeyPatch, events: dict) -> list:  # noqa: F811
    """Race plan for e1; set .append(error) on the list to make it fail."""
    result: list = [{"raceclass": "G11", "order": 1, "start_time": "12:00:00"}]

    async def get_all_races(*_) -> list:
        if result and isinstance(result[-1], Exception):
            raise result[-1]
        return result

    monkeypatch.setattr(RaceplansAdapter, "get_all_races", get_all_races)
    return result


@pytest.mark.integration
async def test_csv(client: _TestClient, races: list) -> None:
    await login(client, "event-admin")
    resp = await client.get(PAGE)
    assert resp.status == HTTPStatus.OK
    lines = (await resp.text()).splitlines()
    assert len(lines) == 2  # header and one race
    assert "G11" in lines[1]


@pytest.mark.integration
@pytest.mark.parametrize(
    "error",
    [
        web.HTTPBadRequest(reason="Error - 500: Internal error."),
        Exception("Klassen mangler resultater"),
        TypeError("'NoneType' object is not subscriptable"),
    ],
)
async def test_backend_error_gives_message(
    client: _TestClient, races: list, error: Exception
) -> None:
    races.append(error)
    await login(client, "event-admin")
    resp = await client.get(PAGE, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp) == ("/", {"informasjon": error_text(error)})


@pytest.mark.integration
async def test_service_down_gives_message(client: _TestClient, events: dict) -> None:
    """No race-service at all: a message, not a 500 page."""
    await login(client, "event-admin")
    async with FakeHttp(passthrough=["http://127.0.0.1"]):
        resp = await client.get(PAGE, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    path, query = location(resp)
    assert path == "/"
    assert query["informasjon"]


@pytest.mark.integration
async def test_expired_login_goes_to_login_page(
    client: _TestClient, races: list
) -> None:
    races.append(LoginExpiredError("Login expired"))
    await login(client, "event-admin")
    resp = await client.get(PAGE, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp)[0] == "/login"


@pytest.mark.integration
async def test_unpublished_event_redirect_passes_through(
    client: _TestClient, races: list
) -> None:
    resp = await client.get(PAGE, allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp) == ("/", {"informasjon": NOT_PUBLISHED})


@pytest.mark.integration
async def test_unknown_action(client: _TestClient, races: list) -> None:
    """Before, an unknown action gave an empty CSV."""
    await login(client, "event-admin")
    resp = await client.get("/csv?event_id=e1&action=nope", allow_redirects=False)
    assert resp.status == HTTPStatus.SEE_OTHER
    assert location(resp) == ("/", {"informasjon": "Ukjent CSV-eksport: nope."})
