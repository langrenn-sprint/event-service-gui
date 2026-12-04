"""Fake the backend services for the aiohttp client, in place of aioresponses.

aioresponses builds aiohttp's ClientResponse itself, which broke with aiohttp
3.14 (and no aioresponses release works with it). FakeHttp keeps the parts of
its API these tests use, but answers through a real local server, so the
responses are made by aiohttp itself:

    async with FakeHttp(passthrough=["http://127.0.0.1"]) as mocked:
        mocked.post(f"{USER_SERVICE_URL}/login", payload={"token": token})
        ...
        mocked.requests[("POST", URL(f"{USER_SERVICE_URL}/login"))][0].kwargs

A request to a registered URL is recorded in `requests` and sent to the local
server, which returns the registered status, payload or body, and headers.
Each response is used once, unless registered with repeat=True. A request to
any other URL fails with ClientConnectionError, as a service that is down,
except URLs starting with one in `passthrough` (the app under test).
"""

import inspect
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from aiohttp import ClientConnectionError, ClientSession, web
from aiohttp.test_utils import TestServer
from yarl import URL


class RequestCall(NamedTuple):
    """A request the app made: its keyword arguments (json, headers, ...)."""

    args: tuple
    kwargs: dict


@dataclass
class Route:
    """A registered response."""

    method: str
    url: URL
    status: int = 200
    payload: Any = None
    body: str | bytes | None = None
    headers: dict = field(default_factory=dict)
    exception: Exception | None = None
    callback: Callable | None = None
    repeat: bool = False


class FakeHttp:
    """Answer the app's requests to the backend services (see module doc)."""

    def __init__(self, passthrough: list[str] | None = None) -> None:
        self.passthrough = passthrough or []
        self.routes: list[Route] = []
        self.requests: dict[tuple[str, URL], list[RequestCall]] = {}
        self._answers: dict[str, tuple[Route, URL, dict]] = {}
        self._server: TestServer | None = None
        self._original: Callable | None = None

    # --- Registering responses -------------------------------------------------

    def add(self, method: str, url: str, **response: Any) -> None:
        self.routes.append(Route(method.upper(), URL(url), **response))

    def get(self, url: str, **response: Any) -> None:
        self.add("GET", url, **response)

    def post(self, url: str, **response: Any) -> None:
        self.add("POST", url, **response)

    def put(self, url: str, **response: Any) -> None:
        self.add("PUT", url, **response)

    def delete(self, url: str, **response: Any) -> None:
        self.add("DELETE", url, **response)

    def patch(self, url: str, **response: Any) -> None:
        self.add("PATCH", url, **response)

    # --- Starting and stopping -------------------------------------------------

    async def __aenter__(self) -> "FakeHttp":
        app = web.Application()
        app.router.add_route("*", "/{answer_id}", self._answer)
        self._server = TestServer(app)
        await self._server.start_server()
        self._original = ClientSession._request
        fake = self

        async def request(session: ClientSession, method: str, str_or_url: Any, **kwargs: Any):  # noqa: ANN202
            return await fake._request(session, method, str_or_url, **kwargs)

        ClientSession._request = request  # type: ignore[method-assign]
        return self

    async def __aexit__(self, *_: object) -> None:
        ClientSession._request = self._original  # type: ignore[method-assign]
        if self._server is not None:
            await self._server.close()

    # --- Answering -------------------------------------------------------------

    async def _request(
        self, session: ClientSession, method: str, str_or_url: Any, **kwargs: Any
    ) -> Any:
        assert self._original is not None
        assert self._server is not None
        url = URL(str(str_or_url))
        if kwargs.get("params"):
            url = url.extend_query(kwargs["params"])
        if any(str(url).startswith(p) for p in self.passthrough):
            return await self._original(session, method, str_or_url, **kwargs)

        method = method.upper()
        self.requests.setdefault((method, url), []).append(RequestCall((), kwargs))
        route = next(
            (r for r in self.routes if r.method == method and r.url == url), None
        )
        if route is None:
            msg = f"Connection refused: {method} {url}"
            raise ClientConnectionError(msg)
        if not route.repeat:
            self.routes.remove(route)
        if route.exception is not None:
            raise route.exception

        answer_id = str(len(self._answers))
        self._answers[answer_id] = (route, url, kwargs)
        forwarded = {k: v for k, v in kwargs.items() if k != "params"}
        return await self._original(
            session, method, self._server.make_url(f"/{answer_id}"), **forwarded
        )

    async def _answer(self, request: web.Request) -> web.Response:
        route, url, kwargs = self._answers[request.match_info["answer_id"]]
        if route.callback is not None:
            result = route.callback(url, **kwargs)
            if inspect.isawaitable(result):
                await result
        if route.payload is not None:
            return web.json_response(
                route.payload, status=route.status, headers=route.headers
            )
        return web.Response(
            body=route.body, status=route.status, headers=route.headers
        )


__all__ = ["FakeHttp", "RequestCall"]
