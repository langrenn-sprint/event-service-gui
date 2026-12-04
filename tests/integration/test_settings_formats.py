"""Integration test cases for the named competition formats on the settings page (#235).

Formats have their own names, and several can have the same datatype. "Last
inn standardformater" creates the standard formats whose names don't exist
yet and leaves the others as they are. The standard formats are the files
config/standard_formats/<datatype>/<name>.json, named after their type and
file, e.g. "Sprint \u2013 steinar v2". A format can be copied under a new
name, renamed, edited and deleted.

The adapter talks to a fake competition-format-service.
"""

import json
import uuid
from pathlib import Path

import pytest
from aiohttp import web
from multidict import MultiDict

from event_service_gui.adapters import CompetitionFormatAdapter
from event_service_gui.adapters import competition_format_adapter
from event_service_gui.adapters.competition_format_adapter import (
    STANDARD_FORMATS_DIR,
)
from event_service_gui.views.settings import copy_competition_format, format_from_form
from event_service_gui.views.utils import load_standard_competition_formats

DASH = "\u2013"


def standard(file: str) -> dict:
    """A standard format file, e.g. "individual_sprint/kompakt.json"."""
    return json.loads((STANDARD_FORMATS_DIR / file).read_text())


class FakeCompetitionFormatService:
    """Formats in memory; names must be unique, as in the real service."""

    def __init__(self) -> None:
        self.formats: dict[str, dict] = {}

    def add(self, competition_format: dict) -> str:
        format_id = str(uuid.uuid4())
        self.formats[format_id] = {**competition_format, "id": format_id}
        return format_id

    async def get_all(self, request: web.Request) -> web.Response:
        return web.json_response(list(self.formats.values()))

    async def create(self, request: web.Request) -> web.Response:
        body = await request.json()
        if "id" in body:
            return web.json_response({"detail": "id given"}, status=422)
        if any(f["name"] == body["name"] for f in self.formats.values()):
            return web.json_response({"detail": "already exist"}, status=400)
        format_id = self.add(body)
        return web.Response(
            status=201, headers={"Location": f"/competition-formats/{format_id}"}
        )


@pytest.fixture
async def service(aiohttp_server, monkeypatch: pytest.MonkeyPatch):
    fake = FakeCompetitionFormatService()
    app = web.Application()
    app.router.add_get("/competition-formats", fake.get_all)
    app.router.add_post("/competition-formats", fake.create)
    server = await aiohttp_server(app)
    monkeypatch.setattr(
        "event_service_gui.adapters.competition_format_adapter.COMPETITION_FORMAT_SERVICE_URL",
        str(server.make_url("")).rstrip("/"),
    )
    return fake


# --- Standard formats -------------------------------------------------------------


def test_standard_formats_are_named_after_type_and_file() -> None:
    formats = CompetitionFormatAdapter().get_standard_competition_formats()
    assert [(f["name"], f["datatype"]) for f in formats] == [
        (f"Sprint {DASH} alle til finale", "individual_sprint"),
        (f"Sprint {DASH} kompakt", "individual_sprint"),
        (f"Sprint {DASH} steinar v2", "individual_sprint"),
        (f"Intervallstart {DASH} standard", "interval_start"),
    ]


def test_standard_format_name_comes_from_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name in the file is ignored; the folder must match the datatype."""
    folder = tmp_path / "interval_start"
    folder.mkdir()
    (folder / "rask_15_s.json").write_text(
        json.dumps({"name": "Noe annet", "datatype": "interval_start"})
    )
    monkeypatch.setattr(competition_format_adapter, "STANDARD_FORMATS_DIR", tmp_path)
    formats = CompetitionFormatAdapter().get_standard_competition_formats()
    assert [f["name"] for f in formats] == [f"Intervallstart {DASH} rask 15 s"]

    (folder / "feil.json").write_text(json.dumps({"datatype": "individual_sprint"}))
    with pytest.raises(Exception, match="has datatype individual_sprint"):
        CompetitionFormatAdapter().get_standard_competition_formats()


@pytest.mark.integration
async def test_load_standard_formats_into_empty_service(
    service: FakeCompetitionFormatService,
) -> None:
    informasjon = await load_standard_competition_formats("t")
    names = sorted(f["name"] for f in service.formats.values())
    assert names == sorted(
        f["name"] for f in CompetitionFormatAdapter().get_standard_competition_formats()
    )
    assert "Lastet inn standardformat" in informasjon


@pytest.mark.integration
async def test_load_standard_formats_keeps_existing(
    service: FakeCompetitionFormatService,
) -> None:
    """Only missing names are created; an edited standard format is kept."""
    edited = standard("individual_sprint/steinar_v2.json")
    edited["name"] = f"Sprint {DASH} steinar v2"
    edited["time_between_heats"] = "00:09:00"
    edited_id = service.add(edited)
    service.add({**edited, "name": "Eget format"})

    informasjon = await load_standard_competition_formats("t")

    assert service.formats[edited_id]["time_between_heats"] == "00:09:00"
    names = [f["name"] for f in service.formats.values()]
    assert names.count(f"Sprint {DASH} steinar v2") == 1
    assert "Eget format" in names
    standard_count = len(CompetitionFormatAdapter().get_standard_competition_formats())
    assert len(names) == standard_count + 1
    assert "steinar" not in informasjon

    assert await load_standard_competition_formats("t") == (
        "Alle standardformatene finnes allerede."
    )


# --- Copy -------------------------------------------------------------------------


@pytest.mark.integration
async def test_copy_format(service: FakeCompetitionFormatService) -> None:
    original_id = service.add(
        {**standard("individual_sprint/kompakt.json"), "name": "Sprint kompakt"}
    )

    informasjon = await copy_competition_format("t", original_id, "  Sprint lokal  ")

    copies = [f for f in service.formats.values() if f["name"] == "Sprint lokal"]
    assert len(copies) == 1
    assert copies[0]["id"] != original_id
    assert (
        copies[0]["race_config_ranked"]
        == (service.formats[original_id]["race_config_ranked"])
    )
    assert "Sprint lokal" in informasjon


@pytest.mark.integration
async def test_copy_format_needs_free_name(
    service: FakeCompetitionFormatService,
) -> None:
    original_id = service.add(
        {**standard("interval_start/standard.json"), "name": "Interval Start"}
    )
    with pytest.raises(Exception, match="navn"):
        await copy_competition_format("t", original_id, " ")
    with pytest.raises(web.HTTPBadRequest, match="already exist"):
        await copy_competition_format("t", original_id, "Interval Start")
    assert len(service.formats) == 1


# --- Edit -------------------------------------------------------------------------


def test_format_from_form_interval_start() -> None:
    """Saving an interval start format failed before (it has no race configs)."""
    form = MultiDict(
        {
            "id": "f1",
            "name": " Intervallstart 15 s ",
            "datatype": "interval_start",
            "starting_order": "Draw",
            "start_procedure": "Interval Start",
            "time_between_groups": "00:10:00",
            "intervals": "00:00:15",
            "max_no_of_contestants_in_raceclass": "9999",
            "max_no_of_contestants_in_race": "9999",
            "update": "Lagre",
        }
    )
    assert format_from_form(form) == {
        "id": "f1",
        "name": "Intervallstart 15 s",
        "datatype": "interval_start",
        "starting_order": "Draw",
        "start_procedure": "Interval Start",
        "time_between_groups": "00:10:00",
        "intervals": "00:00:15",
        "max_no_of_contestants_in_raceclass": 9999,
        "max_no_of_contestants_in_race": 9999,
    }


def test_format_from_form_individual_sprint() -> None:
    sprint = standard("individual_sprint/kompakt.json")
    form = MultiDict(
        {
            "id": "f1",
            "name": "Sprint omdøpt",
            "datatype": "individual_sprint",
            "starting_order": sprint["starting_order"],
            "start_procedure": sprint["start_procedure"],
            "time_between_groups": sprint["time_between_groups"],
            "time_between_rounds": sprint["time_between_rounds"],
            "time_between_heats": sprint["time_between_heats"],
            "max_no_of_contestants_in_raceclass": str(
                sprint["max_no_of_contestants_in_raceclass"]
            ),
            "max_no_of_contestants_in_race": str(
                sprint["max_no_of_contestants_in_race"]
            ),
            # The page shows lists and dicts with Python's quotes:
            "rounds_ranked_classes": str(sprint["rounds_ranked_classes"]),
            "rounds_non_ranked_classes": str(sprint["rounds_non_ranked_classes"]),
            "ranked_new_max_no_of_contestants": "",
            "non_ranked_new_max_no_of_contestants": "",
        }
    )
    for rank_type in ["ranked", "non_ranked"]:
        for i, race_config in enumerate(sprint[f"race_config_{rank_type}"], 1):
            form[f"{rank_type}_{i}_max_no_of_contestants"] = str(
                race_config["max_no_of_contestants"]
            )
            for key in ["rounds", "no_of_heats", "from_to"]:
                form[f"{rank_type}_{i}_{key}"] = str(race_config[key])

    result = format_from_form(form)
    assert result["name"] == "Sprint omdøpt"
    for key in [
        "rounds_ranked_classes",
        "rounds_non_ranked_classes",
        "race_config_ranked",
        "race_config_non_ranked",
    ]:
        assert result[key] == sprint[key]
