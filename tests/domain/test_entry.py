from dataclasses import replace
from datetime import datetime

import pytest

from fixtures.season import SEASON as S9B
from fixtures.team_season import PARS, t3_open
from fixtures.team_season import SEASON as T3
from league.domain.entry import (
    CardEntry,
    CardIn,
    card_entry,
    correction_entry,
    enter_card_entry,
)
from league.domain.facts import SeasonFacts

NOW = datetime(2026, 3, 2, 20, 0)
# The design's card: out 41, in 40.
DESIGN = (4, 5, 3, 5, 6, 5, 5, 4, 4, 5, 3, 4, 5, 4, 6, 5, 3, 5)


def test_section_7_entry_reads_the_round_its_tee_and_par() -> None:
    entry = card_entry(t3_open(), 1, "hal", NOW, ())
    assert isinstance(entry, CardEntry)
    assert (entry.number, entry.course, entry.tee_name, entry.pars, entry.par_total) == (
        1,
        "Trinity Forest Golf Club",
        "White",
        PARS,
        72,
    )
    assert entry.scores == ()


def test_section_7_check_the_card_adds_out_in_and_total() -> None:
    entry = card_entry(t3_open(), 1, "hal", NOW, DESIGN)
    assert isinstance(entry, CardEntry)
    assert (entry.scores, entry.out_total, entry.in_total, entry.total) == (DESIGN, 41, 40, 81)


def with_holes(changes: dict[int, int | None]) -> tuple[int | None, ...]:
    """The design's card with the given holes changed, None for one empty or not a number."""
    return tuple(changes.get(hole, score) for hole, score in enumerate(DESIGN, start=1))


def test_r13_holes_empty_or_outside_one_to_nineteen_are_in_error() -> None:
    entry = card_entry(t3_open(), 1, "hal", NOW, with_holes({3: None, 7: 0, 12: 20, 1: 1, 18: 19}))
    assert isinstance(entry, CardEntry)
    assert entry.error_holes == (3, 7, 12)


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        pytest.param({5: None}, "Looks like an error on hole 5.", id="one"),
        pytest.param({5: 20, 12: None}, "Looks like an error on holes 5 and 12.", id="two"),
        pytest.param(
            {5: 0, 9: None, 12: 20}, "Looks like an error on holes 5, 9 and 12.", id="three"
        ),
    ],
)
def test_section_7_the_warn_line_names_the_holes_in_error(
    changes: dict[int, int | None], text: str
) -> None:
    entry = card_entry(t3_open(), 1, "hal", NOW, with_holes(changes))
    assert isinstance(entry, CardEntry)
    assert entry.error_text == text


def test_section_7_a_card_is_ready_once_typed_with_no_hole_in_error() -> None:
    ready = [
        entry.ready
        for scores in ((), DESIGN, with_holes({5: None}))
        if isinstance(entry := card_entry(t3_open(), 1, "hal", NOW, scores), CardEntry)
    ]
    assert ready == [False, True, False]


def test_r15_a_shared_ball_round_takes_the_teams_card() -> None:
    """Round 3 is not the first open round, so an entry for the wrong round shows here."""
    entry = card_entry(t3_open(), 3, "cam", NOW, ())
    assert isinstance(entry, CardEntry)
    assert (entry.number, entry.tee_name) == (3, "Blue")


def test_r15_the_card_is_in_once_the_viewers_own_is() -> None:
    assert "gus" in t3_open().rounds[0].cards
    assert card_entry(t3_open(), 1, "gus", NOW, ()) == CardIn()


def test_r15_the_card_is_in_once_the_teams_team_card_is() -> None:
    """ann has no card of her own in a shared-ball round, so only red's team card says so."""
    round_3 = t3_open().rounds[2]
    assert ("ann" not in round_3.cards, "red" in round_3.team_cards) == (True, True)
    assert card_entry(t3_open(), 3, "ann", NOW, ()) == CardIn()


def test_r15_a_partners_card_alone_leaves_the_viewers_to_hand_in() -> None:
    round_1 = t3_open().rounds[0]
    assert ("gus" in round_1.cards, "hal" in round_1.cards) == (True, False)
    assert isinstance(card_entry(t3_open(), 1, "hal", NOW, ()), CardEntry)


def test_r15_the_card_is_in_on_a_closed_round_too() -> None:
    assert t3_open().rounds[1].closed_at is not None
    assert card_entry(t3_open(), 2, "hal", NOW, ()) == CardIn()


def test_r13_no_entry_for_a_closed_or_unknown_round() -> None:
    assert "hal" not in T3.rounds[0].cards
    assert card_entry(T3, 1, "hal", NOW, ()) is None
    assert card_entry(t3_open(), 6, "hal", NOW, ()) is None


def test_r13_no_entry_for_a_viewer_outside_the_season() -> None:
    assert card_entry(t3_open(), 1, "ivy", NOW, ()) is None


def test_section_7_no_entry_in_an_individual_season_until_s21() -> None:
    *played, round_4 = S9B.rounds
    cards = {player_id: card for player_id, card in round_4.cards.items() if player_id != "ann"}
    facts = replace(S9B, rounds=(*played, replace(round_4, cards=cards)))
    assert "ann" in facts.seed_index_tenths
    assert "ann" not in facts.rounds[3].cards
    assert card_entry(facts, 4, "ann", NOW, ()) is None
    assert "ann" in S9B.rounds[3].cards
    assert card_entry(S9B, 4, "ann", NOW, ()) is None


def test_r15_the_entry_names_the_viewer_or_in_a_shared_ball_round_their_team() -> None:
    own = card_entry(t3_open(), 1, "hal", NOW, ())
    shared = card_entry(t3_open(), 3, "cam", NOW, ())
    assert isinstance(own, CardEntry)
    assert isinstance(shared, CardEntry)
    assert (own.holder, shared.holder) == ("hal", "blue")


def test_r13_a_correction_opens_filled_with_the_cards_scores() -> None:
    cam = t3_open().rounds[0].cards["cam"]
    entry = correction_entry(t3_open(), 1, "r1-cam", ())
    assert entry is not None
    assert (entry.holder, entry.course, entry.tee_name, entry.par_total) == (
        "cam",
        "Trinity Forest Golf Club",
        "White",
        72,
    )
    assert (entry.scores, entry.total, entry.ready) == (cam.scores, 76, True)


def test_r13_scores_typed_into_a_correction_replace_the_cards() -> None:
    entry = correction_entry(t3_open(), 1, "r1-cam", with_holes({5: None}))
    assert entry is not None
    assert (entry.scores, entry.error_holes) == (with_holes({5: None}), (5,))


def test_r15_a_team_cards_correction_names_the_team_and_reads_its_rounds_tee() -> None:
    """red's is not the first team card of round 3, and round 3 is on Blue, not round 1's White."""
    entry = correction_entry(t3_open(), 3, "r3-red", ())
    assert entry is not None
    assert (entry.holder, entry.tee_name) == ("red", "Blue")


@pytest.mark.parametrize(
    ("number", "card_id"),
    [
        pytest.param(3, "r1-cam", id="another-rounds-card"),
        pytest.param(1, "r1-nobody", id="unknown-id"),
        pytest.param(99, "r1-cam", id="no-round"),
    ],
)
def test_r13_no_correction_for_a_card_no_row_of_the_round_holds(number: int, card_id: str) -> None:
    assert correction_entry(t3_open(), number, card_id, ()) is None


def test_r13_entering_hals_card_reads_hal_and_whites_tee() -> None:
    entry = enter_card_entry(t3_open(), 1, "hal", ())
    assert entry is not None
    assert (entry.holder, entry.course, entry.tee_name, entry.par_total) == (
        "hal",
        "Trinity Forest Golf Club",
        "White",
        72,
    )
    assert (entry.scores, entry.ready) == ((), False)


def test_r13_scores_typed_into_an_entry_show_their_holes_in_error() -> None:
    entry = enter_card_entry(t3_open(), 1, "hal", with_holes({5: None}))
    assert entry is not None
    assert (entry.scores, entry.error_holes) == (with_holes({5: None}), (5,))


def test_r15_entering_blues_team_card_reads_blue_and_its_rounds_tee() -> None:
    entry = enter_card_entry(t3_open(), 3, "blue", ())
    assert entry is not None
    assert (entry.holder, entry.tee_name) == ("blue", "Blue")


@pytest.mark.parametrize(
    ("facts", "number", "holder"),
    [
        pytest.param(t3_open(), 1, "cam", id="row-with-a-card"),
        pytest.param(t3_open(), 1, "blue", id="team-in-an-own-ball-round"),
        pytest.param(t3_open(), 3, "cam", id="player-in-a-shared-ball-round"),
        pytest.param(t3_open(), 1, "nobody", id="unknown-holder"),
        pytest.param(t3_open(), 99, "hal", id="no-round"),
        pytest.param(T3, 1, "hal", id="closed-round"),
        pytest.param(S9B, 1, "ann", id="individual-season"),
    ],
)
def test_r13_no_entry_but_for_an_open_rounds_row_without_a_card(
    facts: SeasonFacts, number: int, holder: str
) -> None:
    assert enter_card_entry(facts, number, holder, ()) is None
