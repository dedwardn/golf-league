"""Correct and Enter card on a round's Cards card: Check the card for that row, filled with its
card or empty (R13, R15)."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from test_admin import NOTICE, OPEN_YOUR_ADMIN_LINK, Visitor, a_player, a_wrong_cookie, no_cookie
from test_admin_round import a_draft
from test_admin_round_cards import assert_opens, card_rows
from test_app import (
    ADMIN_TOKEN,
    DESIGN,
    HALF,
    HOLE,
    NAV,
    SUBMIT,
    TOTAL,
    WARN,
    an_app,
    check,
    form_of,
    screen,
)

from fixtures.database import a_copy, a_template, everything, load
from fixtures.team_season import t3_open
from league.services.clock import utc_now
from league.services.run import correction_view, enter_card_view, void_card

CAM = "/admin/rounds/1/cards/r1-cam/correct"
HAL = "/admin/rounds/1/enter/hal"
CLOSING_LINE = "A mistake after you submit is fixed by the admin."


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return a_template(tmp_path_factory.mktemp("template"), {"t3-open": t3_open()})


@pytest.fixture
def database(tmp_path: Path, template: Path) -> Iterator[Engine]:
    engine = a_copy(template, tmp_path)
    yield engine
    engine.dispose()


@pytest.fixture
def browse(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, database: Engine
) -> Iterator[Callable[[str], TestClient]]:
    apps: list[FastAPI] = []

    def a_browser(season_id: str) -> TestClient:
        apps.append(an_app(monkeypatch, tmp_path / "league.db", season_id))
        return TestClient(apps[-1], follow_redirects=False)

    yield a_browser
    for app in apps:
        app.state.engine.dispose()


@pytest.fixture
def admin(browse: Callable[[str], TestClient]) -> TestClient:
    client = browse("t3-open")
    client.get(f"/admin/k/{ADMIN_TOKEN}")
    return client


def correct_of(row: list[str]) -> list[str]:
    """The Correct link in a row and what follows it, or nothing in a row without one."""
    return row[row.index("Correct") - 1 :] if "Correct" in row else []


def test_r13_correct_sits_before_void_in_each_row_with_a_card(admin: TestClient) -> None:
    rows = card_rows(admin.get("/admin/rounds/1"))
    assert rows[0] == [
        "cam",
        "76",
        "In Mon 5 Jan, 19:00",
        CAM,
        "Correct",
        "/admin/rounds/1/cards/r1-cam/void#row-cam",
        "Void",
    ]
    assert rows[3] == ["hal", "No card", "/admin/rounds/1/enter/hal", "Enter card"]


@pytest.mark.parametrize(
    ("number", "holder", "card_id"),
    [
        pytest.param(3, "gold", "r3-gold", id="shared-ball"),
        pytest.param(5, "gold", "r5-gold", id="closed-round"),
    ],
)
def test_r13_correct_is_on_a_shared_ball_and_a_closed_rounds_rows(
    admin: TestClient, number: int, holder: str, card_id: str
) -> None:
    rows = card_rows(admin.get(f"/admin/rounds/{number}"))
    row = next(row for row in rows if row[0] == holder)
    assert correct_of(row)[:2] == [f"/admin/rounds/{number}/cards/{card_id}/correct", "Correct"]
    assert all(correct_of(row) for row in rows if row[1] != "No card")


def test_r13_correct_opens_check_the_card_filled_with_the_card(
    admin: TestClient, database: Engine
) -> None:
    before = everything(database)
    response = admin.get(CAM)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert everything(database) == before
    page = response.text
    cam = t3_open().rounds[0].cards["cam"]
    assert [value for *_, value, _, _ in HOLE.findall(page)] == [str(s) for s in cam.scores]
    assert screen(page)[:5] == [
        "\N{LEFTWARDS ARROW}",
        "Check the card",
        "Trinity Forest Golf Club",
        "White tee \N{MIDDLE DOT} Par 72",
        "cam's 18 holes",
    ]
    assert TOTAL.findall(page) == ["76"]
    assert SUBMIT.findall(page) == [""]
    assert CLOSING_LINE not in screen(page)
    assert 'href="/admin/rounds/1#row-cam" aria-label="Back"' in page
    assert f'method="post" action="{CAM}#row-cam">' in page
    assert f'formmethod="get" formaction="{CAM}">Check the card</button>' in page
    assert ("nav__item--on", "/admin/rounds", "Rounds") in [
        ("nav__item--on" if on else "", href, name) for on, href, name in NAV.findall(page)
    ]


def test_r13_a_correction_checked_with_an_empty_hole_outlines_it(admin: TestClient) -> None:
    page = admin.get(CAM, params=form_of(DESIGN) | {"h5": ""}).text
    assert [hole for hole, outlined, *_ in HOLE.findall(page) if outlined] == ["5"]
    assert WARN.findall(page) == ["Looks like an error on hole 5."]
    assert HALF.findall(page) == [("Out", ""), ("In", "")]
    assert SUBMIT.findall(page) == [" disabled"]


@pytest.mark.parametrize(
    ("number", "card_id", "holder"),
    [
        pytest.param(1, "r1-cam", "cam", id="open-round"),
        pytest.param(5, "r5-gold", "gold", id="closed-round"),
    ],
)
def test_r13_submit_card_replaces_the_scores_and_keeps_submitted_at(
    admin: TestClient, database: Engine, number: int, card_id: str, holder: str
) -> None:
    before = load(database, "t3-open")
    path = f"/admin/rounds/{number}/cards/{card_id}/correct"
    assert_opens(admin.post(path, data=form_of(DESIGN)), number)
    round_ = before.rounds[number - 1]
    held = "team_cards" if holder in round_.team_cards else "cards"
    cards = getattr(round_, held)
    corrected = replace(cards[holder], scores=DESIGN)
    rounds = tuple(
        replace(r, **{held: {**cards, holder: corrected}}) if r.number == number else r
        for r in before.rounds
    )
    assert load(database, "t3-open") == replace(before, rounds=rounds)


def test_r13_submit_card_with_a_hole_in_error_stores_nothing_and_redraws(
    admin: TestClient, database: Engine
) -> None:
    before = everything(database)
    response = admin.post(CAM, data=form_of(DESIGN) | {"h5": ""})
    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert everything(database) == before
    page = response.text
    assert "cam's 18 holes" in screen(page)
    assert WARN.findall(page) == ["Looks like an error on hole 5."]
    assert f'method="post" action="{CAM}#row-cam">' in page
    assert ("/admin/rounds", "Rounds") in [(href, name) for _, href, name in NAV.findall(page)]


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("/admin/rounds/1/cards/r1-nobody/correct", id="unknown-card"),
        pytest.param("/admin/rounds/1/cards/r3-gold/correct", id="another-rounds-card"),
        pytest.param("/admin/rounds/99/cards/r1-cam/correct", id="no-round"),
    ],
)
def test_r13_a_correction_no_row_holds_stores_nothing(
    admin: TestClient, database: Engine, path: str
) -> None:
    before = everything(database)
    number = int(path.split("/")[3])
    assert_opens(admin.get(path), number)
    assert_opens(admin.post(path, data=form_of(DESIGN)), number)
    assert everything(database) == before


@pytest.mark.parametrize("visitor", [no_cookie, a_player, a_wrong_cookie])
def test_correct_refuses_a_visit_without_the_admin_cookie(
    browse: Callable[[str], TestClient], database: Engine, visitor: Visitor
) -> None:
    browser = visitor(browse("t3-open"))
    before = everything(database)
    for response in (browser.get(CAM), browser.post(CAM, data=form_of(DESIGN))):
        assert response.status_code == 401
        assert NOTICE.findall(response.text) == [OPEN_YOUR_ADMIN_LINK]
    assert everything(database) == before


def test_section_7_the_players_check_the_card_is_unchanged(
    browse: Callable[[str], TestClient],
) -> None:
    page = check(browse, "hal", 1, form_of(DESIGN)).text
    assert "Your 18 holes" in screen(page)
    assert CLOSING_LINE in screen(page)
    assert '<form id="card" class="card" method="post" action="/rounds/1/cards">' in page
    assert not NAV.findall(page)


def enter_of(row: list[str]) -> list[str]:
    """The Enter card link in a row and its name, or nothing in a row without one."""
    return row[row.index("Enter card") - 1 :] if "Enter card" in row else []


def test_r13_enter_card_ends_each_no_card_row_of_an_open_round(admin: TestClient) -> None:
    rows = card_rows(admin.get("/admin/rounds/1"))
    assert [row[0] for row in rows if enter_of(row)] == ["hal"]
    assert enter_of(rows[3]) == [HAL, "Enter card"]
    blue = card_rows(admin.get("/admin/rounds/3"))[0]
    assert blue == ["blue", "No card", "/admin/rounds/3/enter/blue", "Enter card"]


def test_r13_a_closed_rounds_no_card_row_has_no_enter_card(
    admin: TestClient, database: Engine
) -> None:
    admin.post("/admin/rounds/1/close")
    assert card_rows(admin.get("/admin/rounds/1"))[3] == ["hal", "No card"]
    before = everything(database)
    assert_opens(admin.get(HAL), 1)
    assert_opens(admin.post(HAL, data=form_of(DESIGN)), 1)
    assert everything(database) == before


def test_r13_enter_card_opens_check_the_card_empty(admin: TestClient, database: Engine) -> None:
    before = everything(database)
    response = admin.get(HAL)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert everything(database) == before
    page = response.text
    assert [value for *_, value, _, _ in HOLE.findall(page)] == [""] * 18
    assert screen(page)[:5] == [
        "\N{LEFTWARDS ARROW}",
        "Check the card",
        "Trinity Forest Golf Club",
        "White tee \N{MIDDLE DOT} Par 72",
        "hal's 18 holes",
    ]
    assert TOTAL.findall(page) == []
    assert SUBMIT.findall(page) == [" disabled"]
    assert CLOSING_LINE not in screen(page)
    assert 'href="/admin/rounds/1#row-hal" aria-label="Back"' in page
    assert f'method="post" action="{HAL}#row-hal">' in page
    assert f'formmethod="get" formaction="{HAL}">Check the card</button>' in page
    assert ("nav__item--on", "/admin/rounds", "Rounds") in [
        ("nav__item--on" if on else "", href, name) for on, href, name in NAV.findall(page)
    ]


def test_r13_an_entry_checked_shows_its_total_or_its_holes_in_error(admin: TestClient) -> None:
    page = admin.get(HAL, params=form_of(DESIGN)).text
    assert TOTAL.findall(page) == [str(sum(DESIGN))]
    assert SUBMIT.findall(page) == [""]
    page = admin.get(HAL, params=form_of(DESIGN) | {"h5": ""}).text
    assert [hole for hole, outlined, *_ in HOLE.findall(page) if outlined] == ["5"]
    assert WARN.findall(page) == ["Looks like an error on hole 5."]
    assert SUBMIT.findall(page) == [" disabled"]


@pytest.mark.parametrize(
    ("number", "holder", "held"),
    [
        pytest.param(1, "hal", "cards", id="own-ball"),
        pytest.param(3, "blue", "team_cards", id="shared-ball"),
    ],
)
def test_r13_submit_card_enters_the_holders_card_at_the_time_it_is_entered(
    admin: TestClient, database: Engine, number: int, holder: str, held: str
) -> None:
    before = load(database, "t3-open")
    start = utc_now()
    assert_opens(admin.post(f"/admin/rounds/{number}/enter/{holder}", data=form_of(DESIGN)), number)
    after = load(database, "t3-open")
    card = getattr(after.rounds[number - 1], held)[holder]
    assert card.scores == DESIGN
    assert start <= card.submitted_at <= utc_now()
    round_ = before.rounds[number - 1]
    entered = replace(round_, **{held: {**getattr(round_, held), holder: card}})
    rounds = tuple(entered if r.number == number else r for r in before.rounds)
    assert after == replace(before, rounds=rounds)
    row = next(row for row in card_rows(admin.get(f"/admin/rounds/{number}")) if row[0] == holder)
    assert row[1] == str(sum(DESIGN))
    assert [row[-3], row[-1]] == ["Correct", "Void"]


def test_r13_an_entry_with_a_hole_in_error_stores_nothing_and_redraws(
    admin: TestClient, database: Engine
) -> None:
    before = everything(database)
    response = admin.post(HAL, data=form_of(DESIGN) | {"h5": ""})
    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert everything(database) == before
    page = response.text
    assert "hal's 18 holes" in screen(page)
    assert WARN.findall(page) == ["Looks like an error on hole 5."]
    assert f'method="post" action="{HAL}#row-hal">' in page
    assert [value for *_, value, _, _ in HOLE.findall(page)] == [
        "" if hole == 5 else str(score) for hole, score in enumerate(DESIGN, start=1)
    ]
    assert ("nav__item--on", "/admin/rounds", "Rounds") in [
        ("nav__item--on" if on else "", href, name) for on, href, name in NAV.findall(page)
    ]


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("/admin/rounds/1/enter/cam", id="row-with-a-card"),
        pytest.param("/admin/rounds/1/enter/blue", id="team-in-an-own-ball-round"),
        pytest.param("/admin/rounds/1/enter/nobody", id="unknown-holder"),
        pytest.param("/admin/rounds/99/enter/hal", id="no-round"),
    ],
)
def test_r13_an_entry_no_row_takes_stores_nothing(
    admin: TestClient, database: Engine, path: str
) -> None:
    before = everything(database)
    number = int(path.split("/")[3])
    assert_opens(admin.get(path), number)
    assert_opens(admin.post(path, data=form_of(DESIGN)), number)
    assert everything(database) == before


def test_r13_a_second_submit_card_stores_one_card(admin: TestClient, database: Engine) -> None:
    admin.post(HAL, data=form_of(DESIGN))
    before = everything(database)
    assert_opens(admin.post(HAL, data=form_of(DESIGN)), 1)
    assert everything(database) == before


def test_r13_an_entry_on_a_draft_stores_nothing(
    browse: Callable[[str], TestClient], database: Engine
) -> None:
    a_draft(database)
    client = browse("t3")
    client.get(f"/admin/k/{ADMIN_TOKEN}")
    before = everything(database)
    path = "/admin/rounds/6/enter/blue"
    assert_opens(client.get(path), 6)
    assert_opens(client.post(path, data=form_of(DESIGN)), 6)
    assert everything(database) == before


@pytest.mark.parametrize("visitor", [no_cookie, a_player, a_wrong_cookie])
def test_enter_card_refuses_a_visit_without_the_admin_cookie(
    browse: Callable[[str], TestClient], database: Engine, visitor: Visitor
) -> None:
    browser = visitor(browse("t3-open"))
    before = everything(database)
    for response in (browser.get(HAL), browser.post(HAL, data=form_of(DESIGN))):
        assert response.status_code == 401
        assert NOTICE.findall(response.text) == [OPEN_YOUR_ADMIN_LINK]
    assert everything(database) == before


def test_r13_an_entry_the_write_refuses_opens_the_round_and_stores_nothing(
    admin: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = enter_card_view(database, "t3-open", 1, "hal", DESIGN)
    monkeypatch.setattr("league.web.admin_card.enter_card_view", lambda *_: stale)
    assert_opens(admin.post(HAL, data=form_of(DESIGN)), 1)
    before = everything(database)
    assert_opens(admin.post(HAL, data=form_of(DESIGN)), 1)
    assert everything(database) == before


def test_r13_a_correction_the_write_refuses_opens_the_round_and_stores_nothing(
    admin: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = correction_view(database, "t3-open", 1, "r1-cam", DESIGN)
    monkeypatch.setattr("league.web.admin_card.correction_view", lambda *_: stale)
    void_card(database, "t3-open", "r1-cam")
    before = everything(database)
    assert_opens(admin.post(CAM, data=form_of(DESIGN)), 1)
    assert everything(database) == before
