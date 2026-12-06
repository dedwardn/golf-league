"""Add a team: a team of two joining the stored team season, each player seeded from a Golfbox
handicap as at creation (decision 1, SPEC section 7).

On its own since admin_season.py was near 300 lines (the architect, at S17c3's plan). Routes are
added by name, as in app.py, because vulture reads a decorated route as unused.
"""

from collections.abc import Mapping
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from league.domain.access import seed_index_locked
from league.domain.facts import SeasonFacts
from league.services.setup import add_season_team, link_tokens, stored_season
from league.web.admin import admin_refused, is_admin
from league.web.admin_season import seed_typed, team_typed, to_season_setup
from league.web.shared import typed_fields

_FIELDS = ("team", "first", "first_golfbox", "second", "second_golfbox")


async def _team_form(request: Request) -> dict[str, str]:
    return typed_fields(await request.form(), _FIELDS)


def _team_season(request: Request) -> SeasonFacts | None:
    """The stored season, while it is a team season, which decision 1 seeds. Otherwise there is
    no team to add, and Season setup opens."""
    facts = stored_season(request.app.state.engine, request.app.state.season_id)
    return facts if facts is not None and facts.mode == "team" else None


def _team_screen(
    request: Request,
    facts: SeasonFacts,
    roster: Mapping[str, str],
    typed: Mapping[str, str],
    error: str | None,
) -> Response:
    """The form with every stored player outside the season in id order, as its selects list."""
    outside = [p for p in roster if p not in facts.seed_index_tenths]
    context = {
        "season": request.app.state.season_id,
        "outside": outside,
        "fixed": seed_index_locked(facts),
        "typed": typed,
        "error": error,
    }
    code = status.HTTP_200_OK if error is None else status.HTTP_400_BAD_REQUEST
    return request.app.state.templates.TemplateResponse(
        request, "admin-team.html", context, status_code=code
    )


def _team_page(request: Request) -> Response:
    if not is_admin(request):
        return admin_refused(request)
    facts = _team_season(request)
    if facts is None:
        return to_season_setup()
    roster = link_tokens(request.app.state.engine)
    return _team_screen(request, facts, roster, dict.fromkeys(_FIELDS, ""), None)


def _save_team(request: Request, typed: Annotated[dict[str, str], Depends(_team_form)]) -> Response:
    """Store the team through add_season_team and open Season setup, or show the form as typed
    with the refusal. The season and the roster are read before the write, as for a write whose
    screen shows its own errors."""
    if not is_admin(request):
        return admin_refused(request)
    facts = _team_season(request)
    if facts is None:
        return to_season_setup()
    engine, season_id = request.app.state.engine, request.app.state.season_id
    roster = link_tokens(engine)
    try:
        # Before the seeds, so the same player twice is refused rather than merged into one key.
        team_id = team_typed(typed["team"], typed["first"], typed["second"])
        seeds = {
            typed["first"]: seed_typed(typed["first_golfbox"]),
            typed["second"]: seed_typed(typed["second_golfbox"]),
        }
        add_season_team(engine, season_id, team_id, seeds)
    except ValueError as error:
        return _team_screen(request, facts, roster, typed, str(error))
    return to_season_setup()


def team_router() -> APIRouter:
    """Add a team's routes, each behind the admin cookie."""
    router = APIRouter()
    router.add_api_route("/admin/season/team", _team_page)
    router.add_api_route("/admin/season/team", _save_team, methods=["POST"])
    return router
