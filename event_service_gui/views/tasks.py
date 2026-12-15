"""Resource module for main view."""

import logging

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import (
    ContestantsAdapter,
    EventsAdapter,
    RaceclassesAdapter,
    RaceplansAdapter,
    StartAdapter,
    TimeEventsAdapter,
)
from event_service_gui.services import TimeEventsService

from .utils import (
    check_login,
    delete_start_lists,
    delete_time_events,
    error_message,
    get_event,
    get_event_format_info,
    raise_error,
)


class Tasks(web.View):
    """Class representing the main view."""

    async def get(self) -> web.Response:
        """Get route function that return the tasks page."""
        try:
            event_id = self.request.rel_url.query["event_id"]
        except Exception:
            event_id = ""
        try:
            informasjon = self.request.rel_url.query["informasjon"]
        except Exception:
            informasjon = ""
        user = await check_login(self)
        try:
            event = await get_event(user["token"], event_id)

            task_status = await get_task_status(user["token"], event_id)
            event_format, origin = {}, {}
            if event_id:
                event_format, origin = await get_event_format_info(
                    user["token"], event_id
                )

            return await aiohttp_jinja2.render_template_async(
                "tasks.html",
                self.request,
                {
                    "lopsinfo": "Admin: Sette rennet",
                    "origin": origin,
                    "event": event,
                    "event_format": event_format,
                    "event_id": event_id,
                    "informasjon": informasjon,
                    "task_status": task_status,
                    "username": user["name"],
                },
            )
        except Exception as e:
            raise_error(self, e)

    async def post(self) -> web.Response:
        """Post route function that updates a collection of klasses."""
        user = await check_login(self)

        informasjon = ""
        action = ""
        form = await self.request.post()
        event_id = str(form["event_id"])
        event = await get_event(user["token"], event_id)

        try:
            if "generate_startlist" in form:
                informasjon = await StartAdapter().generate_startlist_for_event(
                    user["token"], event_id
                )
            elif "generate_next_race" in form:
                informasjon = await TimeEventsService().generate_next_race_templates(
                    user["token"], event
                )
                informasjon += await TimeEventsService().shuffle_semi_final_templates(
                    user["token"], event_id
                )
            elif "publish_event" in form:
                published_value = str(form["publish_event"])
                if published_value not in {"true", "false"}:
                    raise web.HTTPBadRequest(reason="Ugyldig publiseringsstatus.")
                published = published_value == "true"
                request_body = {
                    "name": event["name"],
                    "date_of_event": event["date_of_event"],
                    "time_of_event": event["time_of_event"],
                    "timezone": event["timezone"],
                    "competition_format": event.get("competition_format"),
                    "organiser": event["organiser"],
                    "webpage": event["webpage"],
                    "information": event["information"],
                    "published": published,
                    "id": event_id,
                }
                await EventsAdapter().update_event(
                    user["token"], event_id, request_body
                )
                informasjon = (
                    "Arrangementet er publisert."
                    if published
                    else "Arrangementet er av-publisert."
                )

            elif "delete_all_cont" in form:
                await ContestantsAdapter().delete_all_contestants(
                    user["token"], event_id
                )
                informasjon = "Alle deltakerne er slettet."
            elif "delete_all_raceplans" in form:
                await RaceplansAdapter().delete_raceplans(user["token"], event_id)
                informasjon = "Alle kjøreplanene er slettet."
            elif "delete_all_raceclasses" in form:
                await RaceclassesAdapter().delete_all_raceclasses(
                    user["token"], event_id
                )
                informasjon = "Alle løpsklassene er slettet."
            elif "delete_time_events" in form:
                informasjon = await delete_time_events(user["token"], event_id)
            elif "delete_start_lists" in form:
                informasjon = await delete_start_lists(user["token"], event_id)
        except Exception as e:
            informasjon = error_message(self, e)

        info = f"action={action}&informasjon={informasjon}"
        raise web.HTTPSeeOther(location=f"/tasks?event_id={event_id}&{info}")


async def get_task_status(token: str, event_id: str) -> dict:
    """Generate a status of event preparation."""
    task_status = {}
    # contestants informasjon
    contestants = await ContestantsAdapter().get_all_contestants(token, event_id)
    i_missing_bib = 0
    for contestant in contestants:
        if contestant["bib"] is None:
            i_missing_bib += 1
    task_status["no_of_contestants"] = len(contestants)
    if len(contestants) > 0:
        task_status["done_2"] = True
    else:
        task_status["done_2"] = False

    task_status["bib_missing"] = i_missing_bib
    if i_missing_bib == 0 and len(contestants) > 0:
        task_status["done_5"] = True
    else:
        task_status["done_5"] = False

    # raceclasses informasjon
    raceclasses = await RaceclassesAdapter().get_raceclasses(token, event_id)
    i_missing_startorder = 0
    for klasse in raceclasses:
        if klasse["order"] is None:
            i_missing_startorder += 1
    task_status["no_of_raceclasses"] = len(raceclasses)
    if len(raceclasses) > 0:
        task_status["done_3"] = True
    else:
        task_status["done_3"] = False
    task_status["no_of_startorder_missing"] = i_missing_startorder
    if (i_missing_startorder == 0) and (len(raceclasses) > 0):
        task_status["done_4"] = True
    else:
        task_status["done_4"] = False

    # raceplan informasjon
    races = await RaceplansAdapter().get_all_races(token, event_id)
    task_status["no_of_races"] = len(races)
    if len(races) > 0:
        task_status["done_6"] = True
        raceplans = await RaceplansAdapter().get_all_raceplans(token, event_id)
        if len(raceplans) == 1:
            task_status[
                "raceplan_validation"
            ] = await RaceplansAdapter().validate_raceplan(token, raceplans[0]["id"])
    else:
        task_status["done_6"] = False

    # start list
    startlist = await StartAdapter().get_all_starts_by_event(token, event_id)
    if len(startlist) > 0:
        task_status["no_of_starts"] = len(startlist[0]["start_entries"])
        task_status["done_8"] = True
    else:
        task_status["done_8"] = False

    # qualification - next race
    next_race_templates = []
    passeringer = await TimeEventsAdapter().get_time_events_by_event_id(token, event_id)
    for passering in passeringer:
        if passering["timing_point"] == "Template":
            next_race_templates.append(passering)
            logging.debug(passering)

    if len(next_race_templates) > 0:
        task_status["no_of_next_race"] = len(next_race_templates)
        task_status["done_9"] = True
    else:
        task_status["done_9"] = False

    return task_status
