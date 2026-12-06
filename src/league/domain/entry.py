"""One round's card entry for one viewer (SPEC section 7): its tee, the scores typed, and the
holes whose score Card would refuse. Also the admin's correction of a counted card or team card
on a round's Cards card, which opens the same screen filled with the card's scores, and the
admin's entry of a card on an open round's row that has none, which opens it empty (R13, R15).

It calls access.py and round_cards.py, reads R13's bound from facts.py and holds no rule of its
own. Card still checks the card that is handed in, so the screen only says which holes it would
refuse.
"""

from dataclasses import dataclass
from datetime import datetime

from league.domain.access import accepts_card, holds_card, takes_team_card
from league.domain.facts import MAX_SCORE, MIN_SCORE, SeasonFacts
from league.domain.round_cards import card_row, round_cards

_OUT = 9


@dataclass(frozen=True)
class CardEntry:
    """Check the card for one viewer: the round's number, whose card it is, its tee, and the
    scores typed so far.

    `holder` is the viewer, or in a shared-ball round their team (R15), which the admin's screen
    names. `scores` is empty until the player first checks the card. A score is None where the
    hole was left empty or holds no whole number.
    """

    number: int
    holder: str
    course: str
    tee_name: str
    pars: tuple[int, ...]
    par_total: int
    scores: tuple[int | None, ...]

    @property
    def out_total(self) -> int:
        return sum(score for score in self.scores[:_OUT] if score is not None)

    @property
    def in_total(self) -> int:
        return sum(score for score in self.scores[_OUT:] if score is not None)

    @property
    def total(self) -> int:
        return sum(score for score in self.scores if score is not None)

    @property
    def error_holes(self) -> tuple[int, ...]:
        """The holes, in hole order, whose score is missing or outside R13's bound."""
        return tuple(
            hole
            for hole, score in enumerate(self.scores, start=1)
            if score is None or score < MIN_SCORE or score > MAX_SCORE
        )

    @property
    def ready(self) -> bool:
        """Typed with no hole in error, so its totals show and it may be submitted."""
        return bool(self.scores) and not self.error_holes

    @property
    def error_text(self) -> str:
        """The warn line, as "Looks like an error on holes 5, 9 and 12."."""
        *rest, last = (str(hole) for hole in self.error_holes)
        holes = f"holes {', '.join(rest)} and {last}" if rest else f"hole {last}"
        return f"Looks like an error on {holes}."


@dataclass(frozen=True)
class CardIn:
    """The viewer's card, or in a shared-ball round their team's team card, is already in.

    The screen then opens the round page, which shows the round's result (R12).
    """


def card_entry(
    facts: SeasonFacts, number: int, viewer_id: str, now: datetime, scores: tuple[int | None, ...]
) -> CardEntry | CardIn | None:
    """The entry for the season's round of that number, while it takes the viewer's card now.

    CardIn once the card the viewer hands in is in, open round or closed (R15). None for a round
    that does not take it otherwise (R13) or does not exist, and in an individual season, whose
    screens are S21's.
    """
    round_ = facts.round(number)
    if facts.mode != "team" or round_ is None:
        return None
    if holds_card(viewer_id, round_, facts.teams):
        return CardIn()
    if not accepts_card(viewer_id, round_, facts, now):
        return None
    holder = facts.teams[viewer_id] if takes_team_card(round_) else viewer_id
    tee = round_.tee
    return CardEntry(number, holder, tee.course, tee.name, tee.pars, tee.par_total, scores)


def correction_entry(
    facts: SeasonFacts, number: int, card_id: str, scores: tuple[int | None, ...]
) -> CardEntry | None:
    """The admin's entry for the counted card or team card of that id on the round's Cards card,
    with the scores typed, or the card's own before the first check (R13).

    None when no row of that round holds the card: a card of another round, a voided card, an
    unknown id or round, and an individual season, whose card list is S21's.
    """
    row = card_row(round_cards(facts, number), card_id)
    round_ = facts.round(number)
    if row is None or row.card is None or round_ is None:
        return None
    tee = round_.tee
    typed = scores or row.card.scores
    return CardEntry(number, row.holder, tee.course, tee.name, tee.pars, tee.par_total, typed)


def enter_card_entry(
    facts: SeasonFacts, number: int, holder: str, scores: tuple[int | None, ...]
) -> CardEntry | None:
    """The admin's entry for the holder's row of the season's open round of that number while
    the row has no counted card or team card, with the scores typed, none before the first check
    (R13, R15).

    None when the round is closed, a draft or not in the facts, when no row of it is the
    holder's, such as a team in an own-ball round or a player in a shared-ball one, when the row
    has a card, and in an individual season, whose card list is S21's. A closed round takes no
    card from the admin (the owner, at S17e2's plan).
    """
    round_ = facts.round(number)
    row = next((row for row in round_cards(facts, number) if row.holder == holder), None)
    if round_ is None or round_.closed_at is not None or row is None or row.card is not None:
        return None
    tee = round_.tee
    return CardEntry(number, holder, tee.course, tee.name, tee.pars, tee.par_total, scores)
