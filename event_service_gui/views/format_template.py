"""Resource module for one format template (formatmal), for admin.

/format_template?id=<id> has everything for one template: edit and save,
copy under a new name, export as JSON, and delete.
"""

import logging
from urllib.parse import urlencode

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter

from .settings import ADMIN_ONLY, copy_competition_format
from .utils import (
    add_qualification_texts,
    check_admin,
    error_message,
    format_file,
    format_from_form,
    get_event,
    get_format_templates,
    raise_error,
)


async def get_template(user: dict, template_id: str) -> dict:
    """Return the template with this id, or raise if there is none."""
    templates = await get_format_templates(user)
    template = next((t for t in templates if t["id"] == template_id), None)
    if template is None:
        msg = "Fant ikke malen. Den kan være slettet."
        raise Exception(msg)
    return template


class FormatTemplate(web.View):
    """Class representing the page of one format template."""

    async def get(self) -> web.Response:
        """Get route function that returns the template's page."""
        user = await check_admin(self, ADMIN_ONLY)
        template_id = self.request.rel_url.query.get("id", "")
        informasjon = self.request.rel_url.query.get("informasjon", "")
        try:
            template = await get_template(user, template_id)
            standard_files = {
                f["name"]: format_file(f)
                for f in CompetitionFormatAdapter().get_standard_competition_formats()
            }
            add_qualification_texts(template)
            event = await get_event(user["token"], "")
            event["name"] = template["name"]
            return await aiohttp_jinja2.render_template_async(
                "format_template.html",
                self.request,
                {
                    "c_format": template,
                    "event": event,
                    "event_id": "",
                    "informasjon": informasjon,
                    "lopsinfo": "Formatmal",
                    # (folder, file name, text) if the template is from a file:
                    "standard_file": standard_files.get(template["name"]),
                    "username": user["name"],
                },
            )
        except Exception as e:
            raise_error(self, e, location="/settings")

    async def post(self) -> web.Response:
        """Post route function: save, copy or delete the template."""
        user = await check_admin(self, ADMIN_ONLY)
        form = await self.request.post()
        template_id = str(form.get("id", ""))
        informasjon = ""
        location = "/format_template"
        try:
            logging.debug(f"Form {form}")
            adapter = CompetitionFormatAdapter()
            if "update" in form:
                informasjon = await adapter.update_competition_format(
                    user["token"], format_from_form(form)
                )
            elif "copy" in form:
                informasjon = await copy_competition_format(
                    user["token"], template_id, str(form["new_name"])
                )
                # Go on to the copy:
                new_name = str(form["new_name"]).strip()
                templates = await adapter.get_competition_formats(user["token"])
                template_id = next(
                    (t["id"] for t in templates if t["name"] == new_name), template_id
                )
            elif "delete" in form:
                template = await get_template(user, template_id)
                await adapter.delete_competition_format(user["token"], template_id)
                informasjon = f"Malen {template['name']} er slettet."
                location = "/settings"
        except Exception as e:
            informasjon = error_message(self, e)

        if location == "/settings":
            query = urlencode({"informasjon": informasjon})
        else:
            query = urlencode({"id": template_id, "informasjon": informasjon})
        raise web.HTTPSeeOther(location=f"{location}?{query}")
