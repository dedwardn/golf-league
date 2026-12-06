import html
import re
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from test_app import ADMIN_TOKEN, an_app, cookie_parts

from fixtures.database import golden_database
from fixtures.season import SEASON as S9B
from fixtures.team_season import SEASON as T3
from league.domain.tees import Tee
from league.services.play import player_for_link_token
from league.services.setup import create_tee, link_tokens, stored_tee

OPEN_YOUR_ADMIN_LINK = "Open your admin link."
NOTE = "Name the course and tee exactly as Trackman lists them"
RATING = "The course rating is a number with one decimal, such as 71.8."
WHOLE = "Slope, par and stroke index are whole numbers."
INPUT = re.compile(r'<input [^>]*name="([^"]+)" value="([^"]*)"')
READONLY = re.compile(r'<input [^>]*name="([^"]+)" value="[^"]*" readonly>')
WARN = re.compile(r'<p class="card card--warn help"[^>]*>([^<]+)</p>')
NOTICE = re.compile(r'<p class="card card--sunken help"[^>]*>([^<]+)</p>')
HEADING = re.compile(r'<h1 class="h1"[^>]*>([^<]+)</h1>')
PAR = re.compile(r'<span class="meta">Par</span><span class="num"[^>]*>(\d+)</span>')
NINES = re.compile(r'<div class="tablehead"[^>]*><span>(\w+ nine)</span>')
CHECK = "Stroke index uses 1 to 18 once each"
SHOWN_LINK = re.compile(r'overflow-wrap:anywhere">([^<]+)</span>')
LINK_LABEL = re.compile(r'<div class="label"[^>]*>([^<]+&#39;s link)</div>')
ROSTER = re.compile(
    r'<a class="row card card--sunken"[^>]*href="([^"]+)"><span[^>]*>([^<]+)</span></a>'
)
GOLDEN = ["ann", "bob", "cam", "dee", "eve", "fay", "gus", "hal"]
BACK = re.compile(
    r'<a class="btn btn--ghost btn--icon" href="([^"]+)" aria-label="Back to season">'
)
BACK_TO_COURSES = re.compile(
    r'<a class="btn btn--ghost btn--icon" href="([^"]+)" aria-label="Back to courses">'
)
TEE_ROW = re.compile(
    r'<a class="row card card--sunken"[^>]*href="([^"]+)">'
    r'<span class="grow"[^>]*>([^<]+)</span><span class="meta"[^>]*>([^<]+)</span></a>'
)
ADD_A_TEE = '<a class="btn btn--primary btn--block" href="/admin/tees/new">Add a course and tee</a>'
NAV = re.compile(r'<a class="nav__item( nav__item--on)?" href="([^"]+)">(\w+)</a>')
S9B_TEE = S9B.rounds[0].tee
WHITE = T3.rounds[0].tee
# Drawn in docs/design/admin-tee.html, whose course and tee T3 stores as White.
DESIGN = Tee(
    "Trinity Forest Golf Club",
    "White",
    (4, 5, 3, 4, 5, 4, 4, 3, 4, 5, 3, 4, 4, 4, 4, 5, 3, 4),
    (12, 8, 18, 2, 6, 10, 14, 16, 4, 7, 11, 13, 3, 15, 9, 5, 17, 1),
    718,
    129,
)
BLACK = replace(DESIGN, name="Black")
# Shares no number with the design or the fixtures, whose tees all have par 72.
UNDRAWN = Tee(
    "Cabot Citrus Farms Karoo",
    "Blue",
    (4, 4, 3, 5) * 4 + (5, 4),
    tuple(range(18, 0, -1)),
    694,
    118,
)
FIELDS = (
    "course",
    "tee",
    "rating",
    "slope",
    *(f"par{hole}" for hole in range(1, 19)),
    *(f"si{hole}" for hole in range(1, 19)),
)

Visitor = Callable[[TestClient], TestClient]


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[FastAPI]:
    """The app on both golden seasons."""
    golden_database(tmp_path).dispose()
    app = an_app(monkeypatch, tmp_path / "league.db", "t3")
    yield app
    app.state.engine.dispose()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    """A browser that has followed no link yet."""
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    """That browser once it has opened the admin's link."""
    client.get(f"/admin/k/{ADMIN_TOKEN}")
    return client


def a_form(tee: Tee, rating: str = "", slope: str = "") -> dict[str, str]:
    """The tee form filled with the tee, its rating or slope as typed when one is given."""
    whole, tenth = divmod(tee.course_rating_tenths, 10)
    return {
        "course": tee.course,
        "tee": tee.name,
        "rating": rating or f"{whole}.{tenth}",
        "slope": slope or str(tee.slope),
        **{f"par{hole}": str(par) for hole, par in enumerate(tee.pars, 1)},
        **{f"si{hole}": str(index) for hole, index in enumerate(tee.stroke_indexes, 1)},
    }


def the_link_page_of(player_id: str) -> str:
    return f"/admin/players/link?{urlencode({'player': player_id})}"


def the_page_of(tee: Tee) -> str:
    return f"/admin/tees/change?{urlencode({'course': tee.course, 'tee': tee.name})}"


def values(response: Response) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in INPUT.findall(response.text)}


def warns(response: Response) -> list[str]:
    return [html.unescape(text) for text in WARN.findall(response.text)]


def stored(app: FastAPI, tee: Tee) -> Tee | None:
    return stored_tee(app.state.engine, tee.course, tee.name)


ADMIN_COOKIE = {
    f"admin_token={ADMIN_TOKEN}",
    "httponly",
    "max-age=34560000",
    "path=/",
    "samesite=lax",
}


def test_admin_link_sets_the_cookie_and_lands_on_season_setup(client: TestClient) -> None:
    response = client.get(f"/admin/k/{ADMIN_TOKEN}")
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/season"
    assert cookie_parts(response) == ADMIN_COOKIE
    assert client.get("/admin/season").status_code == 200


def test_d19_admin_link_over_https_sets_a_secure_cookie(app: FastAPI) -> None:
    https = TestClient(app, base_url="https://testserver", follow_redirects=False)
    response = https.get(f"/admin/k/{ADMIN_TOKEN}")
    assert response.status_code == 303
    assert cookie_parts(response) == {*ADMIN_COOKIE, "secure"}
    assert https.get("/admin/season").status_code == 200


@pytest.mark.parametrize("path", ["/admin/k/wrong", "/admin/k/%C3%B8", "/admin/k/ann-link"])
def test_a_wrong_admin_link_is_refused_and_sets_no_cookie(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 401
    assert NOTICE.findall(response.text) == [OPEN_YOUR_ADMIN_LINK]
    assert "set-cookie" not in response.headers


def no_cookie(client: TestClient) -> TestClient:
    return client


def a_player(client: TestClient) -> TestClient:
    client.get("/k/ann-link")
    return client


def a_wrong_cookie(client: TestClient) -> TestClient:
    client.cookies.set("admin_token", "wrong")
    return client


@pytest.mark.parametrize("visitor", [no_cookie, a_player, a_wrong_cookie])
def test_admin_pages_refuse_a_visit_without_the_admin_cookie(
    app: FastAPI, client: TestClient, visitor: Visitor
) -> None:
    create_tee(app.state.engine, UNDRAWN)
    browser = visitor(client)
    responses = [
        browser.get("/admin/tees"),
        browser.get("/admin/tees/new"),
        browser.post("/admin/tees", data=a_form(BLACK)),
        browser.get(the_page_of(UNDRAWN)),
        browser.post("/admin/tees/change", data=a_form(UNDRAWN, slope="140")),
        browser.get("/admin/players"),
        browser.post("/admin/players", data={"name": "Kim"}),
        browser.get(the_link_page_of("ann")),
        browser.post("/admin/players/link", data={"player": "ann"}),
    ]
    for response in responses:
        assert response.status_code == 401
        assert NOTICE.findall(response.text) == [OPEN_YOUR_ADMIN_LINK]
    assert stored(app, BLACK) is None
    assert stored(app, UNDRAWN) == UNDRAWN
    assert "Kim" not in link_tokens(app.state.engine)
    assert link_tokens(app.state.engine)["ann"] == "ann-link"


PEBBLE = replace(UNDRAWN, course="Pebble & Spyglass / Links")


def tee_rows(response: Response) -> list[tuple[str, str, str]]:
    """Each row of Courses as where it goes, its course and its tee name."""
    return [
        (html.unescape(href), html.unescape(course), html.unescape(tee))
        for href, course, tee in TEE_ROW.findall(response.text)
    ]


def test_courses_lists_every_stored_tee_each_opening_its_page(
    app: FastAPI, admin: TestClient
) -> None:
    """In order of course and then tee name: Old Links before Pebble catches an order by tee
    name, and Trinity's Blue before its White an order by course alone."""
    create_tee(app.state.engine, UNDRAWN)
    create_tee(app.state.engine, PEBBLE)
    rows = tee_rows(admin.get("/admin/tees"))
    assert [(course, tee) for _, course, tee in rows] == [
        ("Cabot Citrus Farms Karoo", "Blue"),
        ("Old Links", "White"),
        ("Pebble & Spyglass / Links", "Blue"),
        ("Trinity Forest Golf Club", "Blue"),
        ("Trinity Forest Golf Club", "White"),
    ]
    for href, course, tee in rows:
        page = admin.get(href)
        assert HEADING.findall(page.text) == ["Change a tee"]
        shown = values(page)
        assert (shown["course"], shown["tee"]) == (course, tee)


def test_courses_has_add_a_course_and_tee_at_the_top_opening_the_empty_form(
    admin: TestClient,
) -> None:
    text = admin.get("/admin/tees").text
    first_row = TEE_ROW.search(text)
    assert first_row is not None
    assert -1 < text.find(ADD_A_TEE) < first_row.start()
    assert admin.get("/admin/tees/new").status_code == 200


def test_courses_with_no_stored_tee_shows_only_add_a_course_and_tee(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app = an_app(monkeypatch, tmp_path / "empty.db", "t3")
    browser = TestClient(app, follow_redirects=False)
    browser.get(f"/admin/k/{ADMIN_TOKEN}")
    response = browser.get("/admin/tees")
    app.state.engine.dispose()
    assert response.status_code == 200
    assert ADD_A_TEE in response.text
    assert 'class="row card card--sunken"' not in response.text


def test_add_a_tee_opens_an_empty_form(admin: TestClient) -> None:
    response = admin.get("/admin/tees/new")
    assert HEADING.findall(response.text) == ["Add a course and tee"]
    assert values(response) == dict.fromkeys(FIELDS, "")
    assert READONLY.findall(response.text) == []
    assert NOTE in warns(response)[0]
    assert PAR.findall(response.text) == []


def test_the_tee_screen_has_the_player_pages_width(app: FastAPI, admin: TestClient) -> None:
    """Drawn for the phone first, in one column under the season's name."""
    create_tee(app.state.engine, UNDRAWN)
    for path in ("/admin/tees", "/admin/tees/new", the_page_of(UNDRAWN)):
        text = admin.get(path).text
        assert '<main class="page stack">' in text
        assert "page--wide" not in text
        assert "t3 &middot; Admin" in text


def test_add_a_tee_stores_the_design_tee_and_opens_its_page(
    app: FastAPI, admin: TestClient
) -> None:
    """Under the name Black, since T3 stores the design's course and tee as White."""
    response = admin.post("/admin/tees", data=a_form(BLACK, rating="71.8"))
    assert response.status_code == 303
    assert response.headers["location"] == the_page_of(BLACK)
    assert stored(app, BLACK) == BLACK


def test_a_course_holding_a_slash_and_an_ampersand_opens_its_own_page(
    app: FastAPI, admin: TestClient
) -> None:
    tee = PEBBLE
    response = admin.post("/admin/tees", data=a_form(tee))
    assert stored(app, tee) == tee
    page = admin.get(response.headers["location"])
    assert page.status_code == 200
    assert values(page)["course"] == "Pebble & Spyglass / Links"


def test_a_stored_tee_reads_back_its_numbers(app: FastAPI, admin: TestClient) -> None:
    create_tee(app.state.engine, UNDRAWN)
    response = admin.get(the_page_of(UNDRAWN))
    assert HEADING.findall(response.text) == ["Change a tee"]
    shown = values(response)
    assert (shown["course"], shown["tee"], shown["rating"], shown["slope"]) == (
        "Cabot Citrus Farms Karoo",
        "Blue",
        "69.4",
        "118",
    )
    assert [shown[f"par{hole}"] for hole in range(1, 19)] == [str(par) for par in UNDRAWN.pars]
    assert [shown[f"si{hole}"] for hole in range(1, 19)] == [str(i) for i in range(18, 0, -1)]
    assert PAR.findall(response.text) == ["73"]
    assert NINES.findall(response.text) == ["Front nine", "Back nine"]
    assert CHECK in response.text


def test_a_stored_tee_has_its_course_and_tee_read_only(app: FastAPI, admin: TestClient) -> None:
    create_tee(app.state.engine, UNDRAWN)
    assert READONLY.findall(admin.get(the_page_of(UNDRAWN)).text) == ["course", "tee"]


REPEATED = a_form(BLACK) | {"si18": "12"}
PAR_7 = a_form(BLACK) | {"par1": "7"}


@pytest.mark.parametrize(
    ("form", "refusal"),
    [
        pytest.param(REPEATED, "stroke indexes are 1 to 18, once each", id="r13-repeated-index"),
        pytest.param(PAR_7, "every par is 3 to 6", id="r13-par-of-7"),
        pytest.param(a_form(BLACK, rating="71.85"), RATING, id="rating-71.85"),
        pytest.param(a_form(BLACK, rating="71,85"), RATING, id="rating-71,85"),
        pytest.param(a_form(BLACK, rating="71,8,0"), RATING, id="rating-two-commas"),
        pytest.param(a_form(BLACK, rating="71,8.0"), RATING, id="rating-comma-and-dot"),
        pytest.param(a_form(BLACK, rating="abc"), RATING, id="rating-abc"),
        pytest.param(a_form(BLACK, rating="nan"), RATING, id="rating-nan"),
        pytest.param(a_form(BLACK, rating="1e999999"), RATING, id="rating-overflow"),
        pytest.param(a_form(BLACK, slope="12x"), WHOLE, id="slope-no-number"),
        pytest.param(a_form(BLACK, rating="abc", slope="12x"), RATING, id="rating-read-first"),
        pytest.param(a_form(BLACK) | {"course": " "}, "a tee has a course name", id="no-course"),
        pytest.param(
            a_form(BLACK, slope="99999999999999999999"), "a slope is 55 to 155", id="r13-huge-slope"
        ),
        pytest.param(a_form(BLACK, slope="0"), "a slope is 55 to 155", id="r13-slope-0"),
        pytest.param(
            a_form(BLACK, rating="1e20"), "a course rating is 50.0 to 90.0", id="r13-huge-rating"
        ),
    ],
)
def test_a_refused_tee_shows_the_form_as_typed_with_its_refusal(
    app: FastAPI, admin: TestClient, form: dict[str, str], refusal: str
) -> None:
    response = admin.post("/admin/tees", data=form)
    assert response.status_code == 400
    assert warns(response) == [refusal]
    assert values(response) == form
    assert PAR.findall(response.text) == []
    assert stored(app, BLACK) is None


def test_a_missing_field_is_refused_as_no_number(app: FastAPI, admin: TestClient) -> None:
    form = a_form(BLACK)
    del form["si9"]
    response = admin.post("/admin/tees", data=form)
    assert warns(response) == [WHOLE]
    assert values(response)["si9"] == ""
    assert stored(app, BLACK) is None


def test_course_and_tee_are_trimmed_at_the_ends(app: FastAPI, admin: TestClient) -> None:
    form = a_form(BLACK) | {"course": "  Trinity Forest Golf Club ", "tee": " Black  "}
    response = admin.post("/admin/tees", data=form)
    assert response.headers["location"] == the_page_of(BLACK)
    assert stored(app, BLACK) == BLACK


def test_a_second_tee_of_one_course_and_name_is_refused(app: FastAPI, admin: TestClient) -> None:
    response = admin.post("/admin/tees", data=a_form(DESIGN))
    assert response.status_code == 400
    assert warns(response) == ["tee White of Trinity Forest Golf Club is already stored"]
    assert stored(app, DESIGN) == WHITE


@pytest.mark.parametrize(
    ("rating", "tenths"), [("72.0", 720), ("72", 720), ("71.80", 718), ("71,8", 718), ("72,0", 720)]
)
def test_change_a_tee_rerates_it(app: FastAPI, admin: TestClient, rating: str, tenths: int) -> None:
    create_tee(app.state.engine, UNDRAWN)
    response = admin.post("/admin/tees/change", data=a_form(UNDRAWN, rating=rating))
    assert response.status_code == 303
    assert response.headers["location"] == the_page_of(UNDRAWN)
    assert stored(app, UNDRAWN) == replace(UNDRAWN, course_rating_tenths=tenths)


def test_r14_a_tee_with_a_card_is_not_changed(app: FastAPI, admin: TestClient) -> None:
    response = admin.post("/admin/tees/change", data=a_form(S9B_TEE, slope="140"))
    assert response.status_code == 400
    assert warns(response) == ["tee White of Old Links has a card on it"]
    assert READONLY.findall(response.text) == ["course", "tee"]
    assert PAR.findall(response.text) == []
    assert CHECK not in response.text
    assert stored(app, S9B_TEE) == S9B_TEE


def test_a_change_of_a_tee_nobody_stored_is_refused(app: FastAPI, admin: TestClient) -> None:
    response = admin.post("/admin/tees/change", data=a_form(UNDRAWN))
    assert response.status_code == 400
    assert warns(response) == ["no tee Blue of Cabot Citrus Farms Karoo"]
    assert stored(app, UNDRAWN) is None


def test_the_page_of_a_tee_nobody_stored_reads_no_such_tee(admin: TestClient) -> None:
    response = admin.get(the_page_of(UNDRAWN))
    assert response.status_code == 404
    assert NOTICE.findall(response.text) == ["No such tee."]


def roster(response: Response) -> list[str]:
    return [html.unescape(name) for _, name in ROSTER.findall(response.text)]


def shown_link(response: Response) -> str:
    links = SHOWN_LINK.findall(response.text)
    assert len(links) == 1
    return html.unescape(links[0])


def opens(client: TestClient, link: str) -> bool:
    """Whether a player's link signs them in, read in a browser of its own."""
    return TestClient(client.app, follow_redirects=False).get(link).status_code == 303


def test_add_a_player_opens_an_empty_form_and_the_roster(admin: TestClient) -> None:
    response = admin.get("/admin/players")
    assert response.status_code == 200
    assert HEADING.findall(response.text) == ["Add a player"]
    assert values(response) == {"name": ""}
    assert roster(response) == GOLDEN
    assert SHOWN_LINK.findall(response.text) == []
    assert '<main class="page stack">' in response.text


def test_add_a_player_stores_them_and_opens_their_link(app: FastAPI, admin: TestClient) -> None:
    """A name trimmed at the ends keeps its case."""
    response = admin.post("/admin/players", data={"name": " Kim "})
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/players/link?player=Kim"
    page = admin.get(response.headers["location"])
    assert page.status_code == 200
    token = link_tokens(app.state.engine)["Kim"]
    assert shown_link(page) == f"http://testserver/k/{token}"
    assert player_for_link_token(app.state.engine, token) == "Kim"
    assert opens(admin, f"/k/{token}")
    assert [html.unescape(label) for label in LINK_LABEL.findall(page.text)] == ["Kim's link"]
    assert roster(page) == ["Kim", *GOLDEN]
    assert re.search(r'href="[^"]*/k/', page.text) is None


def test_d20_add_a_player_link_over_https_reads_https(app: FastAPI) -> None:
    https = TestClient(app, base_url="https://league.example", follow_redirects=False)
    https.get(f"/admin/k/{ADMIN_TOKEN}")
    page = https.get(https.post("/admin/players", data={"name": "Kim"}).headers["location"])
    token = link_tokens(app.state.engine)["Kim"]
    assert shown_link(page) == f"https://league.example/k/{token}"


def test_an_empty_name_is_refused_and_stores_nothing(app: FastAPI, admin: TestClient) -> None:
    response = admin.post("/admin/players", data={"name": "  "})
    assert response.status_code == 400
    assert warns(response) == ["a player has a name"]
    assert values(response) == {"name": "  "}
    assert list(link_tokens(app.state.engine)) == GOLDEN


def test_a_stored_name_is_refused_with_the_name_as_typed(app: FastAPI, admin: TestClient) -> None:
    response = admin.post("/admin/players", data={"name": " ann "})
    assert response.status_code == 400
    assert warns(response) == ["player ann is already stored"]
    assert values(response) == {"name": " ann "}
    assert SHOWN_LINK.findall(response.text) == []
    assert roster(response) == GOLDEN
    assert opens(admin, "/k/ann-link")


def test_new_link_stops_the_old_one(app: FastAPI, admin: TestClient) -> None:
    before = link_tokens(app.state.engine)
    response = admin.post("/admin/players/link", data={"player": "ann"})
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/players/link?player=ann"
    link = shown_link(admin.get(response.headers["location"]))
    token = link.removeprefix("http://testserver/k/")
    assert token != "ann-link"
    assert link_tokens(app.state.engine) == before | {"ann": token}
    assert player_for_link_token(app.state.engine, token) == "ann"
    assert not opens(admin, "/k/ann-link")
    assert opens(admin, "/k/bob-link")


def test_each_roster_row_opens_that_players_link(app: FastAPI, admin: TestClient) -> None:
    """A name with a space and a letter outside ASCII, so only an encoded href opens it."""
    admin.post("/admin/players", data={"name": "Kim Sørli"})
    rows = dict(
        (html.unescape(name), href)
        for href, name in ROSTER.findall(admin.get("/admin/players").text)
    )
    page = admin.get(html.unescape(rows["Kim Sørli"]))
    assert page.status_code == 200
    assert [html.unescape(label) for label in LINK_LABEL.findall(page.text)] == ["Kim Sørli's link"]
    assert shown_link(page) == f"http://testserver/k/{link_tokens(app.state.engine)['Kim Sørli']}"


@pytest.mark.parametrize("send", ["get", "post"])
def test_the_page_of_a_player_nobody_stored_reads_no_such_player(
    app: FastAPI, admin: TestClient, send: str
) -> None:
    if send == "get":
        response = admin.get(the_link_page_of("nobody"))
    else:
        response = admin.post("/admin/players/link", data={"player": "nobody"})
    assert response.status_code == 404
    assert NOTICE.findall(response.text) == ["No such player."]
    assert list(link_tokens(app.state.engine)) == GOLDEN


def nav(response: Response) -> list[tuple[str, str, bool]]:
    """Each tab of the admin nav as its name, where it goes, and whether it is marked."""
    return [(name, href, bool(on)) for on, href, name in NAV.findall(response.text)]


def the_nav(marked: str) -> list[tuple[str, str, bool]]:
    """The admin nav as drawn, Season, Rounds, Players and Courses, with one tab marked."""
    tabs = [
        ("Season", "/admin/season"),
        ("Rounds", "/admin/rounds"),
        ("Players", "/admin/players"),
        ("Courses", "/admin/tees"),
    ]
    return [(name, href, name == marked) for name, href in tabs]


def test_every_admin_screen_has_the_nav_with_its_own_tab_marked(
    app: FastAPI, admin: TestClient
) -> None:
    """A link opened on the phone starts a browser without the admin cookie, so the admin moves
    between screens only by tapping."""
    create_tee(app.state.engine, UNDRAWN)
    courses = [
        admin.get("/admin/tees"),
        admin.get("/admin/tees/new"),
        admin.get(the_page_of(UNDRAWN)),
        admin.post("/admin/tees", data=a_form(BLACK, rating="abc")),
    ]
    players = [
        admin.get("/admin/players"),
        admin.get(the_link_page_of("ann")),
        admin.post("/admin/players", data={"name": "ann"}),
    ]
    for response in courses:
        assert nav(response) == the_nav("Courses")
    # Add a course and tee and Change a tee go back to Courses, also when opened from a round.
    assert BACK_TO_COURSES.findall(courses[0].text) == []
    for response in courses[1:]:
        assert BACK_TO_COURSES.findall(response.text) == ["/admin/tees"]
    for response in players:
        assert nav(response) == the_nav("Players")
        assert BACK.findall(response.text) == ["/admin/season"]
