"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from skipjack.web.downloads import MOUNTED_ROOTS
from skipjack.web.dates import day_label, month_label
from skipjack.web.paths import DATA_DIR, STATIC_DIR, TEMPLATES_DIR
from skipjack.web.routes import (
    about,
    compare,
    data,
    errata,
    home,
    trends,
    turnout,
    voterfile,
    voters,
    race,
    reports,
    results,
    young,
)
from skipjack.web.maps import load_shapes
from skipjack.web.results import party_name, shown_party
from skipjack.web.summary import signed
from skipjack.web.urls import slugify


def possessive(name: str) -> str:
    """A proper name's possessive, AP style: Allegany's, but Prince George's stays."""
    return name if name.endswith("'s") else name + "'s"


def configure_templates(
    templates: Jinja2Templates,
    base: str = "",
    static_site: bool = False,
    db_download: bool = False,
) -> None:
    """Set what every template can see.

    base: prefix for internal links ("" on the live server, "/skipjack" for a project site).
    static_site: True when pages are pre-rendered; hides what only a live server can answer.
    db_download: True when the SQLite file is offered for download.
    """
    templates.env.filters["slug"] = slugify
    templates.env.filters["signed"] = signed
    templates.env.filters["possessive"] = possessive
    templates.env.filters["month_label"] = month_label
    templates.env.filters["day_label"] = day_label
    templates.env.filters["party_name"] = party_name
    templates.env.filters["shown_party"] = shown_party
    templates.env.globals.update(
        base=base, static_site=static_site, db_download=db_download, county_shapes=load_shapes
    )


def create_app() -> FastAPI:
    application = FastAPI(title="Skipjack", docs_url=None, redoc_url=None)

    application.state.templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    configure_templates(application.state.templates)
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    # the turnout files are not mounted: they are served gated per family so a certified
    # election's unofficial tallies stay unpublished (see routes/data.py:turnout_download)
    for folder in MOUNTED_ROOTS:
        if (DATA_DIR / folder).exists():
            application.mount(
                f"/downloads/{folder}",
                StaticFiles(directory=str(DATA_DIR / folder)),
                name=f"downloads-{folder}",
            )

    application.include_router(home.router)
    application.include_router(voters.router)
    application.include_router(trends.router)
    application.include_router(compare.router)
    application.include_router(young.router)
    application.include_router(race.router)
    application.include_router(turnout.router)
    application.include_router(results.router)
    application.include_router(reports.router)
    application.include_router(voterfile.router)
    application.include_router(data.router)
    application.include_router(errata.router)
    application.include_router(about.router)

    return application


app = create_app()
