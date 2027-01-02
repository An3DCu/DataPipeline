"""The pages. The server fills the templates. Jinja2 turns every value into text."""

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from datapipeline.config import COUNTRIES, IT_PAGES, PAGES
from datapipeline.web.ads import AdReader, Moved, NoAd
from datapipeline.web.market import MarketReader
from datapipeline.web.search import Searcher
from datapipeline.web.views import Views
from datapipeline.web.words import COUNTRIES as COUNTRY_NAMES

HERE = Path(__file__).parent
TITLES = {404: "Not found", 503: "Not ready yet"}
ON = ("on", "true", "1", "yes")

templates = Jinja2Templates(HERE / "templates")


def show(request: Request, template: str, status: int = 200, /, **values: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, template, values, status_code=status)


def error_page(request: Request, status: int, line: str) -> HTMLResponse:
    """The line of the API in the look of the pages."""
    title = TITLES.get(status, "Something went wrong")
    return show(request, "problem.html", status, title=title, line=line)


def add_pages(
    app: FastAPI,
    searcher: Searcher,
    market: MarketReader,
    ads: AdReader,
    views: Views,
    longest: int,
) -> None:
    """Adds the addresses for a browser. None of them is part of the API's description."""
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def search(request: Request, words: str = "", older: str = "") -> HTMLResponse:
        words, also_older = words.strip(), older.lower() in ON
        given = {"words": words, "older": also_older, "on": "search"}
        if not words:
            return show(request, "start.html", newest=f"{searcher.newest():,}", **given)
        if len(words) > longest:
            line = f"A search takes {longest} characters at most."
            return show(request, "start.html", 400, line=line, **given)
        found = views.search(searcher.answer(words, older=also_older))
        return show(request, "search.html", **found, **given)

    @app.get("/market", include_in_schema=False)
    def all_countries(request: Request) -> HTMLResponse:
        found = views.market(market.countries())
        depth = {"it_pages": IT_PAGES, "pages": PAGES}
        names = [COUNTRY_NAMES[code].removeprefix("the ") for code in COUNTRIES]
        return show(request, "market.html", on="market", short=names, **depth, **found)

    @app.get("/market/{country}", include_in_schema=False)
    def one_country(request: Request, country: str) -> HTMLResponse:
        if country not in COUNTRIES:
            return error_page(request, 404, f"There is no country {country} here.")
        every = {one["country"]: one for one in market.countries()["countries"]}
        found = views.country(market.categories(country), every[country])
        return show(request, "country.html", on="market", **found)

    @app.get("/ads/{ad_id}", include_in_schema=False, response_model=None)
    def one_ad(request: Request, ad_id: str) -> Response:
        try:
            found = views.ad(ads.answer(ad_id))
        except Moved as moved:
            return RedirectResponse(f"/ads/{moved.ad_id}", 307)
        except NoAd as missing:
            return error_page(request, 404, str(missing))
        return show(request, "ad.html", on="search", words="", older=False, **found)

    @app.get("/pictures/{kind}/{key}", include_in_schema=False)
    def picture(request: Request, kind: str, key: str) -> Response:
        found = views.picture(kind, key) if kind in ("frames", "photos") else None
        if found is None:
            return error_page(request, 404, "There is no such picture.")
        body, media_type = found
        return Response(body, media_type=media_type)
