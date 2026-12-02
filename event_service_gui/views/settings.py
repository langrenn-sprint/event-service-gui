"""Resource module for main view."""

import json
import logging
from typing import Any

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter

from .utils import (
    check_login,
    error_message,
    get_event,
    get_qualification_text,
    load_standard_competition_formats,
    raise_error,
)


class Settings(web.View):
    """Class representing the main view."""

    async def get(self) -> web.Response:
        """Get route function that return the settings page."""
        try:
            informasjon = self.request.rel_url.query["informasjon"]
        except Exception:
            informasjon = ""

        user = await check_login(self)
        try:
            event = await get_event(user["token"], "")
            event["name"] = "Globale innstillinger"
            competition_formats = (
                await CompetitionFormatAdapter().get_competition_formats(user["token"])
            )
            # enrich with qualification text
            for c_format in competition_formats:
                if c_format["datatype"] == "individual_sprint":
                    for race_config in c_format["race_config_ranked"]:
                        try:
                            from_to = race_config["from_to"]
                            next_race_q = {"round": "Q", "rule": from_to["Q"]["A"]}
                            race_config["next_race_desc"] = (
                                f"Q: {get_qualification_text(next_race_q)}"
                            )
                            next_race_sa = {"round": "SA", "rule": from_to["S"]["A"]}
                            race_config["next_race_desc"] += (
                                f" -- SA: {get_qualification_text(next_race_sa)}"
                            )
                            next_race_sc = {"round": "SC", "rule": from_to["S"]["C"]}
                            race_config["next_race_desc"] += (
                                f" -- SC: {get_qualification_text(next_race_sc)}"
                            )
                        except Exception as e:
                            logging.debug(e)

            return await aiohttp_jinja2.render_template_async(
                "settings.html",
                self.request,
                {
                    "competition_formats": competition_formats,
                    "event": event,
                    "event_id": "",
                    "informasjon": informasjon,
                    "lopsinfo": "Globale innstillinger",
                    "username": user["name"],
                },
            )
        except Exception as e:
            raise_error(self, e)

    async def post(self) -> web.Response:
        """Post route function that creates a collection of klasses."""
        # check login
        user = await check_login(self)

        informasjon = ""
        try:
            form = await self.request.post()
            logging.debug(f"Form {form}")
            adapter = CompetitionFormatAdapter()
            if "load_standard" in form:
                informasjon = await load_standard_competition_formats(user["token"])
            elif "copy" in form:
                informasjon = await copy_competition_format(
                    user["token"], str(form["id"]), str(form["new_name"])
                )
            elif "delete" in form:
                informasjon = await adapter.delete_competition_format(
                    user["token"], str(form["id"])
                )
            elif "update" in form:
                informasjon = await adapter.update_competition_format(
                    user["token"], format_from_form(form)
                )
        except Exception as e:
            informasjon = error_message(self, e)

        raise web.HTTPSeeOther(location=f"/settings?informasjon={informasjon}")


async def copy_competition_format(token: str, format_id: str, new_name: str) -> str:
    """Create a copy of a competition format under a new name."""
    new_name = new_name.strip()
    if not new_name:
        msg = "Kopien må ha et navn."
        raise Exception(msg)
    competition_formats = await CompetitionFormatAdapter().get_competition_formats(
        token
    )
    for c_format in competition_formats:
        if c_format["id"] == format_id:
            new_format = {k: v for k, v in c_format.items() if k != "id"}
            new_format["name"] = new_name
            await CompetitionFormatAdapter().create_competition_format(
                token, new_format
            )
            return f"Kopierte {c_format['name']} til {new_name}."
    msg = "Fant ikke formatet som skulle kopieres."
    raise Exception(msg)


def format_from_form(form: Any) -> dict:
    """Return the competition format edited in the form on the settings page."""
    request_body = {
        "id": str(form["id"]),
        "name": str(form["name"]).strip(),
        "datatype": str(form["datatype"]),
        "starting_order": str(form["starting_order"]),
        "start_procedure": str(form["start_procedure"]),
        "time_between_groups": str(form["time_between_groups"]),
        "max_no_of_contestants_in_raceclass": int(
            str(form["max_no_of_contestants_in_raceclass"])
        ),
        "max_no_of_contestants_in_race": int(
            str(form["max_no_of_contestants_in_race"])
        ),
    }
    if form["datatype"] == "interval_start":
        request_body["intervals"] = str(form["intervals"])
    elif form["datatype"] == "individual_sprint":
        request_body |= {
            "time_between_rounds": str(form["time_between_rounds"]),
            "time_between_heats": str(form["time_between_heats"]),
            "rounds_ranked_classes": json.loads(
                str(form["rounds_ranked_classes"]).replace("'", '"')
            ),
            "rounds_non_ranked_classes": json.loads(
                str(form["rounds_non_ranked_classes"]).replace("'", '"')
            ),
            "race_config_ranked": get_config_from_form(dict(form), "ranked"),
            "race_config_non_ranked": get_config_from_form(dict(form), "non_ranked"),
        }
    return request_body


def get_config_from_form(form: dict, rank_type: str) -> list:
    """Get settings for sprint race-config set-up."""
    race_settings = []
    for i in range(50):
        if f"{rank_type}_{i}_max_no_of_contestants" in form:
            if form[f"{rank_type}_{i}_max_no_of_contestants"]:
                rounds = form[f"{rank_type}_{i}_rounds"].replace("'", '"')
                no_of_heats = form[f"{rank_type}_{i}_no_of_heats"].replace("'", '"')
                from_to = form[f"{rank_type}_{i}_from_to"].replace("'", '"')
                new_set = {
                    "max_no_of_contestants": int(
                        form[f"{rank_type}_{i}_max_no_of_contestants"]
                    ),
                    "rounds": json.loads(rounds),
                    "no_of_heats": json.loads(no_of_heats),
                    "from_to": json.loads(from_to),
                }
                race_settings.append(new_set)
    if form[f"{rank_type}_new_max_no_of_contestants"]:
        rounds = form[f"{rank_type}_new_rounds"].replace("'", '"')
        no_of_heats = form[f"{rank_type}_new_no_of_heats"].replace("'", '"')
        from_to = form[f"{rank_type}_new_from_to"].replace("'", '"')
        new_set = {
            "max_no_of_contestants": int(
                form[f"{rank_type}_new_max_no_of_contestants"]
            ),
            "rounds": json.loads(rounds),
            "no_of_heats": json.loads(no_of_heats),
            "from_to": json.loads(from_to),
        }
        race_settings.append(new_set)
    return race_settings
