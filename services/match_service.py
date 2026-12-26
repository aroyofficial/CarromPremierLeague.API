from typing import List
from schemas.match_schema import (
    MatchCreateRequest,
    MatchLineupRequest,
    MatchLineupResponse,
    MatchLineupTeamResponse,
    MatchSurrenderRequest,
    MatchUpdateRequest,
    MatchResponse,
    MatchOrderResponse,
    MatchStatsUpsertRequest,
    MatchStatResponse
)
from repositories.match_repository import MatchRepository
from fastapi import HTTPException
from enums.match_status import MatchStatus
from enums.match_category import MatchCategory
from enums.match_outcome import MatchOutcome
from repositories.settings_repository import SettingsRepository
from services.match_rules import (
    COINS_PER_COLOR,
    coin_line_totals,
    colour_scores,
    is_knockout,
    validate_lifecycle_update,
)


class MatchService:

    def __init__(self, repository: MatchRepository):
        self.repository = repository

    def _validate_season_teams(self, season_id: int, team_ids: list[int]) -> None:
        check = getattr(self.repository, "is_team_in_season", None)
        if not callable(check):
            return
        for team_id in team_ids:
            if team_id is not None and not check(season_id, team_id):
                raise HTTPException(
                    status_code=400,
                    detail="Both teams must be associated with this season.",
                )

    def create(self, request: MatchCreateRequest) -> MatchResponse:
        if request.status != MatchStatus.Scheduled:
            raise HTTPException(status_code=400, detail="New matches must be scheduled before they can start.")
        if request.category == MatchCategory.GoldenStrike:
            raise HTTPException(status_code=400, detail="A Golden Strike match is created automatically for a tied league qualification place. A tied knockout match goes to its Golden Strike inside the same match.")
        if request.duration is not None or request.extra is not None or request.golden_strike:
            raise HTTPException(
                status_code=400,
                detail="Match timing and Golden Strike are set by the match lifecycle, not when scheduling.",
            )
        if request.outcome != MatchOutcome.NotDecided or request.net_points is not None:
            raise HTTPException(status_code=400, detail="A newly scheduled match cannot include a result.")
        self._validate_season_teams(request.season_id, [request.team1, request.team2])
        return self.repository.create(request)

    def get_by_id(self, match_id: int) -> MatchResponse:
        match = self.repository.get_by_id(match_id)
        if not match:
            raise HTTPException(status_code=404, detail="Match not found")
        return match

    def get_all(self, season_id: int = None) -> List[MatchResponse]:
        return self.repository.get_all(season_id=season_id)

    PLAYERS_PER_MATCH = 2

    def _roster_by_team(self, match_id: int) -> dict:
        roster: dict[int, set] = {}
        for row in self.repository.get_match_roster_players(match_id):
            roster.setdefault(int(row["TeamId"]), set()).add(int(row["PlayerId"]))
        return roster

    def _lineup_by_team(self, match) -> dict:
        lineup: dict[int, list] = {team_id: [] for team_id in (match.team1, match.team2) if team_id}
        for row in self.repository.get_lineup(match.id):
            team_id = int(row["TeamId"])
            if team_id in lineup:
                lineup[team_id].append(int(row["PlayerId"]))
        return lineup

    def get_lineup(self, match_id: int) -> MatchLineupResponse:
        match = self.get_by_id(match_id)
        lineup = self._lineup_by_team(match)
        return MatchLineupResponse(
            match_id=match.id,
            teams=[
                MatchLineupTeamResponse(team_id=team_id, player_ids=sorted(player_ids))
                for team_id, player_ids in lineup.items()
            ],
        )

    def save_lineup(self, match_id: int, request: MatchLineupRequest) -> MatchLineupResponse:
        match = self.get_by_id(match_id)
        if match.status != MatchStatus.Scheduled.value:
            raise HTTPException(
                status_code=400,
                detail="The playing players can be confirmed only before the match starts.",
            )
        if not match.team1 or not match.team2:
            raise HTTPException(status_code=400, detail="Both teams must be assigned before confirming who plays.")

        roster = self._roster_by_team(match_id)
        selections: dict[int, list] = {}
        for team in request.teams:
            if team.team_id not in (match.team1, match.team2):
                raise HTTPException(status_code=400, detail="A lineup team must be one of the two teams in the match.")
            if team.team_id in selections:
                raise HTTPException(status_code=400, detail="Each team can be confirmed only once.")
            selections[team.team_id] = list(team.player_ids)

        for team_id in (match.team1, match.team2):
            player_ids = selections.get(team_id)
            if player_ids is None:
                raise HTTPException(status_code=400, detail="Confirm the two players for both teams.")
            if len(player_ids) != self.PLAYERS_PER_MATCH or len(set(player_ids)) != self.PLAYERS_PER_MATCH:
                raise HTTPException(status_code=400, detail="Exactly two players must be confirmed for each team.")
            if not set(player_ids) <= roster.get(team_id, set()):
                raise HTTPException(
                    status_code=400,
                    detail="A confirmed player must be on that team's roster for this season.",
                )

        self.repository.replace_lineup(match_id, selections)
        return self.get_lineup(match_id)

    def _validate_start_lineup(self, match) -> None:
        """A team carrying more than two players needs its playing two confirmed
        before the match can start; a team of exactly two fields those two."""
        roster = self._roster_by_team(match.id)
        lineup = self._lineup_by_team(match)
        for team_id in (match.team1, match.team2):
            players = roster.get(team_id, set())
            if len(players) < self.PLAYERS_PER_MATCH:
                raise HTTPException(
                    status_code=400,
                    detail="Each team needs at least two rostered players before a match can start.",
                )
            if len(players) == self.PLAYERS_PER_MATCH:
                continue
            chosen = lineup.get(team_id, [])
            if len(chosen) != self.PLAYERS_PER_MATCH or not set(chosen) <= players:
                raise HTTPException(
                    status_code=400,
                    detail="Confirm which two players are playing for each team with more than two players before starting the match.",
                )

    def update(self, match_id: int, request: MatchUpdateRequest) -> MatchResponse:
        match = self.get_by_id(match_id)
        update_data = request.model_dump(exclude_unset=True)
        changed_teams = [
            update_data[key]
            for key in ("team1", "team2")
            if key in update_data and update_data[key] is not None
        ]
        if changed_teams:
            self._validate_season_teams(match.season_id, changed_teams)
        if (
            match.status == MatchStatus.Scheduled.value
            and update_data.get("status") == MatchStatus.InProgress.value
            and match.team1
            and match.team2
            # A Golden Strike match has no scorecard players to confirm.
            and match.category != MatchCategory.GoldenStrike.value
        ):
            self._validate_start_lineup(match)
        completing = update_data.get("status", match.status) == MatchStatus.Played.value
        clock = SettingsRepository(self.repository.db).get()
        # A knockout result, extra time and a Golden Strike all depend on the scorecard, so the API reads it
        # and judges them itself rather than trusting what the scorer sent.
        needs_scorecard = is_knockout(match.category) and (
            completing
            or match.status == MatchStatus.Played.value
            or update_data.get("extra") is not None
            or bool(update_data.get("golden_strike"))
        )
        validate_lifecycle_update(
            match,
            update_data,
            colour_cleared=self._colour_cleared(match_id) if completing else False,
            regulation_seconds=clock.regulation_minutes * 60,
            extra_seconds=clock.extra_minutes * 60,
            start_on_scheduled_day=clock.start_on_scheduled_day,
            scores=self._scorecard_scores(match) if needs_scorecard else None,
        )
        match = self.repository.update(match_id, request)
        if not match:
            raise HTTPException(status_code=404, detail="Match not found")
        return match

    def surrender(self, match_id: int, request: MatchSurrenderRequest | int) -> MatchResponse:
        team_id = (
            request.team_id
            if hasattr(request, "team_id")
            else (request["team_id"] if isinstance(request, dict) else request)
        )
        match = self.get_by_id(match_id)
        if match.status == MatchStatus.Played.value:
            raise HTTPException(
                status_code=400,
                detail="A finished match cannot be surrendered.",
            )
        if match.team1 is None or match.team2 is None or team_id not in (match.team1, match.team2):
            raise HTTPException(
                status_code=400,
                detail="The surrendering team must be one of the two teams in the match.",
            )
        outcome = (
            MatchOutcome.Team2Win.value
            if team_id == match.team1
            else MatchOutcome.Team1Win.value
        )
        surrendered = self.repository.surrender(match_id, int(team_id), outcome)
        if not surrendered:
            raise HTTPException(status_code=404, detail="Match not found")
        return surrendered

    def reset(self, match_id: int) -> MatchResponse:
        self.get_by_id(match_id)
        reset = self.repository.reset(match_id)
        if not reset:
            raise HTTPException(status_code=404, detail="Match not found")
        return reset

    def delete(self, match_id: int) -> bool:
        if not self.repository.soft_delete(match_id):
            raise HTTPException(status_code=404, detail="Match not found")
        return True
    
    def get_next_match_order(self, season_id: int) -> MatchOrderResponse:
        return self.repository.get_order(season_id)

    def get_stats(self, match_id: int) -> List[MatchStatResponse]:
        self.get_by_id(match_id)
        return self.repository.get_stats(match_id)

    def upsert_stats(self, match_id: int, request: MatchStatsUpsertRequest) -> List[MatchStatResponse]:
        match = self.repository.get_by_id(match_id)
        if not match:
            raise HTTPException(status_code=404, detail="Match not found")

        player_ids = [item.player_id for item in request.stats]
        if len(player_ids) != len(set(player_ids)):
            raise HTTPException(status_code=400, detail="Duplicate player_id in stats payload")

        for item in request.stats:
            derived_fines = item.single_fines + 2 * item.double_fines
            if derived_fines > 255:
                raise HTTPException(status_code=400, detail="Fines for one player cannot exceed 255 coins.")
            item.coins_fined = derived_fines
        self._validate_coin_counts(match_id, request.stats, match.category)
        return self.repository.upsert_stats(match_id, request.stats)

    def _colour_cleared(self, match_id: int) -> bool:
        scores = colour_scores(coin_line_totals(self.repository.player_coin_lines(match_id)))
        return any(score >= COINS_PER_COLOR for score in scores.values())

    def _scorecard_scores(self, match):
        """(team 1, team 2) coins off the board, or None while nothing is on the scorecard."""
        rows = list(self.repository.player_coin_lines(match.id))
        if not rows:
            return None
        scores = colour_scores(coin_line_totals(rows))
        return scores.get(match.team1, 0), scores.get(match.team2, 0)

    def _validate_coin_counts(self, match_id: int, stats: list, category: int | None = None) -> None:
        roster = {
            int(row["PlayerId"]): int(row["TeamId"])
            for row in self.repository.players_on_match_teams(match_id)
        }
        for item in stats:
            if item.player_id not in roster:
                raise HTTPException(
                    status_code=400,
                    detail="A scorecard player must belong to one of the two teams in the match.",
                )

        pocketed: dict[int, int] = {}
        opponent: dict[int, int] = {}
        fined: dict[int, int] = {}
        for row in self.repository.player_coin_lines(match_id):
            player_id = int(row["PlayerId"])
            team_id = int(row["TeamId"])
            pocketed[player_id] = int(row["CoinsPocketed"] or 0)
            opponent[player_id] = int(row["OpponentCoinsPocketed"] or 0)
            fined[player_id] = int(row["SingleFines"] or 0) + 2 * int(row["DoubleFines"] or 0)
            roster.setdefault(player_id, team_id)

        for item in stats:
            pocketed[item.player_id] = item.coins_pocketed
            opponent[item.player_id] = item.opponent_coins_pocketed
            fined[item.player_id] = item.coins_fined

        own = {}
        taken = {}
        fines = {}
        for player_id, team_id in roster.items():
            if player_id not in pocketed and player_id not in opponent:
                continue
            own[team_id] = own.get(team_id, 0) + pocketed.get(player_id, 0)
            taken[team_id] = taken.get(team_id, 0) + opponent.get(player_id, 0)
            fines[team_id] = fines.get(team_id, 0) + fined.get(player_id, 0)

        # A fine puts one of the team's pocketed coins back on the board, so it can be pocketed again.
        # A fine the team cannot pay yet is due and returns nothing.
        teams = list(own.keys() | taken.keys())
        scores = colour_scores(
            {
                team_id: {"own": own.get(team_id, 0), "opponent": taken.get(team_id, 0), "fines": fines.get(team_id, 0)}
                for team_id in teams
            }
        )
        for off_board in scores.values():
            if off_board > COINS_PER_COLOR:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Each colour has only 9 coins. Pocketed coins minus fined coins, plus the coins "
                        "the other team pocketed of that colour, cannot go above 9."
                    ),
                )

        # In a knockout match the first colour to be cleared ends it, so both teams can never be on 9 together.
        if category is not None and is_knockout(category) and sum(
            1 for off_board in scores.values() if off_board >= COINS_PER_COLOR
        ) > 1:
            raise HTTPException(
                status_code=400,
                detail="Both teams cannot be on 9 at the same time in a knockout match. The first colour to clear ends the match.",
            )
