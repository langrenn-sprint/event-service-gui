"""Resource module for main view."""

import logging
from urllib.parse import urlencode

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter

from .utils import (
    add_qualification_texts,
    check_login,
    error_message,
    format_from_form,
    get_event,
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
            event["name"] = "Formatmaler"
            competition_formats = (
                await CompetitionFormatAdapter().get_competition_formats(user["token"])
            )
            competition_formats.sort(key=lambda c: c["name"].casefold())
            for c_format in competition_formats:
                add_qualification_texts(c_format)

            return await aiohttp_jinja2.render_template_async(
                "settings.html",
                self.request,
                {
                    "competition_formats": competition_formats,
                    "event": event,
                    "event_id": "",
                    "informasjon": informasjon,
                    "lopsinfo": "Formatmaler",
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
        anchor = ""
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
                anchor = f"#format-{form['id']}"  # back to the saved format
        except Exception as e:
            informasjon = error_message(self, e)

        query = urlencode({"informasjon": informasjon})
        raise web.HTTPSeeOther(location=f"/settings?{query}{anchor}")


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
