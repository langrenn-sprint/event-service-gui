"""Integration test cases for the event's competition format (#235).

Pages branch on the format's datatype, never on its name, so get_event adds
the datatype of the event's format. The event's own copy of the format is
used if it has one. Otherwise the global format with the event's format
name, as for events created before events got their own copy.

The adapters talk to fake event- and competition-format-services.
"""

import pytest
from aiohttp import web

from event_service_gui.views.utils import get_event

EVENT_ID = "e1"
SPRINT = {"name": "Sprint kompakt", "datatype": "individual_sprint"}
INTERVAL = {"name": "Intervallstart kort", "datatype": "interval_start"}


class FakeServices:
    """Events, event format copies and global formats in memory."""

    def __init__(self) -> None:
        self.event = {"id": EVENT_ID, "name": "Test", "competition_format": ""}
        self.event_format: dict | None = None  # the event's own copy
        self.formats: list[dict] = [SPRINT, INTERVAL]  # the global formats
        self.format_status = 200  # status for GET /events/{id}/format
        self.queries: list[str] = []  # names asked for at competition-formats

    async def get_event(self, request: web.Request) -> web.Response:
        return web.json_response(self.event)

    async def get_event_format(self, request: web.Request) -> web.Response:
        if self.format_status != 200:  # noqa: PLR2004
            return web.json_response({"detail": "error"}, status=self.format_status)
        if self.event_format is None:
            return web.json_response({"detail": "not found"}, status=404)
        return web.json_response(self.event_format)

    async def get_formats(self, request: web.Request) -> web.Response:
        name = request.query.get("name", "")
        self.queries.append(name)
        return web.json_response([f for f in self.formats if f["name"] == name])


@pytest.fixture
async def services(aiohttp_server, monkeypatch: pytest.MonkeyPatch) -> FakeServices:
    fake = FakeServices()
    app = web.Application()
    app.router.add_get("/events/{id}", fake.get_event)
    app.router.add_get("/events/{id}/format", fake.get_event_format)
    app.router.add_get("/competition-formats", fake.get_formats)
    server = await aiohttp_server(app)
    url = str(server.make_url("")).rstrip("/")
    monkeypatch.setattr(
        "event_service_gui.adapters.events_adapter.EVENT_SERVICE_URL", url
    )
    monkeypatch.setattr(
        "event_service_gui.adapters.competition_format_adapter.COMPETITION_FORMAT_SERVICE_URL",
        url,
    )
    return fake


@pytest.mark.integration
@pytest.mark.parametrize("competition_format", [SPRINT, INTERVAL])
async def test_datatype_from_global_format_by_name(
    services: FakeServices, competition_format: dict
) -> None:
    """Without its own copy, the event uses the global format with its name."""
    services.event["competition_format"] = competition_format["name"]
    event = await get_event("t", EVENT_ID)
    assert event["datatype"] == competition_format["datatype"]
    assert services.queries == [competition_format["name"]]


@pytest.mark.integration
async def test_datatype_from_event_copy_first(services: FakeServices) -> None:
    """The event's own copy wins over a global format with the same name."""
    services.event["competition_format"] = SPRINT["name"]
    services.event_format = {**SPRINT, "datatype": "interval_start"}
    event = await get_event("t", EVENT_ID)
    assert event["datatype"] == "interval_start"
    assert services.queries == []


@pytest.mark.integration
@pytest.mark.parametrize("name", ["", "Slettet format"])
async def test_no_format_gives_empty_datatype(
    services: FakeServices, name: str
) -> None:
    """An event without a format, or with one that is gone, has no datatype."""
    services.event["competition_format"] = name
    event = await get_event("t", EVENT_ID)
    assert event["datatype"] == ""


@pytest.mark.integration
async def test_no_event_id_gives_no_lookup(services: FakeServices) -> None:
    event = await get_event("t", "")
    assert "datatype" not in event
    assert services.queries == []


@pytest.mark.integration
async def test_event_format_error_is_raised(services: FakeServices) -> None:
    """Only "not found" falls back to the global format."""
    services.event["competition_format"] = SPRINT["name"]
    services.format_status = 500
    with pytest.raises(web.HTTPBadRequest, match="500"):
        await get_event("t", EVENT_ID)
    services.format_status = 401
    with pytest.raises(Exception, match="Login expired"):
        await get_event("t", EVENT_ID)
