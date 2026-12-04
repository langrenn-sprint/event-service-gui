"""Module for events adapter."""

import json
import logging
import os
from http import HTTPStatus
from pathlib import Path

from aiohttp import ClientSession, hdrs, web
from multidict import MultiDict

from .ids import require_id

COMPETITION_FORMAT_HOST_SERVER = os.getenv(
    "COMPETITION_FORMAT_HOST_SERVER", "localhost"
)
COMPETITION_FORMAT_HOST_PORT = os.getenv("COMPETITION_FORMAT_HOST_PORT", "8094")
COMPETITION_FORMAT_SERVICE_URL = (
    f"http://{COMPETITION_FORMAT_HOST_SERVER}:{COMPETITION_FORMAT_HOST_PORT}"
)

# The standard formats are the files config/standard_formats/<datatype>/<name>.json.
# A format's name is its type label, an en dash and the file name, e.g.
# individual_sprint/steinar_v2.json is "Sprint \u2013 steinar v2".
STANDARD_FORMATS_DIR = Path(__file__).parent.parent / "config" / "standard_formats"
TYPE_LABELS = {"individual_sprint": "Sprint", "interval_start": "Intervallstart"}
NAME_SEPARATOR = " \u2013 "  # an en dash


def standard_format_name(file: Path) -> str:
    """Return the name of the standard format in this file."""
    return (
        f"{TYPE_LABELS[file.parent.name]}{NAME_SEPARATOR}{file.stem.replace('_', ' ')}"
    )


class CompetitionFormatAdapter:
    """Class representing events."""

    async def create_competition_format(self, token: str, request_body: dict) -> str:
        """Generate create_competition_format standard values."""
        servicename = "create_competition_format"
        headers = MultiDict(
            [
                (hdrs.CONTENT_TYPE, "application/json"),
                (hdrs.AUTHORIZATION, f"Bearer {token}"),
            ]
        )
        url = f"{COMPETITION_FORMAT_SERVICE_URL}/competition-formats"
        async with (
            ClientSession() as session,
            session.post(url, headers=headers, json=request_body) as resp,
        ):
            res = resp.status
            logging.debug(f"create_competition_format result - got response {resp}")
            if res == HTTPStatus.CREATED:
                pass
            elif resp.status == HTTPStatus.UNAUTHORIZED:
                err_msg = f"401 Unathorized - {servicename}"
                raise web.HTTPBadRequest(reason=err_msg)
            else:
                body = await resp.json()
                logging.error(f"{servicename} failed - {resp.status} - {body}")
                raise web.HTTPBadRequest(
                    reason=f"Error - {resp.status}: {body['detail']}."
                )
        return f"Opprettet competition format {resp.status}."

    async def delete_competition_format(self, token: str, my_id: str) -> str:
        """Delete one competition_format."""
        servicename = "delete_competition_format"
        headers = MultiDict(
            [
                (hdrs.AUTHORIZATION, f"Bearer {token}"),
            ]
        )
        url = (
            f"{COMPETITION_FORMAT_SERVICE_URL}/competition-formats/{require_id(my_id)}"
        )
        async with (
            ClientSession() as session,
            session.delete(url, headers=headers) as resp,
        ):
            res = resp.status
            logging.debug(f"delete_competition_format result - got response {resp}")
            if res == HTTPStatus.NO_CONTENT:
                pass
            elif resp.status == HTTPStatus.UNAUTHORIZED:
                err_msg = f"401 Unathorized - {servicename}"
                raise web.HTTPBadRequest(reason=err_msg)
            else:
                body = await resp.json()
                logging.error(f"{servicename} failed - {resp.status} - {body}")
                raise web.HTTPBadRequest(
                    reason=f"Error - {resp.status}: {body['detail']}."
                )
        return f"Slettet competition format {resp.status}."

    async def get_competition_formats(self, token: str) -> list:
        """Get competition_formats function."""
        competition_formats = []
        headers = MultiDict(
            [
                (hdrs.CONTENT_TYPE, "application/json"),
                (hdrs.AUTHORIZATION, f"Bearer {token}"),
            ]
        )

        async with (
            ClientSession() as session,
            session.get(
                f"{COMPETITION_FORMAT_SERVICE_URL}/competition-formats", headers=headers
            ) as resp,
        ):
            logging.debug(f"get_competition_formats - got response {resp.status}")
            if resp.status == HTTPStatus.OK:
                competition_formats = await resp.json()
                logging.debug(
                    f"competition_formats - got response {competition_formats}"
                )
            elif resp.status == HTTPStatus.UNAUTHORIZED:
                err_msg = f"Login expired: {resp}"
                raise Exception(err_msg)
            else:
                servicename = "get_competition_formats"
                body = await resp.json()
                logging.error(f"{servicename} failed - {resp.status} - {body}")
                raise web.HTTPBadRequest(
                    reason=f"Error - {resp.status}: {body['detail']}."
                )
        return competition_formats

    async def get_competition_format_by_name(self, token: str, name: str) -> dict:
        """Get the global competition_format with this name, {} if none."""
        headers = MultiDict(
            [
                (hdrs.CONTENT_TYPE, "application/json"),
                (hdrs.AUTHORIZATION, f"Bearer {token}"),
            ]
        )
        async with (
            ClientSession() as session,
            session.get(
                f"{COMPETITION_FORMAT_SERVICE_URL}/competition-formats",
                headers=headers,
                params={"name": name},
            ) as resp,
        ):
            logging.debug(f"get_competition_format_by_name - got {resp.status}")
            if resp.status == HTTPStatus.OK:
                competition_formats = await resp.json()
                return competition_formats[0] if competition_formats else {}
            if resp.status == HTTPStatus.NOT_FOUND:
                return {}
            if resp.status == HTTPStatus.UNAUTHORIZED:
                err_msg = f"Login expired: {resp}"
                raise Exception(err_msg)
            servicename = "get_competition_format_by_name"
            body = await resp.json()
            logging.error(f"{servicename} failed - {resp.status} - {body}")
            raise web.HTTPBadRequest(reason=f"Error - {resp.status}: {body['detail']}.")

    def get_standard_competition_formats(self) -> list[dict]:
        """Get the standard competition formats from the config files.

        The name comes from the file (see standard_format_name), and the
        file's datatype must be that of its folder.
        """
        standard_formats = []
        for file in sorted(STANDARD_FORMATS_DIR.glob("*/*.json")):
            try:
                with file.open() as json_file:
                    standard_format = json.load(json_file)
            except Exception as e:
                error_text = f"Standard competition format {file} could not be read."
                logging.exception(error_text)
                raise Exception(error_text) from e
            if (
                file.parent.name not in TYPE_LABELS
                or standard_format.get("datatype") != file.parent.name
            ):
                error_text = (
                    f"Standard competition format {file} has datatype "
                    f"{standard_format.get('datatype')}, not {file.parent.name}."
                )
                raise Exception(error_text)
            standard_format["name"] = standard_format_name(file)
            standard_formats.append(standard_format)
        return standard_formats

    async def update_competition_format(self, token: str, request_body: dict) -> str:
        """Generate update_competition_format standard values."""
        servicename = "update_competition_format"
        headers = MultiDict(
            [
                (hdrs.CONTENT_TYPE, "application/json"),
                (hdrs.AUTHORIZATION, f"Bearer {token}"),
            ]
        )
        url = f"{COMPETITION_FORMAT_SERVICE_URL}/competition-formats/{require_id(request_body['id'])}"
        async with (
            ClientSession() as session,
            session.put(url, headers=headers, json=request_body) as resp,
        ):
            res = resp.status
            logging.debug(f"update_competition_format result - got response {resp}")
            if res == HTTPStatus.NO_CONTENT:
                pass
            elif resp.status == HTTPStatus.UNAUTHORIZED:
                err_msg = f"401 Unathorized - {servicename}"
                raise web.HTTPBadRequest(reason=err_msg)
            else:
                body = await resp.json()
                logging.error(f"{servicename} failed - {resp.status} - {body}")
                raise web.HTTPBadRequest(
                    reason=f"Error - {resp.status}: {body['detail']}."
                )
        return f"Oppdatert competition format {resp.status}."
