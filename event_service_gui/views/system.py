"""Resource module for system view."""

import logging
from urllib.parse import urlencode

import aiohttp_jinja2
from aiohttp import web

from event_service_gui.services import SystemStatusService
from event_service_gui.services.system_status_service import PAUSE_HOURS

from .utils import check_admin, check_admin_api, check_csrf_token, get_csrf_token


async def get_system_info() -> dict:
    """Get system info with live health check, or an error dict on failure."""
    try:
        return await SystemStatusService().get_live_system_info()
    except Exception as e:
        logging.exception("Error reading system status")
        return {"has_status": False, "warnings": [], "services": None, "error": str(e)}


class System(web.View):
    """Class representing the system view: instance, backup and database status."""

    async def get(self) -> web.Response:
        """Get route function that returns the system page."""
        informasjon = self.request.rel_url.query.get("informasjon", "")
        user = await check_admin(self)
        system_info = await get_system_info()

        event = {"name": "Systemstatus", "organiser": "Ikke valgt"}
        return await aiohttp_jinja2.render_template_async(
            "system.html",
            self.request,
            {
                "lopsinfo": "System",
                "event": event,
                "event_id": "",
                "informasjon": informasjon,
                "username": user["name"],
                "system": system_info,
                "csrf_token": await get_csrf_token(self.request),
                "pause_hours": PAUSE_HOURS,
            },
        )


class SystemStatus(web.View):
    """Class representing the system status as JSON, polled by the system page."""

    async def get(self) -> web.Response:
        """Get route function that returns the same system info as the page."""
        await check_admin_api(self)
        system_info = await get_system_info()
        return web.json_response(system_info, headers={"Cache-Control": "no-store"})


class SystemBackup(web.View):
    """Class representing pause and resume of backups (event-service-gui#245)."""

    async def post(self) -> web.Response:
        """Pause (action=pause, hours=1|24|none) or resume (action=resume) backups.

        Writes the control file read by the deploy scripts before each
        backup, then redirects to the system page with a message.
        """
        user = await check_admin(self)
        form = await self.request.post()
        await check_csrf_token(self.request, form)

        action = form.get("action")
        hours = form.get("hours", "24")
        if action not in ("pause", "resume") or (
            action == "pause" and hours not in PAUSE_HOURS
        ):
            raise web.HTTPBadRequest(text="Ugyldig valg for backup-pause.")

        service = SystemStatusService()
        reason = service.control_adapter.unavailable_reason()
        if reason:
            informasjon = f"Kan ikke endre backup-pause: {reason}"
        else:
            try:
                if action == "pause":
                    informasjon = service.pause_backup(
                        user["name"], PAUSE_HOURS[str(hours)]
                    )
                else:
                    informasjon = service.resume_backup(user["name"])
                logging.info(f"Backup {action} by {user['name']}: {informasjon}")
            except (OSError, RuntimeError) as e:
                logging.exception("Error writing backup control file")
                informasjon = f"Kunne ikke skrive kontrollfila for backup: {e}"
        raise web.HTTPSeeOther(
            location=f"/system?{urlencode({'informasjon': informasjon})}"
        )
