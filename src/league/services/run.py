"""What the admin does to run a round: open it, close it, undo a close (R13, R14), and put it
right with a manual award (R9) or a corrected or voided card (R13), which the round's Cards card
names by its id, and enter a card on an open round's row that has none (R13, R15).

`now` is passed in, in naive UTC, so a test sets the time a round closes.
"""

from dataclasses import replace
from datetime import datetime
from uuid import uuid4

from sqlalchemy import Engine

from league.domain.access import may_reopen, pairings_published, takes_team_card
from league.domain.entry import CardEntry, correction_entry, enter_card_entry
from league.domain.facts import Card, ManualAward, SeasonFacts
from league.domain.round_cards import RoundCard, round_cards
from league.store.load import load_round, load_season_facts
from league.store.save import (
    save_card,
    save_manual_award,
    save_team_card,
    update_card_scores,
    update_card_voided,
    update_round_state,
)


def open_round(engine: Engine, season_id: str, number: int) -> None:
    """Open a draft round, or raise ValueError (R13, R14).

    A round with a duel contest opens only once that contest's pairings are published. Its config
    is locked from now on.
    """
    with engine.begin() as connection:
        draft = load_round(connection, season_id, number, "draft")
        if draft is None:
            raise ValueError(f"round {number} of season {season_id} is not a draft")
        if not pairings_published(draft):
            raise ValueError(f"round {number} of season {season_id} has unpublished pairings")
        update_round_state(connection, season_id, number, "open", None)


def close_round(engine: Engine, season_id: str, number: int, now: datetime) -> None:
    """Close an open round, recording now as its closed_at, or raise ValueError (R13)."""
    with engine.begin() as connection:
        if load_round(connection, season_id, number, "open") is None:
            raise ValueError(f"round {number} of season {season_id} is not open")
        update_round_state(connection, season_id, number, "closed", now)


def reopen_round(engine: Engine, season_id: str, number: int) -> None:
    """Undo a close, clearing closed_at, or raise ValueError (R13).

    Only a closed round with no late card or team card reopens, so no card changes standing.
    It is open again, not draft, so its config stays locked (R14).
    """
    with engine.begin() as connection:
        round_ = load_round(connection, season_id, number, "closed")
        if round_ is None or not may_reopen(round_):
            raise ValueError(f"round {number} of season {season_id} does not reopen")
        update_round_state(connection, season_id, number, "open", None)


def add_manual_award(engine: Engine, season_id: str, round_number: int, award: ManualAward) -> None:
    """Add the award after the round's earlier ones, or raise ValueError (R9).

    Only an open or closed round takes one: a draft is not in the season's facts, so it refuses
    the award as a round that does not exist does.
    """
    with engine.begin() as connection:
        facts = load_season_facts(connection, season_id)
        if facts.round(round_number) is None:
            raise ValueError(f"season {season_id} has no open or closed round {round_number}")
        rounds = tuple(
            replace(round_, manual=(*round_.manual, award))
            if round_.number == round_number
            else round_
            for round_ in facts.rounds
        )
        # Built for its checks only, which refuse an award naming no competitor of the season.
        replace(facts, rounds=rounds)
        save_manual_award(connection, season_id, round_number, award)


def _counted_card(facts: SeasonFacts, card_id: str) -> Card:
    """The card or team card of that id, or ValueError. A voided card is not in the facts."""
    for round_ in facts.rounds:
        for card in (*round_.cards.values(), *round_.team_cards.values()):
            if card.card_id == card_id:
                return card
    raise ValueError(f"the season has no counted card {card_id}")


def correct_card(engine: Engine, season_id: str, card_id: str, scores: tuple[int, ...]) -> None:
    """Replace a counted card's hole scores, or raise ValueError (R13).

    It stays the same player's or team's card with the same submitted_at, so a correction never
    gives a shared-ball round a card of a player's own (R15), and an on-time card stays on time.
    """
    with engine.begin() as connection:
        card = _counted_card(load_season_facts(connection, season_id), card_id)
        update_card_scores(connection, season_id, replace(card, scores=scores))


def correction_view(
    engine: Engine, season_id: str, number: int, card_id: str, scores: tuple[int | None, ...]
) -> CardEntry | None:
    """Check the card for the counted card or team card of that id in the season's round of
    that number, with the scores typed or else its own, or None when no row of the round holds
    it (R13). A voided card is not in the facts, so it has none."""
    with engine.connect() as connection:
        return correction_entry(load_season_facts(connection, season_id), number, card_id, scores)


def enter_card_view(
    engine: Engine, season_id: str, number: int, holder: str, scores: tuple[int | None, ...]
) -> CardEntry | None:
    """Check the card for the holder's row of the season's open round of that number while it
    has no card, with the scores typed, or None when the row takes no card (R13, R15)."""
    with engine.connect() as connection:
        return enter_card_entry(load_season_facts(connection, season_id), number, holder, scores)


def enter_card(engine: Engine, season_id: str, entry: CardEntry, now: datetime) -> None:
    """Store the checked entry's scores as its holder's card, entered now, or raise ValueError
    when the row no longer takes one (R13, R15).

    The holder's own card in an own-ball round and the team's team card in a shared-ball one,
    with submitted_at now, so it is on time. The row is asked again in this transaction, so a
    second post, a card that came in meanwhile or a close stores nothing. The id only has to be
    unique in the season, as submit_card makes it. A hole with no score leaves the card short,
    so Card refuses it.
    """
    scores = tuple(score for score in entry.scores if score is not None)
    card = Card(uuid4().hex, now, scores)
    with engine.begin() as connection:
        facts = load_season_facts(connection, season_id)
        round_ = facts.round(entry.number)
        if round_ is None or enter_card_entry(facts, entry.number, entry.holder, ()) is None:
            raise ValueError(f"round {entry.number} does not take a card for {entry.holder}")
        if takes_team_card(round_):
            save_team_card(connection, season_id, round_.number, entry.holder, card)
        else:
            save_card(connection, season_id, round_.number, entry.holder, card)


def void_card(engine: Engine, season_id: str, card_id: str) -> None:
    """Void a counted card, or raise ValueError (R13).

    Its holder may then hand in a new one, if the round still takes cards.
    """
    with engine.begin() as connection:
        _counted_card(load_season_facts(connection, season_id), card_id)
        update_card_voided(connection, season_id, card_id)


def round_cards_view(engine: Engine, season_id: str, number: int) -> tuple[RoundCard, ...]:
    """The season's round of that number as its Cards card lists it, each counted card or team
    card with its id, which correct_card and void_card take. A draft is not in the season's
    facts, so it lists none."""
    with engine.connect() as connection:
        return round_cards(load_season_facts(connection, season_id), number)
