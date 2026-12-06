import html
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Engine
from test_admin import (
    NOTICE,
    OPEN_YOUR_ADMIN_LINK,
    Visitor,
    a_player,
    a_wrong_cookie,
    nav,
    no_cookie,
    the_nav,
    warns,
)
from test_admin_season import (
    DESIGN,
    INPUT,
    NEW,
    PLAYER_ROW,
    PLAYERS,
    SEEDS,
    SELECT,
    SELECTED,
    TEAM_ROW,
    Opened,
    an_admin,
)
from test_app import ADMIN_TOKEN, an_app

from fixtures.database import everything, golden_database
from league.services.runtime import open_database
from league.services.setup import create_player, stored_season

PAGE = "/admin/season/team"
LOCK = (
    "League indexes are fixed once a round is closed, so check each Golfbox handicap before saving."
)
TEAM = "A team has a name and two players."
GOLFBOX = "A Golfbox handicap is a number with one decimal, such as 8.6."
OPTION = re.compile(r'<option value="([^"]*)"')
BACK = re.compile(
    r'<a class="btn btn--ghost btn--icon" href="([^"]+)" aria-label="Back to season">'
)
TYPED = {
    "team": " Kari & Ola ",
    "first": "Kari",
    "first_golfbox": "12.0",
    "second": "Ola",
    "second_golfbox": "+1.2",
}


@pytest.fixture
def design(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    """The admin's browser on the design's season, stored through Season setup, with Per, Ola
    and Kari stored after it in that order, outside the season."""
    engine = open_database(tmp_path / "league.db")
    for player_id in PLAYERS:
        create_player(engine, player_id)
    engine.dispose()
    app = an_app(monkeypatch, tmp_path / "league.db", NEW)
    admin = an_admin(app)
    assert admin.post("/admin/season", data=DESIGN).status_code == 303
    for player_id in ("Per", "Ola", "Kari"):
        create_player(app.state.engine, player_id)
    yield admin
    app.state.engine.dispose()


def engine_of(browser: TestClient) -> Engine:
    app = browser.app
    assert isinstance(app, FastAPI)
    return app.state.engine


@pytest.fixture
def golden(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Opened]:
    """Opens a browser that has followed no link yet on one golden season."""
    golden_database(tmp_path).dispose()
    apps: list[FastAPI] = []

    def opened(season_id: str) -> TestClient:
        apps.append(an_app(monkeypatch, tmp_path / "league.db", season_id))
        return TestClient(apps[-1], follow_redirects=False)

    yield opened
    for app in apps:
        app.state.engine.dispose()


def selects(response: Response) -> dict[str, tuple[list[str], list[str]]]:
    """Each player select as its options and the ones selected."""
    return {
        name: (OPTION.findall(options), SELECTED.findall(options))
        for name, options in SELECT.findall(response.text)
    }


def an_admin_on(golden: Opened, season_id: str) -> TestClient:
    browser = golden(season_id)
    browser.get(f"/admin/k/{ADMIN_TOKEN}")
    return browser


def test_section_7_add_a_team_lists_the_players_outside_the_season_in_id_order(
    design: TestClient,
) -> None:
    response = design.get(PAGE)
    assert response.status_code == 200
    outside = ["", "Kari", "Ola", "Per"]
    assert selects(response) == {"first": (outside, []), "second": (outside, [])}
    assert dict(INPUT.findall(response.text)) == {
        "team": "",
        "first_golfbox": "",
        "second_golfbox": "",
    }
    assert BACK.findall(response.text) == ["/admin/season"]
    assert nav(response) == the_nav("Season")
    assert LOCK not in html.unescape(response.text)


def test_r15_add_a_team_once_a_round_is_closed_reads_that_league_indexes_are_fixed(
    golden: Opened,
) -> None:
    response = an_admin_on(golden, "t3").get(PAGE)
    assert LOCK in html.unescape(response.text)


def test_section_7_save_team_stores_the_team_and_opens_season_setup(design: TestClient) -> None:
    response = design.post(PAGE, data=TYPED)
    assert (response.status_code, response.headers["location"]) == (303, "/admin/season")
    facts = stored_season(engine_of(design), NEW)
    assert facts is not None
    assert facts.seed_index_tenths == {**SEEDS, "Kari": 84, "Ola": -8}
    assert (facts.teams["Kari"], facts.teams["Ola"]) == ("Kari & Ola", "Kari & Ola")
    read_back = html.unescape(design.get("/admin/season").text)
    assert ("Kari", "8.4") in PLAYER_ROW.findall(read_back)
    assert ("Ola", "-0.8") in PLAYER_ROW.findall(read_back)
    assert ("Kari & Ola", "Kari & Ola") in TEAM_ROW.findall(read_back)


REFUSED = [
    pytest.param({"team": " "}, TEAM, id="no-name"),
    pytest.param({"second": ""}, TEAM, id="no-player"),
    pytest.param({"second": "Kari"}, TEAM, id="same-player"),
    pytest.param({"first_golfbox": ""}, GOLFBOX, id="no-golfbox"),
    pytest.param({"second_golfbox": "abc"}, GOLFBOX, id="abc"),
    pytest.param({"first_golfbox": "86"}, "the seed index of Kari is not -5.0 to 54.0", id="86"),
    pytest.param({"team": "Jens & Terje"}, "Jens & Terje is already a team.", id="stored-team"),
    pytest.param({"team": "Inge"}, "no team's id is a seeded player's id", id="player-name"),
]


@pytest.mark.parametrize(("changed", "refusal"), REFUSED)
def test_section_7_refused_save_team_shows_every_field_as_typed_and_stores_nothing(
    design: TestClient, changed: dict[str, str], refusal: str
) -> None:
    before = everything(engine_of(design))
    typed = {**TYPED, **changed}
    response = design.post(PAGE, data=typed)
    assert response.status_code == 400
    assert [html.unescape(warn) for warn in warns(response)] == [refusal]
    shown = {name: html.unescape(value) for name, value in INPUT.findall(response.text)}
    assert shown == {name: typed[name] for name in ("team", "first_golfbox", "second_golfbox")}
    chosen = {name: picked for name, (_, picked) in selects(response).items()}
    assert chosen == {name: [typed[name]] if typed[name] else [] for name in ("first", "second")}
    assert everything(engine_of(design)) == before


@pytest.mark.parametrize("visitor", [no_cookie, a_player, a_wrong_cookie])
def test_add_a_team_refuses_a_visit_without_the_admin_cookie(
    golden: Opened, visitor: Visitor
) -> None:
    browser = visitor(golden("t3"))
    before = everything(engine_of(browser))
    for response in (browser.get(PAGE), browser.post(PAGE, data=TYPED)):
        assert response.status_code == 401
        assert NOTICE.findall(response.text) == [OPEN_YOUR_ADMIN_LINK]
    assert everything(engine_of(browser)) == before


@pytest.mark.parametrize("season_id", ["nobody", "s9b"])
def test_add_a_team_opens_season_setup_with_no_season_stored_or_on_an_individual_season(
    golden: Opened, season_id: str
) -> None:
    """Decision 1 settles the seed share for a team season only."""
    browser = an_admin_on(golden, season_id)
    create_player(engine_of(browser), "Kari")
    create_player(engine_of(browser), "Ola")
    before = everything(engine_of(browser))
    for response in (browser.get(PAGE), browser.post(PAGE, data=TYPED)):
        assert (response.status_code, response.headers["location"]) == (303, "/admin/season")
    assert everything(engine_of(browser)) == before
