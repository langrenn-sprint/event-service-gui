"""Export a template (formatmal) as a standard format file, for admin.

/format_export?id=<template id>. The file goes in
config/standard_formats/<datatype>/ in the repo, and becomes a template. An
event's own format is exported by saving it as a new template first.
"""

from urllib.parse import quote

from aiohttp import web

from event_service_gui.adapters import CompetitionFormatAdapter

from .utils import check_admin, format_file, raise_error

ADMIN_ONLY = "Kun admin kan eksportere maler. Logg inn som admin."


class FormatExport(web.View):
    """Class representing the export of a format to a JSON file."""

    async def get(self) -> web.Response:
        """Get route function that returns the template as a JSON file."""
        user = await check_admin(self, ADMIN_ONLY)
        template_id = self.request.rel_url.query.get("id", "")
        try:
            templates = await CompetitionFormatAdapter().get_competition_formats(
                user["token"]
            )
            c_format = next((t for t in templates if t["id"] == template_id), {})
            if not c_format:
                msg = "Fant ikke malen som skulle eksporteres."
                raise Exception(msg)
            _, file_name, text = format_file(c_format)
        except Exception as e:
            raise_error(self, e, location="/settings")
        return web.Response(
            text=text,
            content_type="application/json",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="{file_name.encode("ascii", "replace").decode()}"; '
                    f"filename*=UTF-8''{quote(file_name)}"
                )
            },
        )
