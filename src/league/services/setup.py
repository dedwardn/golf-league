"""What the admin sets up before play: players, tees and a season. Its rounds are
round_setup.py's.

A new fact arrives as the domain dataclass it becomes, or is built into one before anything is
saved, so the domain's checks refuse it with ValueError and nothing is stored.
"""

import secrets
from collections.abc import Mapping
from dataclasses import replace

from sqlalchemy import Engine

from league.domain.access import seed_index_locked, tee_locked
from league.domain.facts import BaySetting, SeasonFacts
from league.domain.teams import team_members
from league.domain.tees import Tee
from league.store.load import (
    load_link_tokens,
    load_rounds_on_tee,
    load_season_facts,
    load_season_ids,
    load_tee,
    load_tees,
)
from league.store.save import (
    save_player,
    save_season,
    save_season_team,
    save_seeded_player,
    save_tee,
    update_bay_settings,
    update_link_token,
    update_seed_index,
    update_tee,
)


def _new_link_token() -> str:
    return secrets.token_urlsafe(16)


def create_player(engine: Engine, player_id: str) -> str:
    """Store the player with a fresh link token, and return the token for the admin to send, or
    raise ValueError for an empty id or one already stored.

    The id is the name the admin types, and the name the screens show. The key would refuse a
    stored id too, but with the database's error, which no screen can show.
    """
    if not player_id:
        raise ValueError("a player has a name")
    link_token = _new_link_token()
    with engine.begin() as connection:
        if player_id in load_link_tokens(connection):
            raise ValueError(f"player {player_id} is already stored")
        save_player(connection, player_id, link_token)
    return link_token


def link_tokens(engine: Engine) -> dict[str, str]:
    """Every stored player's link token by player id, in id order."""
    with engine.connect() as connection:
        return load_link_tokens(connection)


def replace_link_token(engine: Engine, player_id: str) -> str:
    """Give the player a fresh link token and return it. The old one finds nobody from now on.

    ValueError for a player who does not exist, rather than a token that finds nobody.
    """
    link_token = _new_link_token()
    with engine.begin() as connection:
        if not update_link_token(connection, player_id, link_token):
            raise ValueError(f"no player {player_id}")
    return link_token


def create_tee(engine: Engine, tee: Tee) -> None:
    """Store the tee, or raise ValueError when a tee of its course and name is stored.

    The key would refuse it too, but with the database's error, which no screen can show.
    """
    with engine.begin() as connection:
        if load_tee(connection, tee.course, tee.name) is not None:
            raise ValueError(f"tee {tee.name} of {tee.course} is already stored")
        save_tee(connection, tee)


def stored_tee(engine: Engine, course: str, tee_name: str) -> Tee | None:
    """The stored tee of that course and tee name, or None."""
    with engine.connect() as connection:
        return load_tee(connection, course, tee_name)


def stored_tees(engine: Engine) -> tuple[Tee, ...]:
    """Every stored tee, in order of course and then tee name."""
    with engine.connect() as connection:
        return load_tees(connection)


def change_tee(engine: Engine, tee: Tee) -> None:
    """Replace the numbers of the tee of that course and name, or raise ValueError for a tee nobody
    stored, or once a card or team card is on it (R14).

    Old rounds keep the numbers they were scored with, so a tee that is wrong by then is a new tee,
    under a tee name of its own.
    """
    with engine.begin() as connection:
        if load_tee(connection, tee.course, tee.name) is None:
            raise ValueError(f"no tee {tee.name} of {tee.course}")
        if tee_locked(load_rounds_on_tee(connection, tee.course, tee.name)):
            raise ValueError(f"tee {tee.name} of {tee.course} has a card on it")
        update_tee(connection, tee)


def create_season(engine: Engine, season_id: str, facts: SeasonFacts) -> None:
    """Store the season's mode, rules, bay settings, seeded players and season teams in one
    transaction, or raise ValueError when a season of that id is stored.

    The key would refuse a stored id too, but with the database's error, which no screen can
    show. `facts.rounds` is not read: each round is created on its own, with create_round.
    SeasonFacts checks R15's teams on construction, but not that a team's players are seeded, and
    a team is written onto its players' seeded rows, so an unseeded one would be dropped without
    a word: the first of them is refused with "{player} is not in the season." A team season
    without a team is refused (SPEC section 7), since a season's rules are fixed once it is
    stored and a Save season tapped before any team is typed would fix them for good.
    """
    if facts.mode == "team" and not facts.teams:
        raise ValueError("A season has at least one team.")
    unseeded = sorted(set(facts.teams) - set(facts.seed_index_tenths))
    if unseeded:
        raise ValueError(f"{unseeded[0]} is not in the season.")
    with engine.begin() as connection:
        if season_id in load_season_ids(connection):
            raise ValueError(f"season {season_id} is already stored")
        save_season(connection, season_id, facts)
        for player_id, seed_index_tenths in facts.seed_index_tenths.items():
            provisional = player_id in facts.provisional
            save_seeded_player(connection, season_id, player_id, seed_index_tenths, provisional)
        for team_id, player_ids in team_members(facts.teams).items():
            save_season_team(connection, season_id, team_id, player_ids)


def stored_season(engine: Engine, season_id: str) -> SeasonFacts | None:
    """The stored season of that id, or None."""
    with engine.connect() as connection:
        if season_id not in load_season_ids(connection):
            return None
        return load_season_facts(connection, season_id)


def correct_seed_index(
    engine: Engine, season_id: str, player_id: str, seed_index_tenths: int
) -> None:
    """Replace the player's seed index, or raise ValueError once R15 locks it, or for a seed index
    R15 does not allow.

    ValueError too for a player not seeded in the season: a correction that quietly changed
    nothing would leave a wrong seed under every card of the season.
    """
    with engine.begin() as connection:
        facts = load_season_facts(connection, season_id)
        if seed_index_locked(facts):
            raise ValueError("League indexes are fixed once a round is closed.")
        if not update_seed_index(connection, season_id, player_id, seed_index_tenths):
            raise ValueError(f"player {player_id} has no seed index in season {season_id}")
        # Built for its checks only, which refuse a seed index R15 does not allow. The raise rolls
        # the update back.
        replace(facts, seed_index_tenths={**facts.seed_index_tenths, player_id: seed_index_tenths})


def add_season_team(
    engine: Engine, season_id: str, team_id: str, seed_index_tenths: Mapping[str, int]
) -> None:
    """Seed the team's players, the keys of `seed_index_tenths`, and store the team of them, in
    one transaction (R15), or raise ValueError and store nothing.

    A team may join at any time: it has no score in a round closed before it joined, so that
    round's awards stay as they were (R9, R17). A team id the season has and a seeded player are
    refused in words of their own: SeasonFacts would read the first as a team of four, and would
    take the second re-teamed, leaving the database's key to refuse their second seed row.
    """
    with engine.begin() as connection:
        facts = load_season_facts(connection, season_id)
        if team_id in facts.teams.values():
            raise ValueError(f"{team_id} is already a team.")
        seeded = sorted(set(seed_index_tenths) & set(facts.seed_index_tenths))
        if seeded:
            raise ValueError(f"{seeded[0]} is already in the season.")
        # Built for its checks only, which refuse what R15 does not allow, before any write.
        replace(
            facts,
            seed_index_tenths={**facts.seed_index_tenths, **seed_index_tenths},
            teams={**facts.teams, **dict.fromkeys(seed_index_tenths, team_id)},
        )
        for player_id, tenths in seed_index_tenths.items():
            save_seeded_player(connection, season_id, player_id, tenths, provisional=False)
        save_season_team(connection, season_id, team_id, tuple(seed_index_tenths))


def change_bay_settings(
    engine: Engine, season_id: str, bay_settings: tuple[BaySetting, ...]
) -> None:
    """Replace the season's bay settings, at any time, since no rule reads them (D18)."""
    with engine.begin() as connection:
        update_bay_settings(connection, season_id, bay_settings)
