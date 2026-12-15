"""Resource module for main view."""

import datetime as dt
import logging
from urllib.parse import urlencode

import aiohttp_jinja2
from aiohttp import web
from aiohttp_session import get_session

from event_service_gui.adapters import EventsAdapter
from event_service_gui.services import preview_link

from .users import format_time
from .utils import (
    ADMIN_ROLE,
    check_login,
    copy_format_to_event,
    error_message,
    get_event,
    get_format_templates,
    raise_error,
)

# Roles that may make preview links (#251), the same that may edit the event:
PREVIEW_ROLES = (ADMIN_ROLE, "event-admin")
NO_ACCESS_PREVIEW = (
    "Du har ikke tilgang til å lage forhåndsvisningslenker. "
    "Krever rollen admin eller event-admin."
)
# Session key for a new preview link, shown once on the next page.
PREVIEW_LINK_KEY = "new_preview_link"


def new_preview_link(event_id: str) -> dict:
    """Return a new preview link for the event: path and when it expires.

    The page adds the address the admin sees in the browser, so the link
    works behind a proxy.
    """
    token, expires = preview_link.make_token(event_id)
    query = urlencode({"event_id": event_id, "preview": token})
    expires_iso = dt.datetime.fromtimestamp(expires, tz=dt.UTC).isoformat()
    return {"path": f"/start?{query}", "expires": format_time(expires_iso)}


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

            # The templates to choose from when the event is created:
            competition_formats = await get_format_templates(user) if create_new else []
            # a new preview link is shown once:
            session = await get_session(self.request)
            new_link = session.pop(PREVIEW_LINK_KEY, None)

            return await aiohttp_jinja2.render_template_async(
                "events.html",
                self.request,
                {
                    "action": action,
                    "competition_formats": competition_formats,
                    "create_new": create_new,
                    "local_time_now": local_time_now,
                    "lopsinfo": "Informasjon",
                    "event": event,
                    "event_id": event_id,
                    "informasjon": informasjon,
                    "username": user["name"],
                    "can_preview": user["role"] in PREVIEW_ROLES,
                    "preview_available": preview_link.is_available(),
                    "preview_link": new_link,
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
                    "organiser": form["organiser"],
                    "webpage": form["webpage"],
                    "information": form["information"],
                }
                event_id = await EventsAdapter().create_event(
                    user["token"], request_body
                )
                # The event gets its own copy of the chosen template, which
                # also sets the event's format name:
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
                    # The format is changed under "Rediger oppsett"; keep the
                    # name the event has now:
                    "competition_format": (
                        await EventsAdapter().get_event(user["token"], event_id)
                    ).get("competition_format"),
                    "organiser": form["organiser"],
                    "webpage": form["webpage"],
                    "information": form["information"],
                    # PUT replaces the event, so the flag is always sent:
                    "published": "published" in form,
                    "id": event_id,
                }
                await EventsAdapter().update_event(
                    user["token"], event_id, request_body
                )
                informasjon = "Arrangementinformasjonen er oppdatert."
            elif "preview_link" in form:
                event_id = str(form["event_id"])
                if user["role"] in PREVIEW_ROLES:
                    session = await get_session(self.request)
                    session[PREVIEW_LINK_KEY] = new_preview_link(event_id)
                    informasjon = "Ny forhåndsvisningslenke er laget."
                else:
                    informasjon = NO_ACCESS_PREVIEW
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
