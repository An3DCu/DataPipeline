"""The routes. Each one asks a reader and turns its problems into an answer with a line."""

import pymysql
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pymongo.errors import ConnectionFailure
from starlette.types import ASGIApp, Receive, Scope, Send

from datapipeline import __version__
from datapipeline.config import COUNTRIES
from datapipeline.tables.mysql import NO_ANSWER
from datapipeline.web.ads import AdReader, Moved, NoAd, NotReady
from datapipeline.web.market import MarketReader
from datapipeline.web.search import Searcher

LONGEST = 200
HOSTS = ("127.0.0.1", "localhost")


def problem(status: int, line: str) -> JSONResponse:
    return JSONResponse({"detail": line}, status)


class OnlyThisComputer:
    """Refuses a request under another host name.

    A site can point its own name at 127.0.0.1. Its pages could then read every answer.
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
        await self.app(scope, receive, send)


def create_app(searcher: Searcher, market: MarketReader, ads: AdReader) -> FastAPI:
    # FastAPI's own pages for trying out an API load their script from another site.
    app = FastAPI(title="DataPipeline", version=__version__, docs_url=None, redoc_url=None)
    app.add_middleware(OnlyThisComputer)

    @app.exception_handler(NotReady)
    def not_ready(request: Request, error: NotReady) -> JSONResponse:
        return problem(503, str(error))

    @app.exception_handler(ConnectionFailure)
    def no_mongodb(request: Request, error: ConnectionFailure) -> JSONResponse:
        return problem(503, "MongoDB isn't answering.")

    @app.exception_handler(pymysql.OperationalError)
    def no_mysql(request: Request, error: pymysql.OperationalError) -> JSONResponse:
        if error.args[0] not in NO_ANSWER:
            raise error
        return problem(503, "MySQL isn't answering.")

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

    return app
