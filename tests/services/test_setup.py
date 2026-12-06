from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from fixtures.database import a_copy, a_template, everything, load, save_whole_round
from fixtures.season import SEASON as S9B
from fixtures.team_season import SEASON as T3
from fixtures.team_season import t3_first, t3_open
from league.domain.facts import Card, SeasonFacts
from league.domain.tees import Tee
from league.services.play import admin_season_view, player_for_link_token
from league.services.round_setup import RoundSetup, create_round
from league.services.run import close_round, reopen_round, void_card
from league.services.setup import (
    add_season_team,
    change_tee,
    correct_seed_index,
    create_player,
    create_season,
    create_tee,
    link_tokens,
    replace_link_token,
    stored_season,
    stored_tee,
)

OPENS = datetime(2026, 3, 2, 8, 0)
CLOSES = datetime(2026, 3, 9, 22, 0)
S9B_TEE = S9B.rounds[0].tee
WHITE = T3.rounds[0].tee
BLUE = T3.rounds[2].tee
# A tee no round is on, with S9b's numbers.
FRESH_TEE = replace(S9B_TEE, name="Yellow")


def on(tee: Tee) -> tuple[str, str]:
    """The course and tee name a round setup names its tee by."""
    return (tee.course, tee.name)


def rerated(tee: Tee) -> Tee:
    """The tee of that course and name with other numbers."""
    return replace(tee, course_rating_tenths=700, slope=125)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return a_template(
        tmp_path_factory.mktemp("template"), {"t3-open": t3_open(), "t3-first": t3_first()}
    )


@pytest.fixture
def database(template: Path, tmp_path: Path) -> Iterator[Engine]:
    engine = a_copy(template, tmp_path)
    yield engine
    engine.dispose()


def assert_refused(engine: Engine, action: Callable[[], object], match: str) -> None:
    """A ValueError from the service or the domain, not the database's, and nothing stored."""
    before = everything(engine)
    with pytest.raises(ValueError, match=match):
        action()
    assert everything(engine) == before


def stored(engine: Engine, course: str, tee_name: str) -> Tee:
    """The tee stored under that course and tee name, which a test expects to be there."""
    tee = stored_tee(engine, course, tee_name)
    assert tee is not None
    return tee


def test_create_player_link_token_finds_them(database: Engine) -> None:
    link_token = create_player(database, "ida")
    assert player_for_link_token(database, link_token) == "ida"


def test_create_player_gives_each_player_their_own_link_token(database: Engine) -> None:
    assert create_player(database, "ida") != create_player(database, "jon")


def test_replaced_link_token_finds_them_and_the_old_one_finds_nobody(database: Engine) -> None:
    old = create_player(database, "ida")
    jons = create_player(database, "jon")
    new = replace_link_token(database, "ida")
    assert player_for_link_token(database, new) == "ida"
    assert player_for_link_token(database, old) is None
    assert player_for_link_token(database, jons) == "jon"


def test_replacing_the_link_token_of_an_unknown_player_is_refused(database: Engine) -> None:
    assert_refused(database, lambda: replace_link_token(database, "nobody"), "no player nobody")


def test_create_player_refuses_a_stored_player(database: Engine) -> None:
    create_player(database, "ida")
    assert_refused(database, lambda: create_player(database, "ida"), "player ida is already stored")


def test_create_player_refuses_an_empty_id(database: Engine) -> None:
    assert_refused(database, lambda: create_player(database, ""), "a player has a name")


def test_link_tokens_reads_what_create_and_replace_wrote(database: Engine) -> None:
    ida = create_player(database, "ida")
    create_player(database, "jon")
    jon = replace_link_token(database, "jon")
    tokens = link_tokens(database)
    assert (tokens["ida"], tokens["jon"]) == (ida, jon)


def test_create_tee_stores_the_tee(database: Engine) -> None:
    create_tee(database, FRESH_TEE)
    assert stored(database, *on(FRESH_TEE)) == FRESH_TEE


def test_create_tee_refuses_a_stored_course_and_name(database: Engine) -> None:
    assert_refused(database, lambda: create_tee(database, rerated(WHITE)), "already stored")


def test_create_tee_stores_a_new_course_with_a_stored_tee_name(database: Engine) -> None:
    """White is stored, of T3's course and of S9b's, but not of this one."""
    tee = replace(WHITE, course="New Links")
    create_tee(database, tee)
    assert stored(database, *on(tee)) == tee


def test_stored_tee_reads_the_tee_and_none_for_a_tee_nobody_stored(database: Engine) -> None:
    assert stored_tee(database, *on(WHITE)) == WHITE
    assert stored_tee(database, "Nowhere", "White") is None


def test_change_tee_refuses_a_tee_nobody_stored(database: Engine) -> None:
    nobodys = replace(FRESH_TEE, course="Nowhere")
    assert_refused(database, lambda: change_tee(database, nobodys), "no tee Yellow of Nowhere")


def test_r14_tee_without_a_card_is_changed(database: Engine) -> None:
    create_tee(database, FRESH_TEE)
    setup = RoundSetup("s9b", 5, *on(FRESH_TEE), OPENS, CLOSES, S9B.rounds[0].contests)
    create_round(database, setup)
    change_tee(database, rerated(FRESH_TEE))
    assert stored(database, *on(FRESH_TEE)) == rerated(FRESH_TEE)


def test_r14_tee_with_a_card_is_not_changed(database: Engine) -> None:
    assert_refused(database, lambda: change_tee(database, rerated(S9B_TEE)), "has a card")


def test_r14_tee_with_a_team_card_is_not_changed(database: Engine) -> None:
    """T3's shared-ball rounds are on Blue, which holds team cards only."""
    assert_refused(database, lambda: change_tee(database, rerated(BLUE)), "has a card")


def test_r14_tee_whose_only_card_is_voided_is_changed(database: Engine) -> None:
    card = Card("r5-ann", OPENS, S9B.rounds[0].cards["ann"].scores)
    lone = replace(S9B.rounds[0], number=5, tee=FRESH_TEE, cards={"ann": card}, closed_at=None)
    with database.begin() as connection:
        save_whole_round(connection, "s9b", lone)
    void_card(database, "s9b", "r5-ann")
    change_tee(database, rerated(FRESH_TEE))
    assert stored(database, *on(FRESH_TEE)) == rerated(FRESH_TEE)


GOLDEN_SETUPS = [
    pytest.param(replace(S9B, rounds=(), provisional=frozenset({"ann"})), id="s9b"),
    pytest.param(replace(T3, rounds=()), id="t3"),
]


@pytest.mark.parametrize("facts", GOLDEN_SETUPS)
def test_create_season_stores_the_golden_season_setup(database: Engine, facts: SeasonFacts) -> None:
    create_season(database, "new", facts)
    assert load(database, "new") == facts


def test_section_7_create_season_refuses_a_season_team_naming_a_player_without_a_seed_index(
    database: Engine,
) -> None:
    seeds = {player: seed for player, seed in S9B.seed_index_tenths.items() if player != "fay"}
    facts = replace(S9B, rounds=(), seed_index_tenths=seeds)
    assert_refused(
        database, lambda: create_season(database, "new", facts), r"fay is not in the season\."
    )


def test_section_7_create_season_refuses_a_team_season_without_a_team(database: Engine) -> None:
    facts = replace(T3, rounds=(), seed_index_tenths={}, teams={})
    assert_refused(database, lambda: create_season(database, "new", facts), r"at least one team\.")
    create_season(database, "new", replace(S9B, rounds=(), teams={}))
    assert load(database, "new").teams == {}


def test_create_season_refuses_a_stored_season(database: Engine) -> None:
    facts = replace(T3, rounds=())
    assert_refused(database, lambda: create_season(database, "t3", facts), "already stored")


def test_stored_season_reads_the_season_and_none_for_one_nobody_stored(database: Engine) -> None:
    assert stored_season(database, "t3") == T3
    assert stored_season(database, "nobody") is None


def seed(engine: Engine, season_id: str, player_id: str) -> int:
    return load(engine, season_id).seed_index_tenths[player_id]


def test_r15_seed_index_is_corrected_while_no_round_is_closed(database: Engine) -> None:
    correct_seed_index(database, "t3-first", "ann", 25)
    assert seed(database, "t3-first", "ann") == 25
    assert (seed(database, "t3", "ann"), seed(database, "s9b", "ann")) == (20, 0)


def test_r15_seed_index_corrected_outside_minus_5_to_54_is_refused(database: Engine) -> None:
    assert_refused(
        database,
        lambda: correct_seed_index(database, "t3-first", "ann", 541),
        "not -5.0 to 54.0",
    )


def test_r15_seed_index_is_locked_once_round_one_closes(database: Engine) -> None:
    close_round(database, "t3-first", 1, CLOSES)
    assert_refused(
        database,
        lambda: correct_seed_index(database, "t3-first", "ann", 25),
        "fixed once a round is closed",
    )


def test_r15_seed_index_is_corrected_once_the_only_closed_round_reopens(database: Engine) -> None:
    close_round(database, "t3-first", 1, CLOSES)
    reopen_round(database, "t3-first", 1)
    correct_seed_index(database, "t3-first", "ann", 25)
    assert seed(database, "t3-first", "ann") == 25


def test_r15_seed_index_stays_locked_when_round_one_reopens_before_a_later_closed_round(
    database: Engine,
) -> None:
    reopen_round(database, "t3", 1)
    assert_refused(
        database,
        lambda: correct_seed_index(database, "t3", "ann", 25),
        "fixed once a round is closed",
    )


def test_r15_individual_season_seed_index_is_corrected_after_round_one_closes(
    database: Engine,
) -> None:
    correct_seed_index(database, "s9b", "ann", 5)
    assert seed(database, "s9b", "ann") == 5
    assert (seed(database, "t3", "ann"), seed(database, "t3-open", "ann")) == (20, 20)


def test_seed_index_of_a_player_not_seeded_in_the_season_is_refused(database: Engine) -> None:
    """gus is a league player seeded in T3, not in S9b."""
    assert_refused(
        database,
        lambda: correct_seed_index(database, "s9b", "gus", 5),
        "has no seed index in season s9b",
    )


# Drawn in docs/design/admin-season.html, stored through create_season as Season setup stores it.
DESIGN_SEEDS = {"Daniel": 60, "Henrik": 110, "Inge": 8, "Jens": 1, "Mats": 108, "Terje": 84}
DESIGN_TEAMS = {
    "Daniel": "Daniel & Henrik",
    "Henrik": "Daniel & Henrik",
    "Jens": "Jens & Terje",
    "Terje": "Jens & Terje",
    "Inge": "Inge & Mats",
    "Mats": "Inge & Mats",
}


@pytest.fixture
def design(database: Engine) -> Engine:
    """The design's season stored as "design", with Kari and Ola stored outside it."""
    for player_id in [*DESIGN_SEEDS, "Kari", "Ola"]:
        create_player(database, player_id)
    facts = replace(T3, rounds=(), seed_index_tenths=DESIGN_SEEDS, teams=DESIGN_TEAMS)
    create_season(database, "design", facts)
    return database


def test_r15_add_season_team_seeds_both_players_and_stores_the_team(design: Engine) -> None:
    add_season_team(design, "design", "Kari & Ola", {"Kari": 84, "Ola": -8})
    facts = load(design, "design")
    assert facts.seed_index_tenths == {**DESIGN_SEEDS, "Kari": 84, "Ola": -8}
    assert facts.teams == {**DESIGN_TEAMS, "Kari": "Kari & Ola", "Ola": "Kari & Ola"}
    assert facts.provisional == frozenset()


def test_r9_r10_team_added_after_rounds_closed_leaves_every_closed_round_as_it_was(
    database: Engine,
) -> None:
    for player_id in ("Kari", "Ola"):
        create_player(database, player_id)
    before = admin_season_view(database, "t3")
    add_season_team(database, "t3", "purple", {"Kari": 84, "Ola": -8})
    after = admin_season_view(database, "t3")
    assert after.rounds == before.rounds
    assert [row for row in after.standings if row.competitor_id != "purple"] == list(
        before.standings
    )
    [purple] = [row for row in after.standings if row.competitor_id == "purple"]
    assert (purple.points, purple.counted_cards) == (0, 0)


def test_r15_team_added_once_a_round_is_closed_has_its_league_indexes_fixed(
    database: Engine,
) -> None:
    for player_id in ("Kari", "Ola"):
        create_player(database, player_id)
    add_season_team(database, "t3", "purple", {"Kari": 84, "Ola": -8})
    assert_refused(
        database,
        lambda: correct_seed_index(database, "t3", "Kari", 90),
        r"League indexes are fixed once a round is closed\.",
    )


REFUSED_TEAMS = [
    pytest.param(
        "Jens & Terje", {"Kari": 84, "Ola": -8}, r"Jens & Terje is already a team\.", id="team"
    ),
    pytest.param(
        "Kari & Ola", {"Ola": -8, "Mats": 84}, r"Mats is already in the season\.", id="seeded"
    ),
    pytest.param(
        "Kari & Ola", {"Kari": 84}, "every team of a team season has two players", id="one"
    ),
    pytest.param("Kari & Ola", {"Kari": 602, "Ola": -8}, "not -5.0 to 54.0", id="range"),
    pytest.param(
        "Inge", {"Kari": 84, "Ola": -8}, "no team's id is a seeded player's id", id="named"
    ),
]


@pytest.mark.parametrize(("team_id", "seeds", "match"), REFUSED_TEAMS)
def test_r15_team_that_does_not_fit_the_season_is_refused(
    design: Engine, team_id: str, seeds: dict[str, int], match: str
) -> None:
    assert_refused(design, lambda: add_season_team(design, "design", team_id, seeds), match)
