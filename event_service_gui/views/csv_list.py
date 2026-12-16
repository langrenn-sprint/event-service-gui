"""Resource module for csv export."""

import csv
import io

from aiohttp import web

from event_service_gui.adapters import (
    ContestantsAdapter,
    RaceclassResultsAdapter,
    RaceplansAdapter,
    StartAdapter,
)

from .utils import check_login, check_login_open, raise_error

# The exports /csv can make, given as ?action=:
ACTIONS = ("raceplan", "startlist", "contestants", "results")


class CsvList(web.View):
    """Class representing csv file export resource."""

    async def get(self) -> web.Response:
        """Ready route function."""
        informasjon = ""
        fields = []
        csvdata = []

        try:
            event_id = self.request.rel_url.query["event_id"]
            action = self.request.rel_url.query["action"]
        except Exception:
            informasjon = "Velg et arrangement og en handling for å vise innholdet."
            raise web.HTTPSeeOther(location=f"/?informasjon={informasjon}") from None

        if action not in ACTIONS:
            informasjon = f"Ukjent CSV-eksport: {action}."
            raise web.HTTPSeeOther(location=f"/?informasjon={informasjon}")

        try:
            user = await check_login_open(self)
            # The contestants export has personal data: logged-in users only (#253)
            if action == "contestants" and not user["loggedin"]:
                await check_login(self)

            if action == "raceplan":
                csvdata = await RaceplansAdapter().get_all_races(
                    user["token"], event_id
                )
                fields = get_fields_raceplan()
            elif action == "startlist":
                try:
                    race_round = self.request.rel_url.query["round"]
                except Exception:
                    race_round = ""
                csvdata = await get_startlist_data(event_id, user, race_round)
                fields = get_fields_startlist()
            elif action == "contestants":
                csvdata = await ContestantsAdapter().get_all_contestants(
                    user["token"], event_id
                )
                fields = get_fields_contestants()
            elif action == "results":
                try:
                    valgt_klasse = self.request.rel_url.query["klasse"]
                except Exception:
                    valgt_klasse = ""
                if valgt_klasse:
                    results = await RaceclassResultsAdapter().get_raceclass_result(
                        event_id, valgt_klasse
                    )
                    if results:
                        csvdata = results["ranking_sequence"]
                else:
                    results = await RaceclassResultsAdapter().get_all_raceclass_results(
                        event_id
                    )
                    if results:
                        for raceclass in results:
                            for entry in raceclass["ranking_sequence"]:
                                entry["raceclass"] = raceclass["raceclass"]
                                csvdata.append(entry)
                fields = get_fields_results(user)

            # convert to csv format
            output = io.StringIO()
            writer = csv.DictWriter(
                output, fieldnames=fields, delimiter=";", extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(csvdata)
            informasjon = output.getvalue()

            return web.Response(text=informasjon)
        except Exception as e:
            # 401 to the login page, other errors to the main page with a
            # message; redirects, e.g. for an unpublished event, pass through.
            raise_error(self, e)


async def get_startlist_data(event_id: str, user: dict, race_round: str) -> list:
    """Return list of start-entries, filtered on round."""
    filtered_startlist = []
    startlist = await StartAdapter().get_all_starts_by_event(user["token"], event_id)
    if race_round:
        races = await RaceplansAdapter().get_all_races(user["token"], event_id)
        for race in races:
            if race["round"] == race_round:
                filtered_startlist.extend(
                    start
                    for start in startlist[0]["start_entries"]
                    if start["race_id"] == race["id"]
                )
    else:
        filtered_startlist = startlist[0]["start_entries"]
    return filtered_startlist


def get_fields_raceplan() -> list:
    """Return field for display."""
    return [
        "raceclass",
        "order",
        "start_time",
        "no_of_contestants",
        "round",
        "index",
        "heat",
        "rule",
    ]


def get_fields_startlist() -> list:
    """Return field for display."""
    return [
        "bib",
        "starting_position",
        "scheduled_start_time",
        "name",
        "club",
    ]


def get_fields_contestants() -> list:
    """Return field for display."""
    return [
        "bib",
        "first_name",
        "last_name",
        "birth_date",
        "gender",
        "ageclass",
        "club",
        "team",
        "region",
        "email",
        "minidrett_id",
        "id",
        "seeding_points",
        "registration_date_time",
    ]


def get_fields_results(user: dict) -> list:
    """Return field for result display."""
    field_list = [
        "rank",
        "bib",
        "name",
        "club",
        "raceclass",
        "ageclass",
        "round",
        "time",
    ]
    if user["loggedin"]:
        field_list.append("minidrett_id")

    return field_list
