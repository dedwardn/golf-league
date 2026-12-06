from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select
from test_setup import (
    BLUE,
    CLOSES,
    OPENS,
    S9B_TEE,
    WHITE,
    assert_refused,
    on,
    stored,
)

from fixtures.database import a_copy, a_template, load
from fixtures.season import SEASON as S9B
from fixtures.team_season import SEASON as T3
from fixtures.team_season import t3_first, t3_open
from league.domain.facts import RoundFacts, SeasonFacts, StoredRound
from league.services.round_setup import RoundSetup, change_round, create_round, stored_rounds
from league.services.run import open_round
from league.store.schema import rounds

LATE_UNTIL = datetime(2026, 3, 16, 22, 0)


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


NEW_ROUNDS = [
    pytest.param(
        RoundSetup(
            "s9b", 5, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[0].contests, late_until=LATE_UNTIL
        ),
        id="individual-with-late-until",
    ),
    pytest.param(
        RoundSetup(
            "t3", 6, *on(BLUE), OPENS, CLOSES, T3.rounds[2].contests, format=T3.rounds[2].format
        ),
        id="team-with-format",
    ),
]


def window(engine: Engine, setup: RoundSetup) -> tuple[Any, ...]:
    with engine.connect() as connection:
        row = connection.execute(
            select(rounds.c.state, rounds.c.opens_at, rounds.c.closes_at).where(
                rounds.c.season_id == setup.season_id, rounds.c.number == setup.number
            )
        ).one()
    return tuple(row)


def opened(engine: Engine, setup: RoundSetup) -> RoundFacts:
    """The round the setup describes, as it loads once open."""
    return RoundFacts(
        number=setup.number,
        tee=stored(engine, setup.course, setup.tee_name),
        contests=setup.contests,
        cards={},
        pairings={},
        manual=(),
        closed_at=None,
        format=setup.format,
        late_until=setup.late_until,
    )


@pytest.mark.parametrize("setup", NEW_ROUNDS)
def test_r13_stored_rounds_list_a_created_draft_with_its_window(
    database: Engine, setup: RoundSetup
) -> None:
    create_round(database, setup)
    last = stored_rounds(database, setup.season_id)[-1]
    assert last == StoredRound(opened(database, setup), "draft", OPENS, CLOSES)


@pytest.mark.parametrize("setup", NEW_ROUNDS)
def test_r13_create_round_stores_a_draft(database: Engine, setup: RoundSetup) -> None:
    before = load(database, setup.season_id)
    create_round(database, setup)
    assert load(database, setup.season_id) == before
    assert window(database, setup) == ("draft", OPENS, CLOSES)
    open_round(database, setup.season_id, setup.number)
    assert load(database, setup.season_id).rounds[-1] == opened(database, setup)


REFUSED_ROUNDS = [
    pytest.param(
        RoundSetup(
            "s9b",
            5,
            *on(S9B_TEE),
            OPENS,
            CLOSES,
            S9B.rounds[0].contests,
            format=T3.rounds[0].format,
        ),
        "an individual season's round has no format",
        id="r15-format-in-an-individual-season",
    ),
    pytest.param(
        RoundSetup("t3", 6, *on(WHITE), OPENS, CLOSES, T3.rounds[0].contests),
        "round 6 of a team season has no format",
        id="r15-team-round-without-a-format",
    ),
    pytest.param(
        RoundSetup(
            "t3", 6, *on(WHITE), OPENS, CLOSES, S9B.rounds[1].contests, format=T3.rounds[0].format
        ),
        "a team season's contests are field or allplay",
        id="r15-duel-in-a-team-season",
    ),
    pytest.param(
        RoundSetup(
            "t3",
            6,
            *on(WHITE),
            OPENS,
            CLOSES,
            T3.rounds[0].contests,
            format=T3.rounds[0].format,
            late_until=LATE_UNTIL,
        ),
        "a team season's round takes no late cards",
        id="r13-late-until-in-a-team-season",
    ),
    pytest.param(
        RoundSetup("s9b", 4, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[3].contests),
        "The season already has a round 4.",
        id="r13-number-of-an-open-round",
    ),
    pytest.param(
        RoundSetup("s9b", 5, "Nowhere", "White", OPENS, CLOSES, S9B.rounds[0].contests),
        "no tee White of Nowhere",
        id="a-tee-nobody-stored",
    ),
]


@pytest.mark.parametrize(("setup", "match"), REFUSED_ROUNDS)
def test_r13_r15_round_that_does_not_fit_its_season_is_refused(
    database: Engine, setup: RoundSetup, match: str
) -> None:
    assert_refused(database, lambda: create_round(database, setup), match)


def test_r13_number_of_a_draft_round_is_refused(database: Engine) -> None:
    """A second tap of Save round sends the number again, and the screen shows the refusal."""
    setup = RoundSetup("s9b", 5, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[0].contests)
    create_round(database, setup)
    again = replace(setup, closes_at=LATE_UNTIL)
    assert_refused(
        database, lambda: create_round(database, again), "The season already has a round 5."
    )


def test_r13_round_of_a_season_not_stored_is_refused(database: Engine) -> None:
    setup = RoundSetup("nobody", 1, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[0].contests)
    assert_refused(
        database, lambda: create_round(database, setup), "Set up the season before its rounds."
    )


def everything_loaded(engine: Engine) -> dict[str, SeasonFacts]:
    return {season_id: load(engine, season_id) for season_id in ("s9b", "t3", "t3-open")}


CHANGES = [
    pytest.param(
        RoundSetup("s9b", 5, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[0].contests),
        RoundSetup(
            "s9b", 5, *on(BLUE), CLOSES, LATE_UNTIL, S9B.rounds[2].contests, late_until=LATE_UNTIL
        ),
        id="individual-tee-window-contests-late-until",
    ),
    pytest.param(
        RoundSetup(
            "t3", 6, *on(WHITE), OPENS, CLOSES, T3.rounds[0].contests, format=T3.rounds[0].format
        ),
        RoundSetup(
            "t3", 6, *on(WHITE), OPENS, CLOSES, T3.rounds[1].contests, format=T3.rounds[2].format
        ),
        id="team-format-and-contests",
    ),
]


@pytest.mark.parametrize(("created", "changed"), CHANGES)
def test_r14_change_round_replaces_a_draft(
    database: Engine, created: RoundSetup, changed: RoundSetup
) -> None:
    create_round(database, created)
    before = everything_loaded(database)
    change_round(database, changed)
    assert window(database, changed) == ("draft", changed.opens_at, changed.closes_at)
    open_round(database, changed.season_id, changed.number)
    facts = before[changed.season_id]
    expected = replace(facts, rounds=(*facts.rounds, opened(database, changed)))
    assert everything_loaded(database) == before | {changed.season_id: expected}


@pytest.mark.parametrize(
    ("season_id", "number"),
    [
        pytest.param("t3-open", 1, id="open"),
        pytest.param("t3", 1, id="closed"),
        pytest.param("t3", 9, id="no-round"),
    ],
)
def test_r14_r15_round_that_has_opened_does_not_change(
    database: Engine, season_id: str, number: int
) -> None:
    """A bestball round 1 changed to scramble would take team cards beside its players' cards."""
    setup = RoundSetup(
        season_id,
        number,
        *on(WHITE),
        OPENS,
        CLOSES,
        T3.rounds[2].contests,
        format=T3.rounds[2].format,
    )
    assert_refused(database, lambda: change_round(database, setup), "is not a draft")


MISFIT_CHANGES = [
    pytest.param(
        RoundSetup(
            "s9b",
            5,
            *on(S9B_TEE),
            OPENS,
            CLOSES,
            S9B.rounds[0].contests,
            format=T3.rounds[0].format,
        ),
        "an individual season's round has no format",
        id="r15-format-in-an-individual-season",
    ),
    pytest.param(
        RoundSetup(
            "t3", 6, *on(WHITE), OPENS, CLOSES, S9B.rounds[1].contests, format=T3.rounds[0].format
        ),
        "a team season's contests are field or allplay",
        id="r15-duel-in-a-team-season",
    ),
    pytest.param(
        RoundSetup("s9b", 5, "Nowhere", "White", OPENS, CLOSES, S9B.rounds[0].contests),
        "no tee White of Nowhere",
        id="a-tee-nobody-stored",
    ),
]


@pytest.mark.parametrize(("setup", "match"), MISFIT_CHANGES)
def test_r15_change_that_does_not_fit_its_season_is_refused(
    database: Engine, setup: RoundSetup, match: str
) -> None:
    create_round(
        database, RoundSetup("s9b", 5, *on(S9B_TEE), OPENS, CLOSES, S9B.rounds[0].contests)
    )
    create_round(
        database,
        RoundSetup(
            "t3", 6, *on(WHITE), OPENS, CLOSES, T3.rounds[0].contests, format=T3.rounds[0].format
        ),
    )
    assert_refused(database, lambda: change_round(database, setup), match)
