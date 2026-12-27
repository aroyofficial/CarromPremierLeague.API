from datetime import date
from itertools import combinations
from typing import Optional, List
from enums.match_category import MatchCategory
from enums.match_outcome import MatchOutcome
from enums.match_status import MatchStatus
from services.playoff import (
    BLUEPRINTS,
    ELIMINATOR,
    FINAL,
    QUALIFIER1,
    QUALIFIER2,
    SLOT_LABELS,
    bracket_format,
    knockout_fixtures,
    locked_seeds,
    qualification_tie_groups,
    seeds_after_ties,
    seeds_needed,
    tie_breaker_groups,
)
from schemas.match_schema import (
    MatchCreateRequest,
    MatchUpdateRequest,
    MatchResponse,
    MatchOrderResponse,
    MatchStatUpsertItem,
    MatchStatResponse
)


class MatchRepository:

    def __init__(self, db):
        self.db = db
        self.notices: list[tuple[str, int]] = []

    def _note(self, kind: str, match_id) -> None:
        if match_id:
            self.notices.append((kind, int(match_id)))

    @staticmethod
    def _map(row) -> Optional[MatchResponse]:
        if not row:
            return None

        golden = False
        if row["GoldenStrike"] is not None:
            if isinstance(row["GoldenStrike"], (bytes, bytearray)):
                golden = bool(row["GoldenStrike"][0])
            else:
                golden = bool(row["GoldenStrike"])

        return MatchResponse(
            id=row["Id"],
            team1=row["Team1"],
            team2=row["Team2"],
            scheduled_date=row["ScheduledDate"],
            duration=row["Duration"],
            extra=row["Extra"],
            golden_strike=golden,
            category=row["Category"],
            status=row["Status"],
            season_id=row["SeasonId"],
            net_points=row["NetPoints"],
            outcome=row["Outcome"],
            order=row["Order"],
            toss_outcome=row["TossOutcome"],
            surrendered_by=row.get("SurrenderedBy"),
            ready_at=row.get("ReadyAt"),
            started_at=row.get("StartedAt"),
            extra_started_at=row.get("ExtraStartedAt"),
            completed_at=row.get("CompletedAt"),
            concluded_at=row.get("ConcludedAt"),
        )

    @staticmethod
    def _map_stat(row) -> Optional[MatchStatResponse]:
        if not row:
            return None

        return MatchStatResponse(
            match_id=row["MatchId"],
            player_id=row["PlayerId"],
            coins_pocketed=row["CoinsPocketed"],
            opponent_coins_pocketed=int(row.get("OpponentCoinsPocketed") or 0),
            single_fines=int(row.get("SingleFines") or 0),
            double_fines=int(row.get("DoubleFines") or 0),
            strikers_pocketed=row["StrikersPocketed"],
            coins_fined=row["CoinsFined"],
            shots_taken=row["ShotsTaken"]
        )

    def _all_league_matches_completed(self, season_id: int) -> bool:
        query = """
            SELECT
                COUNT(*) AS TotalLeagueMatches,
                SUM(CASE WHEN Status <> 3 THEN 1 ELSE 0 END) AS PendingLeagueMatches
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Void = 0
        """

        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (season_id, MatchCategory.League.value))
        row = cursor.fetchone()
        if not row:
            return False

        total = int(row.get("TotalLeagueMatches", 0) or 0)
        pending = int(row.get("PendingLeagueMatches", 0) or 0)
        return total > 0 and pending == 0

    def _get_ranked_league_table(self, season_id: int) -> List[dict]:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute("EXEC dbo.usp_GetLeagueTable ?", (season_id,))
        rows = cursor.fetchall()
        while cursor.nextset():
            pass
        return rows

    def _participant_count(self, season_id: int) -> int:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT COUNT(*) AS ParticipantCount
            FROM tblSeasonsTeams
            WHERE SeasonId = %s
              AND Void = 0
            """,
            (season_id,),
        )
        row = cursor.fetchone() or {}
        return int(row.get("ParticipantCount") or 0)

    def _playoff_date(self, season_id: int) -> date:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT COALESCE(EndDate, StartDate) AS PlayoffDate
            FROM tblSeasons
            WHERE Id = %s
              AND Void = 0
            """,
            (season_id,),
        )
        row = cursor.fetchone() or {}
        return row.get("PlayoffDate") or date.today()

    def _has_pending_golden_strikes(self, season_id: int, team_ids: List[int]) -> bool:
        placeholders = ", ".join(["%s"] * len(team_ids))
        query = f"""
            SELECT COUNT(*) AS PendingCount
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND GoldenStrike = 1
              AND Status <> 3
              AND Void = 0
              AND Team1 IN ({placeholders})
              AND Team2 IN ({placeholders})
        """
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            query,
            (season_id, MatchCategory.GoldenStrike.value, *team_ids, *team_ids),
        )
        row = cursor.fetchone() or {}
        return int(row.get("PendingCount") or 0) > 0

    def _next_order(self, season_id: int) -> int:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT COALESCE(MAX([Order]), 0) + 1 AS NextOrder
            FROM tblMatches
            WHERE SeasonId = %s
              AND Void = 0
            """,
            (season_id,),
        )
        row = cursor.fetchone() or {}
        return int(row.get("NextOrder") or 1)

    def _schedule_golden_strike_round(self, season_id: int, team_ids: List[int]) -> None:
        cursor = self.db.cursor()
        order = self._next_order(season_id)
        scheduled_date = self._playoff_date(season_id)
        query = """
            INSERT INTO tblMatches (
                Team1, Team2, ScheduledDate, GoldenStrike, Category, Status,
                [Order], SeasonId, Outcome, TossOutcome
            )
            VALUES (%s, %s, %s, 1, %s, 1, %s, %s, 3, 3)
        """
        for team1_id, team2_id in combinations(team_ids, 2):
            cursor.execute(
                query,
                (
                    team1_id,
                    team2_id,
                    scheduled_date,
                    MatchCategory.GoldenStrike.value,
                    order,
                    season_id,
                ),
            )
            self._note("created", cursor.lastrowid)
            order += 1

    @staticmethod
    def _team_changed(stored, wanted) -> bool:
        if stored is None or wanted is None:
            return stored is not None or wanted is not None
        return int(stored) != int(wanted)

    def _ensure_knockout_match(
        self,
        season_id: int,
        category: MatchCategory,
        team1_id: Optional[int],
        team2_id: Optional[int],
    ) -> Optional[dict]:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT TOP (1) Id, Status, Team1, Team2, Outcome, [Order]
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Void = 0
            ORDER BY [Order] ASC, Id ASC
            """,
            (season_id, category.value),
        )
        existing = cursor.fetchone()
        if existing:
            # Only a match that has not started can take teams, or give them
            # back, when the table changes. A played match stays as it was.
            # A side may be filled while the other stays TBD.
            if int(existing["Status"]) != MatchStatus.Scheduled.value:
                return existing
            if self._team_changed(existing.get("Team1"), team1_id) or self._team_changed(
                existing.get("Team2"), team2_id
            ):
                cursor = self.db.cursor()
                cursor.execute(
                    """
                    UPDATE tblMatches
                    SET Team1 = %s,
                        Team2 = %s,
                        UpdatedAt = SYSUTCDATETIME()
                    WHERE Id = %s
                    """,
                    (team1_id, team2_id, existing["Id"]),
                )
                existing["Team1"] = team1_id
                existing["Team2"] = team2_id
                self._note("teams", existing["Id"])
            return existing

        cursor = self.db.cursor()
        cursor.execute(
            """
            INSERT INTO tblMatches (
                Team1, Team2, ScheduledDate, GoldenStrike, Category, Status,
                [Order], SeasonId, Outcome, TossOutcome
            )
            VALUES (%s, %s, %s, 0, %s, 1, %s, %s, 3, 3)
            """,
            (
                team1_id,
                team2_id,
                self._playoff_date(season_id),
                category.value,
                self._next_order(season_id),
                season_id,
            ),
        )

        if not cursor.lastrowid:
            return None
        self._note("created", cursor.lastrowid)
        created = self.get_by_id(cursor.lastrowid)
        return {
            "Id": created.id,
            "Status": created.status,
            "Team1": created.team1,
            "Team2": created.team2,
            "Outcome": created.outcome,
            "Order": created.order,
        } if created else None

    def _latest_golden_strike(
        self,
        season_id: int,
        team1_id: int,
        team2_id: int,
        after_order: int = 0,
    ) -> Optional[dict]:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT TOP (1) Id, Status, Team1, Team2, Outcome, [Order]
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Void = 0
              AND [Order] > %s
              AND (
                    (Team1 = %s AND Team2 = %s)
                    OR (Team1 = %s AND Team2 = %s)
              )
            ORDER BY [Order] DESC, Id DESC
            """,
            (
                season_id,
                MatchCategory.GoldenStrike.value,
                after_order,
                team1_id,
                team2_id,
                team2_id,
                team1_id,
            ),
        )
        return cursor.fetchone()

    def _knockout_winner(self, season_id: int, match: Optional[dict]) -> Optional[int]:
        if not match or int(match.get("Status") or 0) != 3:
            return None
        if match.get("Team1") is None or match.get("Team2") is None:
            return None

        outcome = int(match.get("Outcome") or 3)
        if outcome == 1:
            return int(match["Team1"])
        if outcome == 2:
            return int(match["Team2"])
        if outcome != 3:
            return None

        golden_strike = self._latest_golden_strike(
            season_id,
            int(match["Team1"]),
            int(match["Team2"]),
            int(match.get("Order") or 0),
        )
        if not golden_strike or int(golden_strike.get("Status") or 0) != 3:
            return None
        golden_outcome = int(golden_strike.get("Outcome") or 3)
        if golden_outcome == 1 and golden_strike.get("Team1") is not None:
            return int(golden_strike["Team1"])
        if golden_outcome == 2 and golden_strike.get("Team2") is not None:
            return int(golden_strike["Team2"])
        return None

    def _has_pending_season_golden_strikes(self, season_id: int) -> bool:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT COUNT(*) AS PendingCount
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Status <> 3
              AND Void = 0
            """,
            (season_id, MatchCategory.GoldenStrike.value),
        )
        return int((cursor.fetchone() or {}).get("PendingCount") or 0) > 0

    KNOCKOUT_CATEGORIES = {
        QUALIFIER1: MatchCategory.Qualifier1,
        ELIMINATOR: MatchCategory.Eliminator,
        QUALIFIER2: MatchCategory.Qualifier2,
        FINAL: MatchCategory.Final,
    }

    def _apply_knockout_fixtures(self, season_id: int, fixtures: list) -> None:
        for slot, team1_id, team2_id in fixtures:
            self._ensure_knockout_match(season_id, self.KNOCKOUT_CATEGORIES[slot], team1_id, team2_id)

    def _remaining_league_matches(self, season_id: int) -> dict:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT TeamId, COUNT(*) AS Remaining
            FROM (
                SELECT Team1 AS TeamId FROM tblMatches
                WHERE SeasonId = %s AND Category = %s AND Status <> 3 AND Void = 0
                UNION ALL
                SELECT Team2 AS TeamId FROM tblMatches
                WHERE SeasonId = %s AND Category = %s AND Status <> 3 AND Void = 0
            ) AS Pending
            WHERE TeamId IS NOT NULL
            GROUP BY TeamId
            """,
            (season_id, MatchCategory.League.value, season_id, MatchCategory.League.value),
        )
        return {int(row["TeamId"]): int(row["Remaining"]) for row in cursor.fetchall()}

    def _knockout_matches(self, season_id: int) -> dict:
        """The stored match for each bracket slot (the first one when there are duplicates)."""
        slot_of = {category.value: slot for slot, category in self.KNOCKOUT_CATEGORIES.items()}
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT Id, Category, Status, Team1, Team2, Outcome, NetPoints, SurrenderedBy, [Order]
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category IN (%s, %s, %s, %s)
              AND Void = 0
            ORDER BY [Order] ASC, Id ASC
            """,
            (season_id, *slot_of.keys()),
        )
        matches: dict = {}
        for row in cursor.fetchall():
            matches.setdefault(slot_of[int(row["Category"])], row)
        return matches

    def _knockout_results(self, season_id: int, matches: dict) -> dict:
        results = {}
        for slot, row in matches.items():
            winner = self._knockout_winner(season_id, row)
            if winner is None:
                continue
            loser = row["Team2"] if int(row["Team1"]) == winner else row["Team1"]
            results[slot] = (winner, int(loser))
        return results

    def _knockout_plan(self, season_id: int, participant_count: int, schedule_golden_strikes: bool = False) -> list:
        """The bracket as the table stands now: a team is placed once its place cannot change.

        While the league is still being played, only places that no remaining result can change are placed.
        When it is finished, ties keep their places open until a Golden Strike decides them.
        """
        needed = seeds_needed(participant_count)
        results = self._knockout_results(season_id, self._knockout_matches(season_id))

        if not self._all_league_matches_completed(season_id):
            seeds = locked_seeds(
                self._get_ranked_league_table(season_id),
                self._remaining_league_matches(season_id),
                needed,
            )
            return knockout_fixtures(participant_count, seeds, None, False, results)

        ranked_rows = [
            row
            for row in self._get_ranked_league_table(season_id)
            if int(row.get("MatchesPlayed") or 0) > 0
        ]
        ranked_team_ids = [int(row["TeamId"]) for row in ranked_rows]
        tie_groups = qualification_tie_groups(ranked_rows, participant_count)

        if schedule_golden_strikes and tie_groups and not self._has_pending_season_golden_strikes(season_id):
            for team_ids in tie_groups:
                self._schedule_golden_strike_round(season_id, team_ids)

        seeds = seeds_after_ties(ranked_team_ids, tie_groups, needed)
        return knockout_fixtures(participant_count, seeds, None, False, results)

    def _sync_playoff_schedule(self, season_id: int) -> None:
        # A Golden Strike inside a finished knockout match is the operator's
        # choice on that match. This method builds the bracket, fills in each
        # team as soon as its place is settled, moves winners and losers on, and
        # schedules the qualification Golden Strikes that the table needs.
        participant_count = self._participant_count(season_id)
        if bracket_format(participant_count) is None:
            return

        fixtures = self._knockout_plan(season_id, participant_count, schedule_golden_strikes=True)
        if (
            not any(team1 is not None or team2 is not None for _, team1, team2 in fixtures)
            and not self._all_league_matches_completed(season_id)
            and not self._knockout_matches(season_id)
        ):
            # Nothing is settled yet and the league is still on. Show the bracket from the widget, not the schedule.
            return
        self._apply_knockout_fixtures(season_id, fixtures)

    def _golden_strike_rows(self, season_id: int) -> List[dict]:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT Id, Team1, Team2, Status, Outcome, SurrenderedBy
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Void = 0
            ORDER BY [Order] ASC, Id ASC
            """,
            (season_id, MatchCategory.GoldenStrike.value),
        )
        rows = []
        for row in cursor.fetchall():
            if row["Team1"] is None or row["Team2"] is None:
                continue
            outcome = int(row.get("Outcome") or 3)
            winner = int(row["Team1"]) if outcome == 1 else int(row["Team2"]) if outcome == 2 else None
            rows.append(
                {
                    "match_id": int(row["Id"]),
                    "team1": int(row["Team1"]),
                    "team2": int(row["Team2"]),
                    "status": int(row["Status"]),
                    "winner": winner,
                    "surrendered_by": int(row["SurrenderedBy"]) if row.get("SurrenderedBy") is not None else None,
                }
            )
        return rows

    def tie_breakers(self, season_id: int) -> dict:
        """Ties between teams level on points at a knockout place, once the league stage is finished. Reads only."""
        participant_count = self._participant_count(season_id)
        complete = self._all_league_matches_completed(season_id)
        if bracket_format(participant_count) is None or not complete:
            return {"league_complete": complete, "groups": []}
        ranked = [row for row in self._get_ranked_league_table(season_id) if int(row.get("MatchesPlayed") or 0) > 0]
        return {
            "league_complete": True,
            "groups": tie_breaker_groups(ranked, participant_count, self._golden_strike_rows(season_id)),
        }

    def knockout_view(self, season_id: int) -> dict:
        """The bracket for display, with TBD sides where a team is not known yet. Reads only."""
        participant_count = self._participant_count(season_id)
        kind = bracket_format(participant_count)
        if kind is None:
            return {"format": None, "slots": []}

        planned = {slot: (team1, team2) for slot, team1, team2 in self._knockout_plan(season_id, participant_count)}
        stored = self._knockout_matches(season_id)

        slots = []
        for slot, sources in BLUEPRINTS[kind]:
            row = stored.get(slot)
            plan1, plan2 = planned.get(slot, (None, None))
            team1 = row["Team1"] if row and row["Team1"] is not None else plan1
            team2 = row["Team2"] if row and row["Team2"] is not None else plan2
            winner_id = self._knockout_winner(season_id, row) if row else None
            slots.append(
                {
                    "key": slot,
                    "label": SLOT_LABELS[slot],
                    "sources": list(sources),
                    "match_id": int(row["Id"]) if row else None,
                    "status": int(row["Status"]) if row else None,
                    "outcome": int(row["Outcome"]) if row and row.get("Outcome") is not None else None,
                    "net_points": row.get("NetPoints") if row else None,
                    "surrendered_by": int(row["SurrenderedBy"]) if row and row.get("SurrenderedBy") is not None else None,
                    "team1_id": int(team1) if team1 is not None else None,
                    "team2_id": int(team2) if team2 is not None else None,
                    "winner_id": winner_id,
                    # A finished knockout match that ended level and was not taken to a Golden Strike has no winner.
                    "tied": bool(row) and int(row["Status"]) == MatchStatus.Played.value and winner_id is None,
                }
            )
        return {"format": kind, "slots": slots}

    def _find_knockout_match(self, season_id: int, category: MatchCategory) -> Optional[dict]:
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT TOP (1) Id, Status, Team1, Team2, Outcome, [Order]
            FROM tblMatches
            WHERE SeasonId = %s
              AND Category = %s
              AND Void = 0
            ORDER BY [Order] ASC, Id ASC
            """,
            (season_id, category.value),
        )
        return cursor.fetchone()

    def create(self, request: MatchCreateRequest) -> MatchResponse:
        query = """
            INSERT INTO tblMatches (
                Team1,
                Team2,
                ScheduledDate,
                Duration,
                Extra,
                GoldenStrike,
                Category,
                Status,
                `Order`,
                SeasonId,
                NetPoints,
                Outcome
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """

        if request.category == MatchCategory.Final:
            query1 = """
                SELECT 1
                FROM tblMatches
                WHERE SeasonId = %s
                AND Void = 0
                AND Category = %s
                LIMIT 1
            """

            cursor = self.db.cursor()
            cursor.execute(query1, (request.season_id, request.category.value))
            row = cursor.fetchone()
            if row is not None:
                raise ValueError("Final match already exists")

        cursor = self.db.cursor()

        cursor.execute(
            query,
            (
                request.team1,
                request.team2,
                request.scheduled_date,
                request.duration,              
                request.extra,                 
                int(request.golden_strike) if request.golden_strike is not None else 0,
                request.category.value,
                request.status.value,
                request.order,                 
                request.season_id,
                request.net_points,            
                request.outcome.value                
            )
        )

        self.db.commit()

        match_id = cursor.lastrowid
        return self.get_by_id(match_id)
    
    def get_by_id(self, match_id: int) -> Optional[MatchResponse]:
        query = """
            SELECT *
            FROM tblMatches
            WHERE Id = %s AND Void = 0
        """

        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        return self._map(cursor.fetchone())

    def get_all(self, season_id: int = None) -> List[MatchResponse]:
        query = """
            SELECT *
            FROM tblMatches
            WHERE Void = 0
        """
        params = []
        if season_id is not None:
            query += " AND SeasonId = %s"
            params.append(season_id)

        query += " ORDER BY `Order` ASC"

        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, tuple(params))
        rows = cursor.fetchall()

        return [self._map(row) for row in rows]

    def update(self, match_id: int, request: MatchUpdateRequest) -> Optional[MatchResponse]:
        update_data = request.model_dump(exclude_unset=True)

        if not update_data:
            return self.get_by_id(match_id)

        field_mapping = {
            "team1": "Team1",
            "team2": "Team2",
            "scheduled_date": "ScheduledDate",
            "duration": "Duration",
            "extra": "Extra",
            "golden_strike": "GoldenStrike",
            "status": "Status",
            "net_points": "NetPoints",
            "outcome": "Outcome",
            "toss_outcome": "TossOutcome"
        }

        fields = ["UpdatedAt = SYSUTCDATETIME()"]
        values = []

        for key, value in update_data.items():
            if key in field_mapping:
                fields.append(f"{field_mapping[key]} = %s")
                values.append(value)

        cursor = self.db.cursor()

        if update_data.get("is_ready") is True:
            cursor.execute(
                """
                UPDATE tblMatches
                SET ReadyAt = NULL,
                    UpdatedAt = SYSUTCDATETIME()
                WHERE SeasonId = (SELECT SeasonId FROM tblMatches WHERE Id = %s)
                  AND Id <> %s
                  AND Status = %s
                  AND ReadyAt IS NOT NULL
                  AND Void = 0
                """,
                (match_id, match_id, MatchStatus.Scheduled.value),
            )
            fields.append("ReadyAt = COALESCE(ReadyAt, SYSUTCDATETIME())")
        elif "is_ready" in update_data and update_data["is_ready"] is False:
            fields.append("ReadyAt = NULL")
            if "toss_outcome" not in update_data:
                fields.append("TossOutcome = %s")
                values.append(MatchOutcome.NotDecided.value)
            cursor.execute("DELETE FROM tblMatchPlayers WHERE MatchId = %s", (match_id,))

        if update_data.get("is_concluded") is True:
            fields.append("ConcludedAt = COALESCE(ConcludedAt, SYSUTCDATETIME())")
        elif "is_concluded" in update_data and update_data["is_concluded"] is False:
            fields.append("ConcludedAt = NULL")

        if update_data.get("status") == MatchStatus.InProgress.value:
            # The next match is on the table, so earlier finished matches no longer wait on the stream.
            cursor.execute(
                """
                UPDATE tblMatches
                SET ConcludedAt = SYSUTCDATETIME(),
                    UpdatedAt = SYSUTCDATETIME()
                WHERE SeasonId = (SELECT SeasonId FROM tblMatches WHERE Id = %s)
                  AND Id <> %s
                  AND Status = %s
                  AND ConcludedAt IS NULL
                  AND Void = 0
                """,
                (match_id, match_id, MatchStatus.Played.value),
            )
            fields.append("StartedAt = COALESCE(StartedAt, SYSUTCDATETIME())")
        if update_data.get("status") == MatchStatus.Played.value:
            fields.append("CompletedAt = COALESCE(CompletedAt, SYSUTCDATETIME())")
        if update_data.get("extra") is not None:
            fields.append("ExtraStartedAt = COALESCE(ExtraStartedAt, SYSUTCDATETIME())")

        query = f"""
            UPDATE tblMatches
            SET {', '.join(fields)}
            WHERE Id = %s AND Void = 0
        """

        values.append(match_id)

        cursor.execute(query, tuple(values))

        updated_match = self.get_by_id(match_id)
        if (
            updated_match is not None
            and updated_match.status == 3
            and updated_match.category
            in (
                MatchCategory.League.value,
                MatchCategory.GoldenStrike.value,
                MatchCategory.Eliminator.value,
                MatchCategory.Qualifier1.value,
                MatchCategory.Qualifier2.value,
                MatchCategory.Final.value,
            )
        ):
            self._sync_playoff_schedule(updated_match.season_id)

        self.db.commit()

        return updated_match

    def surrender(self, match_id: int, team_id: int, outcome: int) -> Optional[MatchResponse]:
        cursor = self.db.cursor()
        cursor.execute(
            """
            UPDATE tblMatches
            SET Status = %s,
                Outcome = %s,
                NetPoints = %s,
                SurrenderedBy = %s,
                CompletedAt = COALESCE(CompletedAt, SYSUTCDATETIME()),
                UpdatedAt = SYSUTCDATETIME()
            WHERE Id = %s AND Void = 0
            """,
            (MatchStatus.Played.value, outcome, 0, team_id, match_id),
        )

        updated_match = self.get_by_id(match_id)
        if (
            updated_match is not None
            and updated_match.status == 3
            and updated_match.category
            in (
                MatchCategory.League.value,
                MatchCategory.GoldenStrike.value,
                MatchCategory.Eliminator.value,
                MatchCategory.Qualifier1.value,
                MatchCategory.Qualifier2.value,
                MatchCategory.Final.value,
            )
        ):
            self._sync_playoff_schedule(updated_match.season_id)

        self.db.commit()

        return updated_match

    def reset(self, match_id: int) -> Optional[MatchResponse]:
        existing = self.get_by_id(match_id)
        cursor = self.db.cursor()
        cursor.execute("DELETE FROM tblMatchStats WHERE MatchId = %s", (match_id,))
        cursor.execute("DELETE FROM tblMatchPlayers WHERE MatchId = %s", (match_id,))
        cursor.execute(
            """
            UPDATE tblMatches
            SET Status = %s,
                Outcome = %s,
                TossOutcome = %s,
                NetPoints = NULL,
                Duration = NULL,
                Extra = NULL,
                GoldenStrike = 0,
                SurrenderedBy = NULL,
                ReadyAt = NULL,
                StartedAt = NULL,
                ExtraStartedAt = NULL,
                CompletedAt = NULL,
                ConcludedAt = NULL,
                UpdatedAt = SYSUTCDATETIME()
            WHERE Id = %s AND Void = 0
            """,
            (MatchStatus.Scheduled.value, 3, 3, match_id),
        )
        if (
            existing is not None
            and existing.category
            in (
                MatchCategory.League.value,
                MatchCategory.GoldenStrike.value,
                MatchCategory.Eliminator.value,
                MatchCategory.Qualifier1.value,
                MatchCategory.Qualifier2.value,
                MatchCategory.Final.value,
            )
        ):
            self._sync_playoff_schedule(existing.season_id)
        self.db.commit()
        return self.get_by_id(match_id)

    def soft_delete(self, match_id: int) -> bool:
        existing = self.get_by_id(match_id)
        query = """
            UPDATE tblMatches
            SET Void = 1,
                UpdatedAt = SYSUTCDATETIME()
            WHERE Id = %s
        """

        cursor = self.db.cursor()
        cursor.execute(query, (match_id,))
        deleted = cursor.rowcount > 0
        if (
            deleted
            and existing is not None
            and existing.category
            in (
                MatchCategory.League.value,
                MatchCategory.GoldenStrike.value,
                MatchCategory.Eliminator.value,
                MatchCategory.Qualifier1.value,
                MatchCategory.Qualifier2.value,
                MatchCategory.Final.value,
            )
        ):
            self._sync_playoff_schedule(existing.season_id)
        self.db.commit()

        return deleted
    
    def get_order(self, season_id: int) -> MatchOrderResponse:
        query = """
            SELECT *
            FROM (
                SELECT COALESCE(MAX(tm.`Order`), 0) + 1 AS DesiredOrder
                FROM tblMatches tm
                WHERE tm.SeasonId = %s
                AND tm.Void = 0
            ) t
            WHERE EXISTS (
                SELECT 1
                FROM tblSeasons ts
                WHERE ts.Id = %s
                AND ts.Void = 0
                AND (ts.EndDate IS NULL OR ts.EndDate >= CURDATE())
            );
        """

        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (season_id, season_id,))
        row = cursor.fetchone()

        if not row or row["DesiredOrder"] is None:
            raise ValueError("Season not found or already completed")
        return MatchOrderResponse(order=row["DesiredOrder"])

    def upsert_stats(self, match_id: int, stats: List[MatchStatUpsertItem]) -> List[MatchStatResponse]:
        if not stats:
            return self.get_stats(match_id)
        cursor = self.db.cursor()
        # One statement for the whole scorecard, so the nine-coin trigger sees the final state
        # instead of a half-applied one.
        rows = ", ".join(["(?, ?, ?, ?, ?, ?, ?, ?, ?)"] * len(stats))
        query = f"""
            MERGE dbo.tblMatchStats AS target
            USING (VALUES {rows}) AS source
                (MatchId, PlayerId, CoinsPocketed, OpponentCoinsPocketed, SingleFines, DoubleFines,
                 StrikersPocketed, CoinsFined, ShotsTaken)
            ON target.MatchId = source.MatchId AND target.PlayerId = source.PlayerId
            WHEN MATCHED THEN UPDATE SET
                CoinsPocketed = source.CoinsPocketed,
                OpponentCoinsPocketed = source.OpponentCoinsPocketed,
                SingleFines = source.SingleFines,
                DoubleFines = source.DoubleFines,
                StrikersPocketed = source.StrikersPocketed,
                CoinsFined = source.CoinsFined,
                ShotsTaken = source.ShotsTaken,
                Void = 0,
                UpdatedAt = SYSUTCDATETIME()
            WHEN NOT MATCHED THEN INSERT
                (MatchId, PlayerId, CoinsPocketed, OpponentCoinsPocketed, SingleFines, DoubleFines,
                 StrikersPocketed, CoinsFined, ShotsTaken)
                VALUES
                (source.MatchId, source.PlayerId, source.CoinsPocketed, source.OpponentCoinsPocketed,
                 source.SingleFines, source.DoubleFines, source.StrikersPocketed, source.CoinsFined, source.ShotsTaken);
        """
        values = []
        for item in stats:
            values.extend(
                (
                    match_id,
                    item.player_id,
                    item.coins_pocketed,
                    item.opponent_coins_pocketed,
                    item.single_fines,
                    item.double_fines,
                    item.strikers_pocketed,
                    item.coins_fined,
                    item.shots_taken,
                )
            )
        cursor.execute(query, tuple(values))
        self.db.commit()

        return self.get_stats(match_id)

    def is_team_in_season(self, season_id: int, team_id: int) -> bool:
        cursor = self.db.cursor()
        cursor.execute(
            """
            SELECT 1
            FROM tblSeasonsTeams
            WHERE SeasonId = %s
              AND TeamId = %s
              AND Void = 0
            """,
            (season_id, team_id),
        )
        return cursor.fetchone() is not None

    def get_match_roster_players(self, match_id: int) -> list[dict]:
        """Every player rostered to either team in the match, bench included."""
        query = """
            SELECT pst.PlayerId, pst.TeamId
            FROM tblMatches m
            JOIN tblPlayersSeasonsTeams pst
              ON pst.SeasonId = m.SeasonId
             AND pst.Void = 0
             AND pst.TeamId IN (m.Team1, m.Team2)
            WHERE m.Id = %s
              AND m.Void = 0
        """
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        return cursor.fetchall()

    def get_lineup(self, match_id: int) -> list[dict]:
        query = """
            SELECT TeamId, PlayerId
            FROM tblMatchPlayers
            WHERE MatchId = %s
              AND Void = 0
            ORDER BY TeamId, PlayerId
        """
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        return cursor.fetchall()

    def replace_lineup(self, match_id: int, selections: dict) -> list[dict]:
        cursor = self.db.cursor()
        cursor.execute("DELETE FROM tblMatchPlayers WHERE MatchId = %s", (match_id,))
        for team_id, player_ids in selections.items():
            for player_id in player_ids:
                cursor.execute(
                    "INSERT INTO tblMatchPlayers (MatchId, TeamId, PlayerId) VALUES (%s, %s, %s)",
                    (match_id, team_id, player_id),
                )
        self.db.commit()
        return self.get_lineup(match_id)

    def players_on_match_teams(self, match_id: int) -> list[dict]:
        """The players who may appear on the scorecard: the confirmed lineup
        when one was saved for this match, otherwise the full roster."""
        query = """
            SELECT pst.PlayerId, pst.TeamId
            FROM tblMatches m
            JOIN tblPlayersSeasonsTeams pst
              ON pst.SeasonId = m.SeasonId
             AND pst.Void = 0
             AND pst.TeamId IN (m.Team1, m.Team2)
            WHERE m.Id = %s
              AND m.Void = 0
              AND (
                    NOT EXISTS (
                        SELECT 1 FROM tblMatchPlayers mp
                        WHERE mp.MatchId = m.Id AND mp.Void = 0
                    )
                    OR EXISTS (
                        SELECT 1 FROM tblMatchPlayers mp
                        WHERE mp.MatchId = m.Id
                          AND mp.PlayerId = pst.PlayerId
                          AND mp.TeamId = pst.TeamId
                          AND mp.Void = 0
                    )
                  )
        """
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        return cursor.fetchall()

    def player_coin_lines(self, match_id: int) -> list[dict]:
        query = """
            SELECT ms.PlayerId,
                   pst.TeamId,
                   ISNULL(ms.CoinsPocketed, 0) AS CoinsPocketed,
                   ISNULL(ms.OpponentCoinsPocketed, 0) AS OpponentCoinsPocketed,
                   ISNULL(ms.SingleFines, 0) AS SingleFines,
                   ISNULL(ms.DoubleFines, 0) AS DoubleFines
            FROM tblMatchStats ms
            JOIN tblMatches m ON m.Id = ms.MatchId
            JOIN tblPlayersSeasonsTeams pst
              ON pst.PlayerId = ms.PlayerId
             AND pst.SeasonId = m.SeasonId
             AND pst.Void = 0
             AND pst.TeamId IN (m.Team1, m.Team2)
            WHERE ms.MatchId = %s
              AND ms.Void = 0
        """
        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        return cursor.fetchall()

    def get_stats(self, match_id: int) -> List[MatchStatResponse]:
        query = """
            SELECT MatchId, PlayerId, CoinsPocketed, OpponentCoinsPocketed, SingleFines, DoubleFines,
                   StrikersPocketed, CoinsFined, ShotsTaken
            FROM tblMatchStats
            WHERE MatchId = %s
              AND Void = 0
            ORDER BY PlayerId ASC
        """

        cursor = self.db.cursor(dictionary=True)
        cursor.execute(query, (match_id,))
        rows = cursor.fetchall()

        return [self._map_stat(row) for row in rows]

    def replace_unplayed_matches(self, season_id: int, pairs: list[tuple[int, int]], scheduled_date) -> tuple[int, int]:
        """Delete matches that have not started, then insert the league pairings."""
        cursor = self.db.cursor()
        try:
            cursor.execute(
                """
                DELETE FROM tblMatchStats
                WHERE MatchId IN (
                    SELECT Id FROM tblMatches
                    WHERE SeasonId = %s AND Void = 0 AND Status = %s
                )
                """,
                (season_id, MatchStatus.Scheduled.value),
            )
            cursor.execute(
                """
                DELETE FROM tblMatchPlayers
                WHERE MatchId IN (
                    SELECT Id FROM tblMatches
                    WHERE SeasonId = %s AND Void = 0 AND Status = %s
                )
                """,
                (season_id, MatchStatus.Scheduled.value),
            )
            cursor.execute(
                """
                DELETE FROM tblMatches
                WHERE SeasonId = %s AND Void = 0 AND Status = %s
                """,
                (season_id, MatchStatus.Scheduled.value),
            )
            removed = max(cursor.rowcount, 0)
            cursor.execute(
                """
                SELECT COALESCE(MAX([Order]), 0) AS MaxOrder
                FROM tblMatches
                WHERE SeasonId = %s AND Void = 0
                """,
                (season_id,),
            )
            order = int((cursor.fetchone() or {}).get("MaxOrder") or 0)
            for team1, team2 in pairs:
                order += 1
                cursor.execute(
                    """
                    INSERT INTO tblMatches (
                        Team1, Team2, ScheduledDate, GoldenStrike, Category, Status,
                        [Order], SeasonId, Outcome, TossOutcome
                    )
                    VALUES (%s, %s, %s, 0, %s, %s, %s, %s, 3, 3)
                    """,
                    (
                        team1,
                        team2,
                        scheduled_date,
                        MatchCategory.League.value,
                        MatchStatus.Scheduled.value,
                        order,
                        season_id,
                    ),
                )
            self.db.commit()
            return removed, len(pairs)
        except Exception:
            self.db.rollback()
            raise
