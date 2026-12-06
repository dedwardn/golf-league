"""What the admin sets up for a round before play: a round on a stored tee created as a draft
with its window, changed while it is a draft, and every round of the season with its state.

Moved out of setup.py, which had reached 300 lines, ahead of S17c3 (the owner, at S17c3's build).
A new round arrives as a RoundSetup and is built into RoundFacts before anything is saved, so
the domain's checks refuse it with ValueError and nothing is stored.
"""

from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import Connection, Engine

from league.domain.configs import ContestConfig, FormatConfig
from league.domain.facts import RoundFacts, StoredRound
from league.store.load import (
    load_round,
    load_season_facts,
    load_season_ids,
    load_stored_rounds,
    load_tee,
)
from league.store.save import save_round, save_window, update_round


@dataclass(frozen=True)
class RoundSetup:
    """A round as the admin sets it up or changes it while it is a draft, on the tee that `course`
    and `tee_name` identify.

    The window is informational: what counts is the round's state and closed_at. `format` is
    a team season's (R17) and `late_until` an individual season's (SPEC decision 4).
    """

    season_id: str
    number: int
    course: str
    tee_name: str
    opens_at: datetime
    closes_at: datetime
    contests: tuple[ContestConfig, ...]
    format: FormatConfig | None = None
    late_until: datetime | None = None


def _check_mode(setup: RoundSetup, mode: str) -> None:
    """A round holds only what R15 reads in its season's mode."""
    # SPEC decision 4: a team season has no late window, since a missed round is the one dropped.
    if mode == "team" and setup.late_until is not None:
        raise ValueError("a team season's round takes no late cards")
    # SPEC's glossary gives a format to a team season only, and D16 rules out team cards
    # in an individual season, which takes_team_card would otherwise read from a format.
    if mode == "individual" and setup.format is not None:
        raise ValueError("an individual season's round has no format")


def _checked_round(connection: Connection, setup: RoundSetup) -> RoundFacts:
    """The round the setup describes, or ValueError when nobody stored its tee or it does not fit
    its season.

    The round is checked inside its season, as it will be once it opens, so SeasonFacts refuses
    a team round without a format or with a contest other than field or allplay, and a
    reference round that is not an open or closed round on its tee. Its pairings are not read by
    any of these checks.
    """
    facts = load_season_facts(connection, setup.season_id)
    _check_mode(setup, facts.mode)
    tee = load_tee(connection, setup.course, setup.tee_name)
    if tee is None:
        raise ValueError(f"no tee {setup.tee_name} of {setup.course}")
    round_ = RoundFacts(
        number=setup.number,
        tee=tee,
        contests=setup.contests,
        cards={},
        pairings={},
        manual=(),
        closed_at=None,
        format=setup.format,
        late_until=setup.late_until,
    )
    # Built for its checks only, which refuse a round that does not fit its season.
    replace(facts, rounds=(*facts.rounds, round_))
    return round_


def create_round(engine: Engine, setup: RoundSetup) -> None:
    """Store the round as a draft with its window, or raise ValueError when its season is not
    stored, a round of the season, drafts included, has its number, or it does not fit.

    It has no pairings until they are published (S21). The number is checked here rather than
    left to the database's key, so a second tap of Save round shows a refusal the admin reads.
    """
    with engine.begin() as connection:
        if setup.season_id not in load_season_ids(connection):
            raise ValueError("Set up the season before its rounds.")
        numbers = {
            stored.round.number for stored in load_stored_rounds(connection, setup.season_id)
        }
        if setup.number in numbers:
            raise ValueError(f"The season already has a round {setup.number}.")
        round_ = _checked_round(connection, setup)
        save_round(connection, setup.season_id, round_, "draft")
        save_window(connection, setup.season_id, setup.number, setup.opens_at, setup.closes_at)


def change_round(engine: Engine, setup: RoundSetup) -> None:
    """Replace a draft round's tee, window, contests, format and late_until, or raise ValueError.

    Once the round opens its config is locked, and stays locked when it reopens (R14). That also
    keeps a round's format, and so the kind of card it takes, from changing under its cards
    (R15). Its pairings are left as they are, since they are published on their own (S21).
    """
    with engine.begin() as connection:
        if load_round(connection, setup.season_id, setup.number, "draft") is None:
            raise ValueError(f"round {setup.number} of season {setup.season_id} is not a draft")
        round_ = _checked_round(connection, setup)
        update_round(connection, setup.season_id, round_)
        save_window(connection, setup.season_id, setup.number, setup.opens_at, setup.closes_at)


def stored_rounds(engine: Engine, season_id: str) -> tuple[StoredRound, ...]:
    """Every round of the season, drafts included, in number order, with its state and window."""
    with engine.connect() as connection:
        return load_stored_rounds(connection, season_id)
