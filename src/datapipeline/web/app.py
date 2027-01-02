"""The routes. Each one asks a reader and turns its problems into an answer with a line."""

import pymysql
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from pymongo.errors import ConnectionFailure
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as AnyHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from datapipeline import __version__
from datapipeline.config import COUNTRIES
from datapipeline.tables.mysql import NO_ANSWER
from datapipeline.web.ads import AdReader, Moved, NoAd, NotReady
from datapipeline.web.market import MarketReader
from datapipeline.web.pages import add_pages, error_page
from datapipeline.web.search import Searcher
from datapipeline.web.views import Views

LONGEST = 200
HOSTS = ("127.0.0.1", "localhost")


# A page may only load what this server gives it. No other site can show it in a frame.
HEADERS = {
    "content-security-policy": (
        "default-src 'none'; style-src 'self'; script-src 'self'; font-src 'self'; "
        "img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
}


def problem(status: int, line: str) -> JSONResponse:
    return JSONResponse({"detail": line}, status, HEADERS)


def for_api(request: Request) -> bool:
    return request.url.path.startswith(("/api/", "/openapi.json"))


def told(request: Request, status: int, line: str) -> Response:
    """A browser gets a page with the line. The API gives it as JSON."""
    if for_api(request):
        return problem(status, line)
    return error_page(request, status, line)


class OnlyThisComputer:
    """Refuses a request under another host name.

    A site can point its own name at 127.0.0.1. Its pages could then read every answer. Every
    answer also tells the browser to load nothing from another site.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            sent = dict(scope["headers"]).get(b"host", b"").decode("latin-1")
            if sent.partition(":")[0].lower() not in HOSTS:
                line = "This server only answers to 127.0.0.1 and localhost."
                await problem(400, line)(scope, receive, send)
                return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(HEADERS)
            await send(message)

        await self.app(scope, receive, with_headers)


def create_app(searcher: Searcher, market: MarketReader, ads: AdReader, views: Views) -> FastAPI:
    # FastAPI's own pages for trying out an API load their script from another site.
    app = FastAPI(title="DataPipeline", version=__version__, docs_url=None, redoc_url=None)
    app.add_middleware(OnlyThisComputer)

    @app.exception_handler(NotReady)
    def not_ready(request: Request, error: NotReady) -> Response:
        return told(request, 503, str(error))

    @app.exception_handler(ConnectionFailure)
    def no_mongodb(request: Request, error: ConnectionFailure) -> Response:
        return told(request, 503, "MongoDB isn't answering.")

    @app.exception_handler(pymysql.OperationalError)
    def no_mysql(request: Request, error: pymysql.OperationalError) -> Response:
        if error.args[0] not in NO_ANSWER:
            raise error
        return told(request, 503, "MySQL isn't answering.")

    @app.exception_handler(AnyHTTPException)
    async def refused(request: Request, error: AnyHTTPException) -> Response:
        if for_api(request):
            return await http_exception_handler(request, error)
        line = f"There is no page at {request.url.path}."
        return error_page(
            request, error.status_code, line if error.status_code == 404 else error.detail
        )

    @app.exception_handler(Exception)
    def unplanned(request: Request, error: Exception) -> Response:
        """The terminal gets the error itself. The answer tells nothing about it.

        It's sent from outside the middleware. So it needs its headers here.
        """
        if for_api(request):
            return PlainTextResponse("Internal Server Error", 500, HEADERS)
        answer = error_page(request, 500, "The terminal has the details.")
        answer.headers.update(HEADERS)
        return answer

    @app.get("/api/search")
    def search(words: str = "", older: bool = False) -> dict:
        """The ads that fit best and the films and photos that fit as well."""
        words = words.strip()
        if not words:
            raise HTTPException(400, "Type what to search for.")
        if len(words) > LONGEST:
            raise HTTPException(400, f"A search takes {LONGEST} characters at most.")
        return searcher.answer(words, older=older)

    @app.get("/api/market")
    def countries() -> dict:
        """The market numbers of every country."""
        return market.countries()

    @app.get("/api/market/{country}")
    def categories(country: str) -> dict:
        """One country's numbers per category."""
        if country not in COUNTRIES:
            raise HTTPException(404, f"There is no country {country} here.")
        return market.categories(country)

    @app.get("/api/ads/{ad_id}", response_model=None)
    def one_ad(ad_id: str) -> dict | RedirectResponse:
        """One clean ad with its copies, their steps and every time they were seen."""
        try:
            return ads.answer(ad_id)
        except Moved as moved:
            return RedirectResponse(f"/api/ads/{moved.ad_id}", 307)
        except NoAd as missing:
            raise HTTPException(404, str(missing)) from None

    add_pages(app, searcher, market, ads, views, LONGEST)
    return app
