"""Resource module for main view."""

import logging

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter, EventsAdapter

from .utils import (
    add_qualification_texts,
    change_event_format,
    check_login,
    copy_format_to_event,
    edit_event_format,
    error_message,
    format_from_form,
    get_event,
    get_format_origin,
    load_standard_competition_formats,
    raise_error,
    save_event_format_as_template,
)


class Events(web.View):
    """Class representing the main view."""

    async def get(self) -> web.Response:
        """Get route function that return the events page."""
        try:
            event_id = self.request.rel_url.query["event_id"]
        except Exception:
            event_id = ""
        try:
            informasjon = self.request.rel_url.query["informasjon"]
        except Exception:
            informasjon = ""
        try:
            action = self.request.rel_url.query["action"]
        except Exception:
            action = ""

        user = await check_login(self)
        try:
            event = await get_event(user["token"], event_id)
            local_time_now = ""
            if event:
                local_time_now = EventsAdapter().get_local_time(event, "HH:MM")

            try:
                create_new = False
                new = self.request.rel_url.query["new"]
                if new != "":
                    create_new = True
            except Exception:
                create_new = False

            competition_formats = await get_competition_formats(user["token"])
            event_format, own_copy, origin = {}, False, {}
            if event_id:
                event_format, own_copy, origin = await get_event_format_info(
                    user["token"], event
                )

            return await aiohttp_jinja2.render_template_async(
                "events.html",
                self.request,
                {
                    "action": action,
                    "competition_formats": competition_formats,
                    "create_new": create_new,
                    "local_time_now": local_time_now,
                    "lopsinfo": "Informasjon",
                    "origin": origin,
                    "own_copy": own_copy,
                    "event": event,
                    "event_format": event_format,
                    "event_id": event_id,
                    "informasjon": informasjon,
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
        action = ""
        event_id = ""
        try:
            form = await self.request.post()
            logging.debug(f"Form {form}")
            # Create new event
            if "create_manual" in form:
                request_body = {
                    "name": form["name"],
                    "date_of_event": form["date_of_event"],
                    "time_of_event": form["time_of_event"],
                    "timezone": form["timezone"],
                    "competition_format": form["competition_format"],
                    "organiser": form["organiser"],
                    "webpage": form["webpage"],
                    "information": form["information"],
                }
                event_id = await EventsAdapter().create_event(
                    user["token"], request_body
                )
                # The event gets its own copy of the format:
                await copy_format_to_event(
                    user["token"], event_id, str(form["competition_format"])
                )
                informasjon = "Arrangementet er opprettet."
                action = "next_contestants"
                info = f"action={action}&informasjon={informasjon}"
                raise web.HTTPSeeOther(location=f"/tasks?event_id={event_id}&{info}")
            if "update" in form:
                # Update event
                event_id = str(form["event_id"])
                request_body = {
                    "name": form["name"],
                    "date_of_event": form["date_of_event"],
                    "time_of_event": form["time_of_event"],
                    "timezone": form["timezone"],
                    # Changed only with "Bytt format", which copies the format
                    # and checks results; keep the name the event has now:
                    "competition_format": (
                        await EventsAdapter().get_event(user["token"], event_id)
                    ).get("competition_format"),
                    "organiser": form["organiser"],
                    "webpage": form["webpage"],
                    "information": form["information"],
                    "id": event_id,
                }
                await EventsAdapter().update_event(
                    user["token"], event_id, request_body
                )
                informasjon = "Arrangementinformasjonen er oppdatert."
            elif "change_format" in form:
                event_id = str(form["event_id"])
                informasjon = await change_event_format(
                    user["token"],
                    event_id,
                    str(form["new_competition_format"]),
                    confirmed="confirm_delete_raceplan" in form,
                )
            elif "update_format" in form:
                event_id = str(form["event_id"])
                informasjon = await edit_event_format(
                    user["token"],
                    event_id,
                    format_from_form(form),
                    confirmed="confirm_delete_raceplan" in form,
                )
            elif "save_as_template" in form:
                event_id = str(form["event_id"])
                event = await EventsAdapter().get_event(user["token"], event_id)
                informasjon = await save_event_format_as_template(
                    user["token"], event, str(form["new_name"])
                )
            elif "delete" in form:
                event_id = str(form["event_id"])
                await EventsAdapter().delete_event(user["token"], event_id)
                informasjon = "Arrangementet er slettet."
                raise web.HTTPSeeOther(location=f"/?informasjon={informasjon}")
        except web.HTTPRedirection:
            raise  # redirects from the try body, not errors
        except Exception as e:
            informasjon = error_message(self, e)

        info = f"action={action}&informasjon={informasjon}"
        raise web.HTTPSeeOther(location=f"/events?event_id={event_id}&{info}")


async def get_competition_formats(token: str) -> list:
    """Get the competition formats. Load the standard formats if none exist."""
    competition_formats = await CompetitionFormatAdapter().get_competition_formats(
        token
    )
    if len(competition_formats) == 0:
        await load_standard_competition_formats(token)
        competition_formats = await CompetitionFormatAdapter().get_competition_formats(
            token
        )
    return competition_formats


async def get_event_format_info(token: str, event: dict) -> tuple[dict, bool, dict]:
    """Return the event's format, whether it is its own copy, and its origin.

    An older event without its own copy shows the global format with its
    name; saving it gives the event its own copy.
    """
    event_format = await EventsAdapter().get_event_format(token, event["id"])
    own_copy = bool(event_format)
    if not own_copy:
        event_format = await EventsAdapter().get_competition_format(token, event)
    origin = await get_format_origin(token, event_format) if own_copy else {}
    add_qualification_texts(event_format)  # after the origin, which compares
    return event_format, own_copy, origin
