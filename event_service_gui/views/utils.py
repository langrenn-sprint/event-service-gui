"""Utilities module for gui services."""

import datetime as dt
import hmac
import json
import logging
import re
import secrets
import time
from typing import Any, NoReturn
from urllib.parse import urlencode, urlsplit

from aiohttp import hdrs, web
from aiohttp_session import get_session

from event_service_gui.adapters import (
    CompetitionFormatAdapter,
    ContestantsAdapter,
    EventsAdapter,
    RaceclassesAdapter,
    RaceclassResultsAdapter,
    RaceplansAdapter,
    StartAdapter,
    TimeEventsAdapter,
    UserAdapter,
)
from event_service_gui.adapters.competition_format_adapter import (
    NAME_SEPARATOR,
    TYPE_LABELS,
)
from event_service_gui.adapters.login_errors import LoginExpiredError, is_login_error
from event_service_gui.services import (
    RaceclassResultsService,
    preview_link,
)

ADMIN_ROLE = "admin"


# Pages that must not be the target of a redirect after login.
_NO_NEXT_PATHS = ("/login", "/logout")


def safe_next_path(value: str | None) -> str | None:
    """Return value if it is a safe relative path to redirect to, else None.

    Only paths on this site are allowed ("/timing?event_id=1"), to avoid an
    open redirect. Rejected: absolute and scheme-relative URLs ("//host"),
    backslashes and control characters (browsers may turn a path with those
    into "//host"), and the login and logout pages.
    """
    if not value or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return None
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return None
    if parts.path.rstrip("/") in _NO_NEXT_PATHS:
        return None
    return value


def return_path(request: web.Request) -> str:
    """Return the page to come back to after login.

    For a page (GET), the page itself. A form post (e.g. Flytt on
    /start_edit) has its context in the form, not in the URL, so the path
    alone would come back to a page without event or class. Then the page the
    form was on is used, from the Referer header, if it is on this site.
    """
    if request.method in ("GET", "HEAD"):
        return request.path_qs
    referer = urlsplit(request.headers.get(hdrs.REFERER, ""))
    if referer.netloc == request.host:
        page = f"{referer.path}?{referer.query}" if referer.query else referer.path
        if safe_next_path(page):
            return page
    return request.path_qs


def login_location(informasjon: str, next_path: str | None = None) -> str:
    """Return the login page URL, with next= if next_path is safe."""
    query = {"informasjon": informasjon}
    safe_next = safe_next_path(next_path)
    if safe_next:
        query["next"] = safe_next
    return f"/login?{urlencode(query)}"


UNEXPECTED_ERROR = "Det har oppstått en uventet feil. Feilen er logget."
LOGIN_AGAIN = "Innloggingen er utløpt. Logg inn på nytt."


def _backend_error_text(reason: str) -> str | None:
    """Turn an adapter error into a user-facing message with useful details."""
    service_error = re.match(
        r"^[A-Za-z0-9_ ]+ failed(?:\s*-\s*(.*)|:\s*(.*))?\.?$",
        reason,
        re.IGNORECASE,
    )
    status_error = re.match(r"^Error\s*-\s*(\d{3}):\s*(.*)$", reason, re.IGNORECASE)
    if service_error:
        details = (service_error.group(1) or service_error.group(2) or "").strip()
        status_details = re.match(r"^(\d{3})\s*-\s*(.*)$", details)
        if status_details:
            details = f"HTTP {status_details.group(1)}: {status_details.group(2)}"
        if details:
            return (
                "Handlingen kunne ikke fullføres. Prøv igjen. "
                f"Teknisk informasjon: {details}"
            )
        return "Handlingen kunne ikke fullføres. Prøv igjen."
    if status_error:
        return (
            "Handlingen kunne ikke fullføres. Prøv igjen. "
            f"Teknisk informasjon: HTTP {status_error.group(1)}: {status_error.group(2)}"
        )
    return None


def login_message(e: Exception) -> str:
    """Return the message for the login page after a login error."""
    return str(e) if isinstance(e, LoginExpiredError) else LOGIN_AGAIN


def error_text(e: Exception) -> str:
    """Return a message for the user about an error.

    Errors from our own code (plain Exception) and from the backend services
    (HTTP errors from the adapters) carry a message for the user. Other errors,
    e.g. TypeError, are programming errors: the user gets a general message,
    and the details are only logged.
    """
    if isinstance(e, web.HTTPException):
        backend_error = _backend_error_text(e.reason)
        if backend_error:
            return backend_error
        return f"Det har oppstått en feil: {e.reason}"
    if type(e) is Exception:
        backend_error = _backend_error_text(str(e))
        if backend_error:
            return backend_error
        return f"Det har oppstått en feil: {e}"
    return UNEXPECTED_ERROR


def raise_error(view: web.View, e: Exception, location: str = "/") -> NoReturn:
    """Handle an error in a view: log it, and send the user on with a message.

    Redirects raised in the view, e.g. to the login page, pass through. A
    missing or expired login sends the user to the login page, and back to
    the page after login. Any other error sends the user to `location` with a
    message: the user is still logged in.
    """
    if isinstance(e, web.HTTPRedirection):
        raise e
    request = view.request
    logging.error("Error in %s %s", request.method, request.path_qs, exc_info=e)
    if is_login_error(e):
        raise web.HTTPSeeOther(
            location=login_location(login_message(e), return_path(request))
        ) from e
    query = urlencode({"informasjon": error_text(e)})
    raise web.HTTPSeeOther(location=f"{location}?{query}") from e


def error_message(view: web.View, e: Exception) -> str:
    """Handle an error in a view where the user stays on the page.

    Like raise_error, but returns the message for the page instead of
    redirecting: redirects pass through, the error is logged, and a missing
    or expired login sends the user to the login page.
    """
    if isinstance(e, web.HTTPRedirection):
        raise e
    request = view.request
    logging.error("Error in %s %s", request.method, request.path_qs, exc_info=e)
    if is_login_error(e):
        raise web.HTTPSeeOther(
            location=login_location(login_message(e), return_path(request))
        ) from e
    return error_text(e)


async def check_login(self) -> dict:
    """Check login and return user credentials.

    A user that is not logged in, or whose token has expired, is sent to the
    login page, and back to this page after login.
    """
    session = await get_session(self.request)
    loggedin = UserAdapter().isloggedin(session)
    if not loggedin:
        informasjon = "Logg inn for å se denne siden"
        raise web.HTTPSeeOther(
            location=login_location(informasjon, return_path(self.request))
        )

    return {
        "name": session["name"],
        "loggedin": True,
        "token": session["token"],
        "role": session.get("role", ""),
    }


async def check_admin(
    self,
    informasjon: str = "Kun admin har tilgang til denne siden. Logg inn som admin.",
) -> dict:
    """Check that the user is logged in as admin and return user credentials.

    Other users are sent to the login page with the message `informasjon`.
    """
    user = await check_login(self)
    if user["role"] != ADMIN_ROLE:
        raise web.HTTPSeeOther(
            location=login_location(informasjon, return_path(self.request))
        )
    return user


CSRF_SESSION_KEY = "csrf_token"
CSRF_FIELD = "csrf_token"


async def get_csrf_token(request: web.Request) -> str:
    """Return the CSRF token of the session, made on first use.

    Put it in forms that change something (field CSRF_FIELD), and check it
    with check_csrf_token. The session cookie is also SameSite=Lax (#205),
    so other sites cannot post with it in current browsers; the token also
    protects against other sites on the same domain and older browsers.
    The token is in the encrypted session cookie, so it cannot be read or
    made by others.
    """
    session = await get_session(request)
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


async def check_csrf_token(request: web.Request, form: Any) -> None:
    """Check the CSRF token of a posted form against the session.

    Raises:
        HTTPForbidden: The token is missing or wrong.
    """
    session = await get_session(request)
    expected = session.get(CSRF_SESSION_KEY)
    token = form.get(CSRF_FIELD)
    if (
        not isinstance(expected, str)
        or not expected
        or not isinstance(token, str)
        or not hmac.compare_digest(token.encode(), expected.encode())
    ):
        logging.warning(f"Missing or wrong CSRF token for {request.path}")
        raise web.HTTPForbidden(
            text="Skjemaet mangler gyldig sikkerhetsnøkkel (CSRF-token). "
            "Last siden på nytt og prøv igjen."
        )


async def check_admin_api(self) -> dict:
    """Check admin login for JSON endpoints.

    Same check as check_admin, but answers 401 with JSON instead of a redirect
    to /login: fetch follows redirects silently and would get HTML back.
    """
    session = await get_session(self.request)
    if not UserAdapter().isloggedin(session) or session.get("role", "") != ADMIN_ROLE:
        raise web.HTTPUnauthorized(
            text=json.dumps({"error": "unauthorized"}),
            content_type="application/json",
            headers={"Cache-Control": "no-store"},
        )
    return {
        "name": session["name"],
        "loggedin": True,
        "token": session["token"],
        "role": session["role"],
    }


def raise_login_expired(cause: Exception | None = None) -> NoReturn:
    """Answer a request from a page's JavaScript when the login has expired.

    401 with JSON, not a redirect to /login: XMLHttpRequest and fetch follow
    redirects silently and would get the login page's HTML. The pages show
    the message with a link to the login page, see login_expired in
    open_base_new.html.
    """
    raise web.HTTPUnauthorized(
        text=json.dumps({"error": "unauthorized", "informasjon": LOGIN_AGAIN}),
        content_type="application/json",
        headers={"Cache-Control": "no-store"},
    ) from cause


async def check_login_api(self) -> dict:
    """Check login for requests from a page's JavaScript.

    Same check as check_login, but a user who is not logged in, or whose
    token has expired, gets 401 with JSON instead of a redirect. Call it
    before any try/except Exception, which would catch the 401.
    """
    session = await get_session(self.request)
    if not UserAdapter().isloggedin(session):
        raise_login_expired()
    return {
        "name": session["name"],
        "loggedin": True,
        "token": session["token"],
        "role": session.get("role", ""),
    }


# Session key for the events a guest may preview: {event id: expiry} (#251).
PREVIEW_SESSION_KEY = "preview_events"


async def check_login_open(self) -> dict:
    """Check login and return credentials, also for guests.

    A guest who opens a page with a valid preview link (?preview=<token>)
    may see that unpublished event until the link expires. This is kept in
    the session, so the guest can move between the event's pages without
    the token. user["previews"] holds {event id: expiry}; user["preview_error"]
    is True when the page was opened with an invalid or expired link.
    """
    session = await get_session(self.request)
    loggedin = UserAdapter().isloggedin(session)
    if loggedin:
        return {
            "name": session["name"],
            "loggedin": True,
            "token": session["token"],
        }
    user = {"name": "Gjest", "loggedin": False, "token": ""}
    now = time.time()
    stored = session.get(PREVIEW_SESSION_KEY)
    previews = {
        str(event_id): int(expires)
        for event_id, expires in (stored if isinstance(stored, dict) else {}).items()
        if isinstance(expires, int) and expires > now
    }
    token = self.request.rel_url.query.get("preview", "")
    if token:
        valid = preview_link.verify_token(token, now)
        if valid:
            event_id, expires = valid
            previews[event_id] = expires
        else:
            user["preview_error"] = True
    if previews != stored and (previews or stored):
        session[PREVIEW_SESSION_KEY] = previews
    user["previews"] = previews
    return user


async def get_format_templates(user: dict) -> list:
    """Get the format templates (formatmaler), sorted on name.

    The templates from the files in config/standard_formats are created when
    they are missing, so they are always there. Only admin may create
    templates in competition-format-service, so this happens when admin
    reads the list; other users get the list as it is.
    """
    adapter = CompetitionFormatAdapter()
    templates = await adapter.get_competition_formats(user["token"])
    if user.get("role") == ADMIN_ROLE:
        names = {t["name"] for t in templates}
        missing = [
            f
            for f in adapter.get_standard_competition_formats()
            if f["name"] not in names
        ]
        for standard_format in missing:
            try:
                await adapter.create_competition_format(user["token"], standard_format)
            except Exception:
                # Another admin page load may have created it just now:
                if not await adapter.get_competition_format_by_name(
                    user["token"], standard_format["name"]
                ):
                    raise
        if missing:
            templates = await adapter.get_competition_formats(user["token"])
    return sorted(templates, key=lambda t: t["name"].casefold())


def get_display_style(start_time: str, event: dict) -> str:
    """Calculate time remaining to start and return table header style."""
    time_now = EventsAdapter().get_local_datetime_now(event)
    start_time_obj = dt.datetime.strptime(start_time, "%Y-%m-%dT%H:%M:%S")
    # make sure timezone is correct
    start_time_obj = start_time_obj.replace(tzinfo=time_now.tzinfo)
    delta_time = start_time_obj - time_now
    delta_seconds = delta_time.total_seconds()
    display_style = ""
    if delta_seconds < 300:
        display_style = "table_header_red"
    elif delta_seconds < 600:
        display_style = "table_header_orange"
    else:
        display_style = "table_header_green"

    return display_style


def get_startlist_with_logos(race: dict) -> list:
    """Enrich startlist information - including info if race result is registered."""
    startlist = []
    if race["start_entries"]:
        for start_entry in race["start_entries"]:
            start_entry["club_logo"] = EventsAdapter().get_club_logo_url(
                start_entry["club"]
            )
            startlist.append(start_entry)
    return startlist


async def get_enrichced_startlist(user: dict, race: dict) -> list:
    """Enrich startlist information - including info if race result is registered."""
    startlist = []
    i = 0
    # get time-events registered
    next_race_time_events = await TimeEventsAdapter().get_time_events_by_race_id(
        user["token"], race["id"]
    )
    if race["start_entries"]:
        for start_entry in race["start_entries"]:
            start_entry["club_logo"] = EventsAdapter().get_club_logo_url(
                start_entry["club"]
            )
            i += 1
            for time_event in next_race_time_events:
                # get next race info
                if time_event["timing_point"] == "Template":
                    logging.debug(f"Time_event with error - {time_event}")
                elif time_event["timing_point"] == "Template":
                    if i == time_event["rank"]:
                        if time_event["next_race"].startswith("Ute"):
                            start_entry["next_race"] = "Ute"
                        else:
                            start_entry["next_race"] = time_event["next_race"]
                # check if start, DNS or DNF is registered
                elif time_event["timing_point"] in ["Start", "DNS", "DNF"]:
                    if time_event["bib"] == start_entry["bib"]:
                        start_entry["status"] = time_event["timing_point"]
                        start_entry["status_id"] = time_event["id"]
            startlist.append(start_entry)
    return startlist


async def get_finish_timings(user: dict, race_id: str) -> list:
    """Get finish events for race, Template event if no result is registered."""
    finish_events = []
    race = await RaceplansAdapter().get_race_by_id(user["token"], race_id)

    # get time-events registered
    time_events = await TimeEventsAdapter().get_time_events_by_race_id(
        user["token"], race_id
    )
    found_events = 0
    for i in range(1, race["max_no_of_contestants"] + 1):
        for time_event in time_events:
            if time_event["timing_point"] == "Finish" and time_event["status"] == "OK":
                if i == time_event["rank"]:
                    found_events += 1
                    finish_events.append(time_event)
        if found_events == 0:
            if race["round"] == "F":
                dummy_event = {"rank": i}
                finish_events.append(dummy_event)
            else:
                for time_event in time_events:
                    if (time_event["timing_point"] == "Template") and (
                        i == time_event["rank"]
                    ):
                        finish_events.append(time_event)
                        break
        else:
            found_events = found_events - 1
    return finish_events


async def get_event(token: str, event_id: str) -> dict:
    """Get event - return new if no event found."""
    event = {
        "id": event_id,
        "name": "Langrenn-sprint",
        "timezone": "Europe/Oslo",
        "organiser": "Ikke valgt",
    }
    if event_id:
        logging.debug(f"get_event {event_id}")
        event = await EventsAdapter().get_event(token, event_id)
        # Code branches on the format's datatype, never on its name:
        event_format = await EventsAdapter().get_event_format(token, event_id)
        event["datatype"] = event_format.get("datatype", "")

    return event


NOT_PUBLISHED = "Arrangementet er ikke publisert ennå."
PREVIEW_INVALID = (
    "Forhåndsvisningslenken er ugyldig eller utløpt. Be arrangøren om en ny lenke."
)


def is_preview(user: dict, event: dict) -> bool:
    """Return True if a guest sees an unpublished event with a preview link (#251)."""
    expires = user.get("previews", {}).get(str(event.get("id", "")), 0)
    return (
        not user.get("loggedin")
        and not event.get("published")
        and expires > time.time()
    )


def is_visible(user: dict, event: dict) -> bool:
    """Return True if the user may see the event's public pages (#250).

    Guests only see published events, and events they have a valid preview
    link for; logged-in users of all roles see all.
    """
    return (
        bool(user.get("loggedin"))
        or bool(event.get("published"))
        or is_preview(user, event)
    )


def visible_events(user: dict, events: list) -> list:
    """Return the events the user may see, e.g. for the list on the main page."""
    return [event for event in events if is_visible(user, event)]


async def get_public_event(user: dict, event_id: str) -> dict:
    """Get the event for a page that guests may see, as get_event.

    A guest asking for an unpublished event is sent to the main page with a
    message, and gets no data about it. Call it before reading anything else
    about the event. Without event_id there is nothing to hide.
    """
    event = await get_event(user["token"], event_id)
    if event_id and not is_visible(user, event):
        informasjon = PREVIEW_INVALID if user.get("preview_error") else NOT_PUBLISHED
        raise web.HTTPSeeOther(location=f"/?informasjon={informasjon}")
    # The pages show a banner while a guest previews the event:
    event["preview"] = bool(event_id) and is_preview(user, event)
    return event


def get_next_race_info(next_race_time_events: list, race_id: str) -> list:
    """Enrich start list with next race info."""
    startlist = []
    # get videre til information - loop and simulate result for pos 1 to 8
    for x in range(1, 9):
        for template in next_race_time_events:
            start_entry = {}
            _rank = template["rank"]
            if template["timing_point"] == "Template":
                if _rank == x:
                    start_entry["race_id"] = race_id
                    start_entry["starting_position"] = x
                    if template["next_race"].startswith("Ute"):
                        start_entry["next_race"] = "Ute"
                    else:
                        start_entry["next_race"] = template["next_race"]
                    startlist.append(start_entry)
    return startlist


async def get_passeringer(
    token: str, event_id: str, action: str, valgt_klasse: str
) -> list:
    """Return list of passeringer for selected action."""
    passeringer = []
    _tmp_passeringer = await TimeEventsAdapter().get_time_events_by_event_id(
        token, event_id
    )

    # filter based upon raceclass
    tmp_passeringer = [
        passering
        for passering in _tmp_passeringer
        if passering["race"].startswith(valgt_klasse)
    ]

    if action == "control":
        passeringer.extend(
            passering
            for passering in reversed(tmp_passeringer)
            if (not valgt_klasse or valgt_klasse in passering["race"])
            and passering["status"] == "Error"
            and passering["timing_point"] != "Template"
        )
    elif action in ["Template", "DNS"]:
        passeringer.extend(
            passering
            for passering in tmp_passeringer
            if valgt_klasse in passering["race"] and passering["timing_point"] == action
        )
    else:
        passeringer.extend(
            passering
            for passering in tmp_passeringer
            if passering["timing_point"] not in ["Template", "Error"]
        )

    # indentify last passering in race
    last_race = ""
    for index, passering in enumerate(passeringer):
        if index == 0:
            passering["first_in_heat"] = True
        elif last_race != passering["race"]:
            passeringer[index - 1]["last_in_heat"] = True
            passering["first_in_heat"] = True
        if index == len(passeringer) - 1:
            passering["last_in_heat"] = True
        last_race = passering["race"]

    # newest first, but templates stay in heat order
    if action != "Template":
        passeringer.sort(key=lambda p: p["registration_time"], reverse=True)

    return passeringer


def get_qualification_text(race: dict) -> str:
    """Generate a text with info about qualification rules."""
    text = ""
    if race["round"] == "R1":
        text = "Alle til runde 2"
    elif race["round"] in ["R2", "F"]:
        text = ""
    else:
        for key, value in race["rule"].items():
            if key == "S":
                for x, y in value.items():
                    if y == "REST":
                        text += f"Resten til semi {x}. "
                    elif y > 0:
                        text += f"{y} til semi {x}. "
            elif key == "F":
                for x, y in value.items():
                    if y == "ALL":
                        text += f"Alle til finale {x}. "
                    elif y == "REST":
                        text += f"Resten til finale {x}. "
                    elif y > 0:
                        text += f"{y} til finale {x}. "
    logging.debug(f"Regel hele: {text}")
    return text


async def get_race_id_by_name(
    user: dict, event_id: str, next_race: str, raceclass: str
) -> str:
    """Get race_id for a given race."""
    race_id = ""
    races = await RaceplansAdapter().get_races_by_racesclass(
        user["token"], event_id, raceclass
    )
    for race in races:
        tmp_next_race = f"{race['round']}{race['index']}{race['heat']}"
        if next_race == tmp_next_race:
            return race["id"]
    return race_id


def get_raceplan_summary(races: list, raceclasses: list) -> list:
    """Generate a summary with key timing for the raceplan."""
    summary = []
    # create a dict of all raceclasses and populate
    # loop raceclasses and find key parameters
    for raceclass in raceclasses:
        class_summary = {"name": raceclass["name"]}
        class_summary["no_of_contestants"] = raceclass["no_of_contestants"]
        class_summary["ranking"] = raceclass["ranking"]
        # loop through races - update start time pr round pr class
        for race in reversed(races):
            if race["raceclass"] == raceclass["name"]:
                if race["round"] in ["Q", "R1"]:
                    class_summary["timeQ"] = race["start_time"][-8:]
                    class_summary["orderQ"] = race["order"]
                elif race["round"] in ["S", "R2"]:
                    class_summary["timeS"] = race["start_time"][-8:]
                    class_summary["orderS"] = race["order"]
                elif race["round"] == "F":
                    class_summary["timeF"] = race["start_time"][-8:]
                    class_summary["orderF"] = race["order"]
        summary.append(class_summary)
    logging.debug(summary)
    return summary


async def get_races_for_live_view(
    user: dict, event: dict, races: list, valgt_heat: int, number_of_races: int
) -> list:
    """Return races to display in live view."""
    filtered_racelist = []
    i = 0
    time_now = EventsAdapter().get_local_time(event, "log")
    # find next race on start
    if valgt_heat == 0:
        for race in races:
            if time_now < race["start_time"]:
                valgt_heat = race["order"]
                break
        else:
            if valgt_heat == 0:
                # all races have already started
                valgt_heat = len(races) + 1

    for race in races:
        # from heat number (order) if selected
        if (race["order"] >= valgt_heat) and (i < number_of_races):
            race_detailed = await RaceplansAdapter().get_race_by_id(
                user["token"], race["id"]
            )
            filtered_racelist.append(race_detailed)
            i += 1

    return filtered_racelist


async def get_races_for_print(
    user: dict, _tmp_races: list, raceclasses: list, valgt_klasse: str, action: str
) -> list:
    """Get races with lists - formatted for print."""
    races = []
    for race in _tmp_races:
        for raceclass in raceclasses:
            if race["raceclass"] == raceclass["name"]:
                if (race["raceclass"] == valgt_klasse) or (valgt_klasse == ""):
                    race = await RaceplansAdapter().get_race_by_id(
                        user["token"], race["id"]
                    )
                    race["next_race"] = get_qualification_text(race)
                    race["start_time"] = race["start_time"][-8:]
                    # get start list details
                    if action == "live":
                        race["list_type"] = "start"
                        if race["results"]:
                            if "Finish" in race["results"]:
                                race["list_type"] = "result"
                    else:
                        race["list_type"] = action

                    if race["list_type"] == "start":
                        race["startliste"] = await get_enrichced_startlist(user, race)
                    else:
                        race["finish_results"] = (
                            RaceclassResultsService().get_finish_rank_for_race(
                                race, indlude_dnf=False
                            )
                        )
                    races.append(race)
    return races


async def get_races_for_round_result(
    user: dict, _tmp_races: list, valgt_runde: str, valgt_klasse: str, action: str
) -> list:
    """Get races for a given round - formatted for print."""
    races = []
    next_round = []
    if valgt_runde == "Q":
        next_round = ["S", "F"]
    elif valgt_runde == "S":
        next_round = ["F"]

    for race in _tmp_races:
        if race["raceclass"] == valgt_klasse:
            race = await RaceplansAdapter().get_race_by_id(user["token"], race["id"])
            race["start_time"] = race["start_time"][-8:]
            if valgt_runde in ["", race["round"]]:
                if action.count("result") > 0:
                    race["next_race"] = get_qualification_text(race)
                    race["list_type"] = "result"
                    race["finish_results"] = (
                        RaceclassResultsService().get_finish_rank_for_race(
                            race, indlude_dnf=False
                        )
                    )
                    races.append(race)
            elif race["round"] in next_round:
                if action.count("start") > 0:
                    race["next_race"] = get_qualification_text(race)
                    race["list_type"] = "start"
                    race["startliste"] = await get_enrichced_startlist(user, race)
                    races.append(race)
    return races


class InvalidStartError(Exception):
    """The start can not be added; the message tells the user why."""


START_ENTRY_FIELDS = (
    "startlist_id",
    "race_id",
    "bib",
    "starting_position",
    "scheduled_start_time",
    "name",
    "club",
)


async def create_start(user: dict, form: dict) -> str:
    """Add one start to the race in the form (Legg til)."""
    try:
        new_start, new_race = await prepare_start(user, form, form["race_id"])
    except InvalidStartError as e:
        return str(e)
    await StartAdapter().create_start_entry(user["token"], new_start)
    informasjon = f"Startnr {new_start['bib']} er lagt til."
    informasjon += await update_previous_result(user, form, new_start, new_race)
    return informasjon


async def move_start(user: dict, form: dict) -> str:
    """Move one start to the race chosen in the form (Flytt).

    Everything is checked before the start is deleted from its race. If adding
    it to the new race still fails, the start is put back where it was.
    """
    if not form.get("new_heat"):
        return "Velg nytt heat før du trykker Flytt."
    token = user["token"]
    old_start = await StartAdapter().get_start_entry_by_id(
        token, form["race_id"], form["start_id"]
    )
    try:
        new_start, new_race = await prepare_start(
            user, form, form["new_heat"], old_start
        )
    except InvalidStartError as e:
        return f"Ikke flyttet: {e}"
    await StartAdapter().delete_start_entry(token, form["race_id"], form["start_id"])
    try:
        await StartAdapter().create_start_entry(token, new_start)
    except Exception as e:
        await put_back_start(token, old_start, e)
        raise
    informasjon = f"Startnr {new_start['bib']} er flyttet."
    informasjon += await update_previous_result(user, form, new_start, new_race)
    return informasjon


async def put_back_start(token: str, old_start: dict, error: Exception) -> None:
    """Put a start back in its race after a failed move.

    If that fails too, the start is missing from both races: the message
    says which heat and position to add it to again. If the login expired
    (and then putting back fails too, with the same token), the user is
    sent to the login page with that message.
    """
    try:
        await StartAdapter().create_start_entry(
            token, {key: old_start[key] for key in START_ENTRY_FIELDS}
        )
    except Exception as e:
        logging.exception("Could not put back start after failed move")
        bib = old_start["bib"]
        heat = (
            f"heatet som starter {str(old_start['scheduled_start_time'])[-8:]}, "
            f"posisjon {old_start['starting_position']}"
        )
        if is_login_error(error) or is_login_error(e):
            err_msg = (
                f"Innloggingen er utløpt under flyttingen. Nr {bib} ble tatt ut "
                f"av {heat}, men ikke lagt inn igjen. Logg inn, og legg til "
                f"nr {bib} på nytt."
            )
            raise LoginExpiredError(err_msg) from e
        err_msg = (
            f"Flyttingen feilet, og nr {bib} kunne ikke legges tilbake i {heat}. "
            f"Legg til nr {bib} på nytt."
        )
        raise Exception(err_msg) from e
    logging.warning(f"Move failed, start put back: {error}")


async def prepare_start(
    user: dict, form: dict, race_id: str, moving_start: dict | None = None
) -> tuple[dict, dict]:
    """Check the form and return the new start and the race it goes to.

    moving_start is the start being moved, if any: it is not counted when
    checking whether the bib is already in the round.
    Raises InvalidStartError if the start can not be added.
    """
    token = user["token"]
    event_id = form["event_id"]
    bib_text = str(form.get("bib", "")).strip()
    if not bib_text.isdigit():
        msg = "Fyll inn startnummer."
        raise InvalidStartError(msg)
    bib = int(bib_text)
    contestant = await ContestantsAdapter().get_contestant_by_bib(token, event_id, bib)
    if not contestant:
        msg = f"Fant ikke deltaker med startnr {bib}."
        raise InvalidStartError(msg)

    new_race = await RaceplansAdapter().get_race_by_id(token, race_id)
    start_entries = new_race.get("start_entries", [])
    max_contestants = new_race.get("max_no_of_contestants")
    if max_contestants is not None and len(start_entries) >= max_contestants:
        msg = "Heatet er fullt."
        raise InvalidStartError(msg)

    # the bib can only be in one race per round
    for start_entry in await StartAdapter().get_start_entries_by_bib(
        token, event_id, bib
    ):
        if moving_start and start_entry["id"] == moving_start["id"]:
            continue
        race = await RaceplansAdapter().get_race_by_id(token, start_entry["race_id"])
        if race["round"] == new_race["round"]:
            msg = f"Nr {bib} er allerede med i runde {race['round']}."
            raise InvalidStartError(msg)

    return {
        "startlist_id": await get_startlist_id(token, event_id, start_entries),
        "race_id": new_race["id"],
        "bib": bib,
        "starting_position": get_starting_position(form, start_entries),
        "scheduled_start_time": new_race["start_time"],
        "name": f"{contestant['first_name']} {contestant['last_name']}",
        "club": contestant["club"],
    }, new_race


def get_starting_position(form: dict, start_entries: list) -> int:
    """Return the position from the form, or the first free one in the race."""
    taken = {start_entry["starting_position"] for start_entry in start_entries}
    position_text = str(form.get("starting_position", "")).strip()
    if not position_text:
        return min(set(range(1, len(taken) + 2)) - taken)
    if not position_text.isdigit() or int(position_text) < 1:
        msg = "Posisjon må være et tall fra 1 og oppover."
        raise InvalidStartError(msg)
    position = int(position_text)
    if position in taken:
        msg = f"Posisjon {position} er opptatt."
        raise InvalidStartError(msg)
    return position


async def get_startlist_id(token: str, event_id: str, start_entries: list) -> str:
    """Return the id of the startlist that the race's starts belong to."""
    if start_entries:
        return start_entries[0]["startlist_id"]
    startlists = await StartAdapter().get_all_starts_by_event(token, event_id)
    if not startlists:
        msg = "Fant ingen startliste for arrangementet."
        raise InvalidStartError(msg)
    return startlists[0]["id"]


async def update_previous_result(
    user: dict, form: dict, new_start: dict, new_race: dict
) -> str:
    """Point the start's latest finish result to the new race (videre til)."""
    bib = new_start["bib"]
    time_events = await TimeEventsAdapter().get_time_events_by_event_id_and_bib(
        user["token"], form["event_id"], bib
    )
    latest_result: dict = {}
    for time_event in time_events:
        if (time_event["timing_point"] == "Finish") and (time_event["bib"] == bib):
            if (not latest_result) or (
                time_event["registration_time"] > latest_result["registration_time"]
            ):
                latest_result = time_event
    if not latest_result:
        return ""
    latest_result["next_race_id"] = new_race["id"]
    if new_race["round"] == "F":
        latest_result["next_race"] = f"{new_race['round']}{new_race['index']}"
    else:
        latest_result["next_race"] = (
            f"{new_race['round']}{new_race['index']}{new_race['heat']}"
        )
    latest_result["next_race_position"] = new_start["starting_position"]
    await TimeEventsAdapter().update_time_event(
        user["token"], latest_result["id"], latest_result
    )
    return " Oppdatert videre til fra forrige runde."


async def delete_start(user: dict, form: dict) -> str:
    """Extract form data and delete one start event."""
    await StartAdapter().delete_start_entry(
        user["token"], form["race_id"], form["start_id"]
    )
    return "Slettet start."


def get_foto_finish_for_race(race: dict, photos: list) -> list:
    """Loop throgh photos and return relevant finish photo(s)."""
    fotos = []
    for photo in photos:
        if photo["race_id"] == race["id"]:
            if photo["is_photo_finish"] and (photo["confidence"] > 80):
                fotos.append(photo)
    return fotos


async def get_race_kpis(
    token: str, event: dict, raceclasses: list, valgt_runde: str
) -> list:
    """Generate a summary with key performance indicators for race execution."""
    summary_kpis = []
    all_races = await RaceplansAdapter().get_all_races(token, event["id"])
    raceplan_summary = get_raceplan_summary(all_races, raceclasses)

    # enrich with race details
    for raceclass in raceplan_summary:
        races = await RaceplansAdapter().get_races_by_racesclass(
            token, event["id"], raceclass["name"]
        )
        races_q = []
        races_s = []
        races_f = []
        for race in races:
            # calculate key kpis pr race
            race_summary = get_race_summary(event, race)

            if (race["round"] in ["Q", "R1"]) and (valgt_runde in ["Q", "A"]):
                races_q.append(race_summary)
            elif (race["round"] in ["S", "R2"]) and (valgt_runde in ["S", "A"]):
                races_s.append(race_summary)
            elif (race["round"] == "F") and (valgt_runde in ["F", "A"]):
                races_f.append(race_summary)
        raceclass["races_q"] = races_q
        raceclass["races_s"] = races_s
        raceclass["races_f"] = races_f
        raceclass["progress"] = get_raceclass_progress(races_q, races_s, races_f)

        summary_kpis.append(raceclass)
    return summary_kpis


def get_raceclass_progress(races_q: list, races_s: list, races_f: list) -> int:
    """Calculate overal progress of race execution."""
    raceclass_progress = 1
    # 1 not started
    # 2 not started - with DNS */
    # 3 started - no results */
    # 4 partial results - with DNF */
    # 5 all results ok */
    # 6 error in race results */
    for race in races_f:
        raceclass_progress = max(raceclass_progress, race["progress"])
        if race["progress"] in [4, 6]:
            return race["progress"]  # partial or error results
    for race in races_s:
        raceclass_progress = max(raceclass_progress, race["progress"])
        if race["progress"] in [4, 6]:
            return race["progress"]  # partial or error results
    for race in races_q:
        raceclass_progress = max(raceclass_progress, race["progress"])
        if race["progress"] in [4, 6]:
            return race["progress"]  # partial or error results
    return raceclass_progress


def get_race_summary(event: dict, race: dict) -> dict:
    """Calculate key kpis for a single race."""
    try:
        count_starts = len(race["start_entries"])
    except Exception:
        count_starts = 0
    try:
        count_results = len(race["results"]["Finish"]["ranking_sequence"])
    except Exception:
        count_results = 0
    try:
        count_dns = len(race["results"]["DNS"]["ranking_sequence"])
    except Exception:
        count_dns = 0
    try:
        count_dnf = len(race["results"]["DNF"]["ranking_sequence"])
    except Exception:
        count_dnf = 0

    race_progress = get_race_progress(
        event, race, count_starts, count_dns, count_dnf, count_results
    )

    if event["datatype"] != "individual_sprint":
        race_name = event["competition_format"]
    elif race["round"] == "F":
        race_name = f"{race['round']}{race['index']}"
    else:
        race_name = f"{race['round']}{race['index']}{race['heat']}"

    return {
        "name": race_name,
        "order": race["order"],
        "count_starts": count_starts,
        "count_results": count_results,
        "count_dns": count_dns,
        "count_dnf": count_dnf,
        "progress": race_progress,
        "start_time": race["start_time"][-8:],
    }


def get_race_progress(  # noqa: PLR0913
    event: dict,
    race: dict,
    count_starts: int,
    count_dns: int,
    count_dnf: int,
    count_results: int,
) -> int:
    """Evaluate race progress and return a code to indicate coloring in dashboard."""
    progress = 6
    # 0 empty / no starts
    # 1 not started
    # 2 not started - with DNS */
    # 3 started - no results */
    # 4 partial results - with DNF */
    # 5 all results ok */
    # 6 error in race results */
    time_now = EventsAdapter().get_local_time(event, "log")
    start_time = race["start_time"]
    if count_starts == 0:
        progress = 0
    elif start_time > time_now:
        if count_results > 0 or count_dnf > 0:
            progress = 6
        elif count_dns == 0:
            progress = 1
        else:
            progress = 2
    elif count_results == 0:
        progress = 5 if count_starts == 0 else 3
    elif (count_results + count_dns + count_dnf) < count_starts:
        progress = 4
    elif (count_results + count_dns + count_dnf) > count_starts:
        progress = 6
    else:
        progress = 5
    return progress


async def swap_bibs(token: str, event_id: str, bib1: int, bib2: int) -> str:
    """Swap bibs."""
    informasjon = ""
    if bib1 != bib2:
        contestant1 = await ContestantsAdapter().get_contestant_by_bib(
            token, event_id, bib1
        )
        if contestant1:
            contestant1["bib"] = None
            result = await ContestantsAdapter().update_contestant(
                token, event_id, contestant1
            )

            # give bib1 to contestant2
            contestant2 = await ContestantsAdapter().get_contestant_by_bib(
                token, event_id, bib2
            )
            if contestant2:
                contestant2["bib"] = int(bib1)
                result = await ContestantsAdapter().update_contestant(
                    token, event_id, contestant2
                )
                logging.debug(result)

                # give bib2 to contestant1
                contestant1["bib"] = int(bib2)
                result = await ContestantsAdapter().update_contestant(
                    token, event_id, contestant1
                )
                logging.debug(result)
                informasjon += f"Startnumrene {bib1} og {bib2} er byttet. "
            else:
                informasjon += f"Startnummer {bib1} ble ikke funnet. "
        else:
            informasjon += f"Startnummer {bib1} ble ikke funnet. "

    return informasjon


async def add_seeding_points(token: str, event_id: str, form: dict) -> str:
    """Load seeding points from form and update changes."""
    informasjon = "Seedingpoeng er oppdatert for: "
    for key, value in form.items():
        if key.startswith("seeding_points_"):
            new_seeding_points = value
            old_seeding_points = form.get(f"old_{key}", "")
            if new_seeding_points in ["", "None", None]:
                new_seeding_points = ""
            if old_seeding_points in ["", "None", None]:
                old_seeding_points = ""
            if new_seeding_points != old_seeding_points:
                contestant_id = key[15:]
                contestant = await ContestantsAdapter().get_contestant(
                    token, event_id, contestant_id
                )
                if new_seeding_points.isnumeric():
                    contestant["seeding_points"] = int(new_seeding_points)
                else:
                    contestant["seeding_points"] = None
                result = await ContestantsAdapter().update_contestant(
                    token, event_id, contestant
                )
                logging.debug(result)
                informasjon += f"{contestant['first_name']} {contestant['last_name']}. "
    return informasjon


async def perform_seeding(token: str, event_id: str, valgt_klasse: str) -> str:
    """Assign bibs according to seeding points, low point is best."""
    informasjon = ""
    # if raceclass is missing, do seeding for all raceclasses
    raceclass_list = []
    if not valgt_klasse:
        raceclasses = await RaceclassesAdapter().get_raceclasses(token, event_id)
        raceclass_list.extend(_raceclass["name"] for _raceclass in raceclasses)
    else:
        raceclass_list.append(valgt_klasse)

    for seeding_raceclass in raceclass_list:
        contestants = await ContestantsAdapter().get_contestants_by_raceclass(
            token, event_id, seeding_raceclass
        )
        # sort seeded contestants by seeding points, lowest seeding is best - ignore contestants with no seeding points
        seeded_contestants = [x for x in contestants if x["seeding_points"]]
        seeded_contestants.sort(key=lambda x: x["seeding_points"])

        # get count of participants in each heat and number of heats
        heat_separators = await get_heat_separators(token, event_id, seeding_raceclass)
        no_of_heats = len(heat_separators)

        # calculate who to swap and do the bib swap
        for seeding_index, seeded_contestant in enumerate(seeded_contestants):
            # heat is modulo of seeding_index and no_of_heats and position is rest of division
            heat = seeding_index % no_of_heats
            position = seeding_index // no_of_heats
            if heat == 0:
                new_bib_index = position
            else:
                new_bib_index = heat_separators[heat - 1] + position
            new_bib = contestants[new_bib_index]["bib"]
            # get latest bib from db - contestant by id
            latest_seeded_contestant = await ContestantsAdapter().get_contestant(
                token, event_id, seeded_contestant["id"]
            )
            old_bib = latest_seeded_contestant["bib"]
            informasjon += await swap_bibs(token, event_id, new_bib, old_bib)
    if len(raceclass_list) > 1:
        informasjon = " Alle klasser er seedet basert på innleste seedingpoeng."
    return informasjon


async def get_heat_separators(token: str, event_id: str, raceclass: str) -> list:
    """Indicate how many racers that will be placed in same heat."""
    heat_separators = []
    races = await RaceplansAdapter().get_races_by_racesclass(token, event_id, raceclass)
    count = 0
    for race in races:
        if race["round"] == "Q":
            count += race["no_of_contestants"]
            heat_separators.append(count)
    return heat_separators


RESULTS_REFUSAL = (
    "Formatet kan ikke byttes fordi arrangementet har resultater. "
    "Slett passeringer og resultater først om formatet må byttes."
)


async def get_global_format(token: str, format_name: str) -> dict:
    """Get the global format with this name, or raise if there is none."""
    competition_format = (
        await CompetitionFormatAdapter().get_competition_format_by_name(
            token, format_name
        )
    )
    if not competition_format:
        msg = f"Fant ikke formatet {format_name}."
        raise Exception(msg)
    return competition_format


def copy_of(template: dict) -> dict:
    """Return the event's copy of a template, recording where it came from."""
    return {**template, "based_on": template["name"]}


async def copy_format_to_event(token: str, event_id: str, format_name: str) -> None:
    """Give the event its own copy of the global format with this name."""
    template = await get_global_format(token, format_name)
    await EventsAdapter().set_event_format(token, event_id, copy_of(template))


def is_result(time_event: dict) -> bool:
    """Return True for passings; next-race templates are not results."""
    return time_event["timing_point"] != "Template"


async def get_format_change_status(token: str, event_id: str) -> dict:
    """Tell what changing the event's format would affect.

    has_results: time events other than next-race templates, or raceclass
    results. The format may not be changed then.
    has_raceplan: a raceplan, startlists or next-race templates, which are
    deleted when the format is changed.
    """
    time_events = await TimeEventsAdapter().get_time_events_by_event_id(token, event_id)
    has_results = any(is_result(t) for t in time_events) or bool(
        await RaceclassResultsAdapter().get_all_raceclass_results(event_id)
    )
    raceplans = await RaceplansAdapter().get_all_raceplans(token, event_id)
    startlists = await StartAdapter().get_all_starts_by_event(token, event_id)
    return {
        "has_results": has_results,
        "has_raceplan": bool(raceplans or startlists or time_events),
        "raceplans": raceplans,
        "templates": [t for t in time_events if not is_result(t)],
    }


async def apply_event_format(
    token: str, event_id: str, competition_format: dict, *, confirmed: bool
) -> str:
    """Store the event's format, guarded; used to change and to edit it.

    Refused once the event has results. With a raceplan, startlists or
    next-race templates, only when the user has confirmed that they are
    deleted; they must then be generated again. Returns a note for the user.

    The format is stored first, so if event-service rejects it (e.g. an
    invalid time), nothing has been deleted. Then only the next-race
    templates found in the check are deleted, never a passing recorded since.
    """
    status = await get_format_change_status(token, event_id)
    if status["has_results"]:
        raise Exception(RESULTS_REFUSAL)
    if status["has_raceplan"] and not confirmed:
        msg = (
            "Bekreft at kjøreplan og startlister slettes for å endre formatet. "
            "De må lages på nytt etterpå."
        )
        raise Exception(msg)
    await EventsAdapter().set_event_format(token, event_id, competition_format)
    if not status["has_raceplan"]:
        return ""
    for template in status["templates"]:
        await TimeEventsAdapter().delete_time_event(token, template["id"])
    await delete_start_lists(token, event_id)
    if status["raceplans"]:
        await RaceplansAdapter().delete_raceplans(token, event_id)
    return " Kjøreplan og startlister er slettet og må lages på nytt."


async def change_event_format(
    token: str, event_id: str, format_name: str, *, confirmed: bool
) -> str:
    """Give the event a copy of another format (guarded)."""
    # Get the new format first, so nothing is deleted if it is gone:
    template = await get_global_format(token, format_name)
    informasjon = await apply_event_format(
        token, event_id, copy_of(template), confirmed=confirmed
    )
    return f"Formatet er byttet til {format_name}.{informasjon}"


async def edit_event_format(
    token: str, event_id: str, edited_format: dict, *, confirmed: bool
) -> str:
    """Save the edited copy of the event's format (guarded).

    based_on is left out, so event-service keeps where the copy came from.
    """
    edited_format = {k: v for k, v in edited_format.items() if k != "based_on"}
    informasjon = await apply_event_format(
        token, event_id, edited_format, confirmed=confirmed
    )
    return f"Formatet for arrangementet er lagret.{informasjon}"


async def save_event_format_as_template(token: str, event: dict, new_name: str) -> str:
    """Create a new template from the event's format; never overwrite one."""
    new_name = new_name.strip()
    if not new_name:
        msg = "Malen må ha et navn."
        raise Exception(msg)
    adapter = CompetitionFormatAdapter()
    if any(c["name"] == new_name for c in await adapter.get_competition_formats(token)):
        msg = f"Navnet {new_name} er i bruk. Velg et annet navn på malen."
        raise Exception(msg)
    event_format = await EventsAdapter().get_event_format(token, event["id"])
    if not event_format:
        msg = "Arrangementet har ikke noe oppsett å lagre som mal."
        raise Exception(msg)
    template = {k: v for k, v in event_format.items() if k not in {"id", "based_on"}}
    template["name"] = new_name
    await adapter.create_competition_format(token, template)
    return f"Formatet er lagret som ny mal: {new_name}."


# Fields that tell a copy from its template, and the description, which
# documents the format; the rest are the settings:
NOT_SETTINGS = {"id", "name", "based_on", "description"}


async def get_format_origin(token: str, event_format: dict) -> dict:
    """Tell which template the event's copy came from, and if it was changed.

    changed is None when it can't be told: the template has been renamed or
    deleted since.
    """
    based_on = event_format.get("based_on")
    if not based_on:
        return {"based_on": None, "changed": None}
    template = await CompetitionFormatAdapter().get_competition_format_by_name(
        token, based_on
    )
    if not template:
        return {"based_on": based_on, "changed": None}

    def settings(c_format: dict) -> dict:
        return {k: v for k, v in c_format.items() if k not in NOT_SETTINGS}

    return {
        "based_on": based_on,
        "changed": settings(event_format) != settings(template),
    }


async def delete_start_lists(token: str, event_id: str) -> str:
    """Delete all start lists on event."""
    startlists = await StartAdapter().get_all_starts_by_event(token, event_id)
    i = 0
    for startlist in startlists:
        w_id = await StartAdapter().delete_start_list(token, startlist["id"])
        logging.debug(f"Slettet startliste {startlist['id']} - resultat {w_id}")
        i += 1
    return f"Slettet {i} start lister."


async def delete_time_events(token: str, event_id: str) -> str:
    """Delete all time_events on event."""
    # delete all existing Template time events
    all_time_events = await TimeEventsAdapter().get_time_events_by_event_id(
        token,
        event_id,
    )
    i = 0
    for time_event in all_time_events:
        w_id = await TimeEventsAdapter().delete_time_event(token, time_event["id"])
        logging.debug(f"Deleted time_event id {w_id}")
        i += 1
    return f"Slettet {i} time_events."


def add_qualification_texts(c_format: dict) -> None:
    """Describe who goes on to the next round in each ranked race config."""
    if c_format.get("datatype") != "individual_sprint":
        return
    for race_config in c_format["race_config_ranked"]:
        try:
            from_to = race_config["from_to"]
            next_race_q = {"round": "Q", "rule": from_to["Q"]["A"]}
            race_config["next_race_desc"] = f"Q: {get_qualification_text(next_race_q)}"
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


def format_from_form(form: Any) -> dict:
    """Return the competition format edited in the form on the settings page."""
    request_body = {
        "id": str(form["id"]),
        "name": str(form["name"]).strip(),
        "description": str(form.get("description", "")).strip() or None,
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
    if form.get(f"{rank_type}_new_max_no_of_contestants"):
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


async def get_event_format_info(token: str, event_id: str) -> tuple[dict, dict]:
    """Return the event's own format ({} if none chosen yet) and its origin."""
    event_format = await EventsAdapter().get_event_format(token, event_id)
    origin = await get_format_origin(token, event_format) if event_format else {}
    return event_format, origin


# Fields that aren't stored in a standard format file: the name comes from
# the file name, and id and based_on belong to the stored template or copy.
NOT_IN_FORMAT_FILE = {"id", "name", "based_on"}


def format_file(c_format: dict) -> tuple[str, str, str]:
    """Return (folder, file name, JSON text) of a format as a standard format file.

    Saved as config/standard_formats/<folder>/<file name>, it is loaded as a
    template named "<type>, an en dash and <file stem>"; the suggested file name gives the
    same name as the format when it already has that form.
    """
    folder = c_format["datatype"]
    name = c_format.get("name", "")
    prefix = f"{TYPE_LABELS.get(folder, '')}{NAME_SEPARATOR}"
    name = name.removeprefix(prefix)
    stem = re.sub(r"[^\w]+", "_", name.strip().lower()).strip("_") or "format"
    content = {
        k: v
        for k, v in c_format.items()
        if k not in NOT_IN_FORMAT_FILE and not (k == "description" and not v)
    }
    for race_config in content.get("race_config_ranked", []):
        race_config.pop("next_race_desc", None)  # shown on the page, not stored
    return (
        folder,
        f"{stem}.json",
        json.dumps(content, indent=2, ensure_ascii=False) + "\n",
    )
