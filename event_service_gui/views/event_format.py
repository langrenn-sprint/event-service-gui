"""Resource module for an event's own format: Rediger oppsett.

The event gets its own copy of the template (formatmal) chosen the first time;
all edits change only that copy. Admin can save the copy as a new template.
"""

import logging
from urllib.parse import urlencode

import aiohttp_jinja2
from aiohttp import web

from .utils import (
    ADMIN_ROLE,
    add_qualification_texts,
    change_event_format,
    check_login,
    edit_event_format,
    error_message,
    format_from_form,
    get_event,
    get_event_format_info,
    get_format_templates,
    raise_error,
    save_event_format_as_template,
)


class EventFormat(web.View):
    """Class representing the event's format page."""

    async def get(self) -> web.Response:
        """Get route function that returns the event's format page."""
        event_id = self.request.rel_url.query.get("event_id", "")
        informasjon = self.request.rel_url.query.get("informasjon", "")
        user = await check_login(self)
        try:
            event = await get_event(user["token"], event_id)
            templates = await get_format_templates(user)
            event_format, origin = await get_event_format_info(user["token"], event_id)
            add_qualification_texts(event_format)  # after the origin, which compares
            return await aiohttp_jinja2.render_template_async(
                "event_format.html",
                self.request,
                {
                    "event": event,
                    "event_format": event_format,
                    "event_id": event_id,
                    "informasjon": informasjon,
                    "lopsinfo": "Rediger oppsett",
                    "origin": origin,
                    "templates": templates,
                    "username": user["name"],
                },
            )
        except Exception as e:
            raise_error(self, e)

    async def post(self) -> web.Response:
        """Post route function: choose, change, edit or save the event's format."""
        user = await check_login(self)
        form = await self.request.post()
        event_id = str(form.get("event_id", ""))
        informasjon = ""
        try:
            logging.debug(f"Form {form}")
            confirmed = "confirm_delete_raceplan" in form
            if "choose_template" in form:
                informasjon = await change_event_format(
                    user["token"], event_id, str(form["template"]), confirmed=confirmed
                )
            elif "update_format" in form:
                informasjon = await edit_event_format(
                    user["token"], event_id, format_from_form(form), confirmed=confirmed
                )
            elif "save_as_template" in form:
                if user.get("role") != ADMIN_ROLE:
                    msg = "Kun admin kan lagre oppsettet som ny mal."
                    raise Exception(msg)
                event = await get_event(user["token"], event_id)
                informasjon = await save_event_format_as_template(
                    user["token"], event, str(form["new_name"])
                )
        except Exception as e:
            informasjon = error_message(self, e)

        query = urlencode({"event_id": event_id, "informasjon": informasjon})
        raise web.HTTPSeeOther(location=f"/event_format?{query}")
