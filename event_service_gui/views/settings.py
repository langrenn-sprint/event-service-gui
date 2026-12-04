"""Resource module for the format templates (formatmaler), for admin."""


import aiohttp_jinja2
from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter

from .utils import (
    check_admin,
    get_event,
    get_format_templates,
    raise_error,
)

ADMIN_ONLY = "Kun admin har tilgang til Formatmaler. Logg inn som admin."


class Settings(web.View):
    """Class representing the main view."""

    async def get(self) -> web.Response:
        """Get route function that return the settings page."""
        try:
            informasjon = self.request.rel_url.query["informasjon"]
        except Exception:
            informasjon = ""

        user = await check_admin(self, ADMIN_ONLY)
        try:
            event = await get_event(user["token"], "")
            event["name"] = "Formatmaler"
            # The templates from the files are created here when missing:
            competition_formats = await get_format_templates(user)
            standard_names = {
                f["name"]
                for f in CompetitionFormatAdapter().get_standard_competition_formats()
            }

            return await aiohttp_jinja2.render_template_async(
                "settings.html",
                self.request,
                {
                    "competition_formats": competition_formats,
                    "standard_names": standard_names,
                    "event": event,
                    "event_id": "",
                    "informasjon": informasjon,
                    "lopsinfo": "Formatmaler",
                    "username": user["name"],
                },
            )
        except Exception as e:
            raise_error(self, e)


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
