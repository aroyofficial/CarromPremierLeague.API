from types import SimpleNamespace
import unittest
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException

from enums.match_category import MatchCategory
from enums.match_outcome import MatchOutcome
from enums.match_status import MatchStatus
from repositories.match_repository import MatchRepository
from repositories.schedule_repository import ScheduleRepository, apply_league_result
from schemas.match_schema import MatchResponse, MatchSurrenderRequest, MatchUpdateRequest
from services.match_service import MatchService
from services.notify.copy import summary
from services.match_rules import (
    EXTRA_SECONDS,
    REGULATION_SECONDS,
    both_colours_cleared,
    colour_scores,
    knockout_state,
    validate_lifecycle_update,
)


def live_match(category):
    return SimpleNamespace(
        category=category.value,
        status=MatchStatus.InProgress.value,
        team1=1,
        team2=2,
    )


class MatchLifecycleRuleTests(unittest.TestCase):
    def test_league_match_can_finish_level_after_full_regulation(self):
        validate_lifecycle_update(
            live_match(MatchCategory.League),
            {
                "status": MatchStatus.Played.value,
                "duration": REGULATION_SECONDS,
                "outcome": MatchOutcome.NotDecided.value,
                "extra": None,
            },
        )

    def test_knockout_draw_requires_full_extra_time(self):
        for category in (
            MatchCategory.Eliminator,
            MatchCategory.Qualifier1,
            MatchCategory.Qualifier2,
            MatchCategory.Final,
        ):
            with self.subTest(category=category):
                validate_lifecycle_update(
                    live_match(category),
                    {
                        "status": MatchStatus.Played.value,
                        "duration": REGULATION_SECONDS,
                        "extra": EXTRA_SECONDS,
                        "outcome": MatchOutcome.NotDecided.value,
                    },
                )

    def test_league_match_rejects_extra_time(self):
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(live_match(MatchCategory.League), {"extra": 0})
        self.assertEqual(raised.exception.detail, "League matches do not have extra time.")

    def test_scheduled_match_cannot_receive_a_result(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Scheduled.value
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(match, {"outcome": MatchOutcome.Team1Win.value})
        self.assertIn("cannot be recorded", raised.exception.detail)

    def test_knockout_draw_can_finish_when_extra_time_is_declined(self):
        validate_lifecycle_update(
            live_match(MatchCategory.Qualifier1),
            {
                "status": MatchStatus.Played.value,
                "duration": REGULATION_SECONDS,
                "extra": None,
                "outcome": MatchOutcome.NotDecided.value,
            },
        )

    def test_finished_scorecard_can_be_corrected(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Played.value
        match.outcome = MatchOutcome.Team2Win.value
        match.duration = REGULATION_SECONDS
        match.extra = None
        match.golden_strike = False
        validate_lifecycle_update(match, {"outcome": MatchOutcome.Team1Win.value, "net_points": 2})

    def test_league_match_can_finish_early_once_a_team_reaches_nine(self):
        validate_lifecycle_update(
            live_match(MatchCategory.League),
            {
                "status": MatchStatus.Played.value,
                "duration": 8 * 60,
                "outcome": MatchOutcome.Team1Win.value,
                "net_points": 9,
                "extra": None,
            },
            colour_cleared=True,
        )

    def test_league_match_still_requires_full_time_below_nine(self):
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(
                live_match(MatchCategory.League),
                {
                    "status": MatchStatus.Played.value,
                    "duration": 8 * 60,
                    "outcome": MatchOutcome.Team1Win.value,
                    "extra": None,
                },
            )
        self.assertIn("15-minute", raised.exception.detail)

    def test_a_match_starts_only_on_its_scheduled_day_when_the_setting_is_on(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Scheduled.value
        match.scheduled_date = date(2026, 12, 27)
        validate_lifecycle_update(
            match,
            {"status": MatchStatus.InProgress.value},
            start_on_scheduled_day=True,
            today=date(2026, 12, 27),
        )
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(
                match,
                {"status": MatchStatus.InProgress.value},
                start_on_scheduled_day=True,
                today=date(2026, 12, 26),
            )
        self.assertIn("scheduled date", raised.exception.detail)

    def test_a_match_can_start_on_another_day_when_the_setting_is_off(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Scheduled.value
        match.scheduled_date = date(2026, 12, 27)
        validate_lifecycle_update(
            match,
            {"status": MatchStatus.InProgress.value},
            start_on_scheduled_day=False,
            today=date(2026, 12, 26),
        )

    def test_knockout_can_finish_during_extra_time_once_a_team_reaches_nine(self):
        validate_lifecycle_update(
            live_match(MatchCategory.Final),
            {
                "status": MatchStatus.Played.value,
                "duration": REGULATION_SECONDS,
                "extra": 2 * 60,
                "outcome": MatchOutcome.Team2Win.value,
                "net_points": 3,
            },
            colour_cleared=True,
        )

    def test_finished_early_match_can_keep_its_short_duration(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Played.value
        match.outcome = MatchOutcome.Team1Win.value
        match.duration = 8 * 60
        match.extra = None
        match.golden_strike = False
        validate_lifecycle_update(match, {"net_points": 9})

    def test_golden_strike_requires_a_winner_and_no_clock(self):
        validate_lifecycle_update(
            live_match(MatchCategory.GoldenStrike),
            {
                "status": MatchStatus.Played.value,
                "duration": 0,
                "extra": None,
                "outcome": MatchOutcome.Team1Win.value,
            },
        )

    def test_scheduled_match_with_both_teams_can_be_marked_and_cleared_ready(self):
        match = live_match(MatchCategory.League)
        match.status = MatchStatus.Scheduled.value
        validate_lifecycle_update(match, {"is_ready": True})
        validate_lifecycle_update(match, {"is_ready": False})

    def test_ready_requires_both_teams_and_scheduled_status(self):
        unassigned = SimpleNamespace(
            category=MatchCategory.Final.value,
            status=MatchStatus.Scheduled.value,
            team1=1,
            team2=None,
        )
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(unassigned, {"is_ready": True})
        self.assertIn("Both teams", raised.exception.detail)

        in_progress = live_match(MatchCategory.League)
        with self.assertRaises(HTTPException) as raised_live:
            validate_lifecycle_update(in_progress, {"is_ready": True})
        self.assertIn("scheduled match", raised_live.exception.detail)

    def test_repository_sets_ready_clears_other_scheduled_matches_and_records_completed_at(self):
        executed = []

        class FakeCursor:
            def execute(self, sql, params=None):
                executed.append((" ".join(sql.split()), params))

            def fetchone(self):
                return {
                    "Id": 7,
                    "Team1": 1,
                    "Team2": 2,
                    "ScheduledDate": date(2026, 11, 21),
                    "Duration": None,
                    "Extra": None,
                    "GoldenStrike": 0,
                    "Category": 1,
                    "Status": 1,
                    "SeasonId": 3,
                    "NetPoints": None,
                    "Outcome": 3,
                    "Order": 4,
                    "TossOutcome": 3,
                    "ReadyAt": None,
                    "StartedAt": None,
                    "ExtraStartedAt": None,
                    "CompletedAt": None,
                }

        class FakeDb:
            def cursor(self, dictionary=False):
                return FakeCursor()

            def commit(self):
                executed.append(("COMMIT", None))

        repo = MatchRepository(FakeDb())
        repo.update(7, MatchUpdateRequest(is_ready=True))
        self.assertTrue(any("SET ReadyAt = NULL" in sql and "Id <> %s" in sql for sql, _ in executed))
        self.assertTrue(any("ReadyAt = COALESCE(ReadyAt, SYSUTCDATETIME())" in sql for sql, _ in executed))

        executed.clear()
        repo.update(
            7,
            MatchUpdateRequest(
                status=MatchStatus.Played.value,
                duration=REGULATION_SECONDS,
                outcome=MatchOutcome.Team1Win.value,
                net_points=4,
            ),
        )
        self.assertTrue(any("CompletedAt = COALESCE(CompletedAt, SYSUTCDATETIME())" in sql for sql, _ in executed))

        executed.clear()
        repo.reset(7)
        self.assertTrue(any("ReadyAt = NULL" in sql and "CompletedAt = NULL" in sql for sql, _ in executed))
        self.assertTrue(any("ConcludedAt = NULL" in sql for sql, _ in executed))

    def test_only_a_finished_match_can_be_marked_complete_or_reopened(self):
        finished = live_match(MatchCategory.Eliminator)
        finished.status = MatchStatus.Played.value
        # A stored result is not re-judged when the stream only moves on.
        finished.outcome = MatchOutcome.NotDecided.value
        validate_lifecycle_update(finished, {"is_concluded": True})
        validate_lifecycle_update(finished, {"is_concluded": False})

        for status in (MatchStatus.Scheduled.value, MatchStatus.InProgress.value):
            unfinished = live_match(MatchCategory.Final)
            unfinished.status = status
            with self.assertRaises(HTTPException) as raised:
                validate_lifecycle_update(unfinished, {"is_concluded": True})
            self.assertIn("finished match", raised.exception.detail)

    def test_repository_records_and_clears_the_completion_stamp(self):
        executed = []

        class FakeCursor:
            def execute(self, sql, params=None):
                executed.append(" ".join(sql.split()))

            def fetchone(self):
                return {
                    "Id": 7, "Team1": 1, "Team2": 2, "ScheduledDate": date(2026, 11, 21),
                    "Duration": None, "Extra": None, "GoldenStrike": 0, "Category": 3,
                    "Status": 3, "SeasonId": 3, "NetPoints": None, "Outcome": 1, "Order": 4,
                    "TossOutcome": 1, "ConcludedAt": None,
                }

        class FakeDb:
            def cursor(self, dictionary=False):
                return FakeCursor()

            def commit(self):
                pass

        repo = MatchRepository(FakeDb())
        repo.update(7, MatchUpdateRequest(status=MatchStatus.InProgress.value))
        self.assertTrue(
            any("SET ConcludedAt = SYSUTCDATETIME()" in sql and "ConcludedAt IS NULL" in sql for sql in executed)
        )
        executed.clear()
        repo.update(7, MatchUpdateRequest(is_concluded=True))
        self.assertTrue(any("ConcludedAt = COALESCE(ConcludedAt, SYSUTCDATETIME())" in sql for sql in executed))
        executed.clear()
        repo.update(7, MatchUpdateRequest(is_concluded=False))
        self.assertTrue(any("ConcludedAt = NULL" in sql for sql in executed))


def played(category, **overrides):
    """A live knockout match that is being completed."""
    update = {
        "status": MatchStatus.Played.value,
        "duration": REGULATION_SECONDS,
        "extra": None,
        "outcome": MatchOutcome.NotDecided.value,
    }
    update.update(overrides)
    return live_match(category), update


class KnockoutScorecardRuleTests(unittest.TestCase):
    def reject(self, match, update, scores, fragment, **kwargs):
        with self.assertRaises(HTTPException) as raised:
            validate_lifecycle_update(match, update, scores=scores, **kwargs)
        self.assertIn(fragment, raised.exception.detail)

    def test_both_teams_on_nine_cannot_be_recorded_in_a_knockout_match(self):
        match, update = played(MatchCategory.Final, outcome=MatchOutcome.Team1Win.value, net_points=0)
        self.reject(match, update, (9, 9), "Both teams cannot", colour_cleared=True)
        self.assertTrue(both_colours_cleared((9, 9)))
        self.assertFalse(both_colours_cleared((9, 8)))

    def test_a_level_knockout_scorecard_cannot_name_a_winner_without_a_golden_strike(self):
        match, update = played(MatchCategory.Eliminator, extra=EXTRA_SECONDS, outcome=MatchOutcome.Team1Win.value)
        self.reject(match, update, (5, 5), "Golden Strike")

    def test_a_level_knockout_scorecard_can_be_recorded_as_a_tie_after_either_choice(self):
        for extra in (None, EXTRA_SECONDS):
            with self.subTest(extra=extra):
                match, update = played(MatchCategory.Qualifier2, extra=extra)
                validate_lifecycle_update(match, update, scores=(4, 4))

    def test_a_level_knockout_scorecard_goes_to_a_golden_strike_after_extra_time(self):
        match, update = played(
            MatchCategory.Final,
            extra=EXTRA_SECONDS,
            golden_strike=True,
            outcome=MatchOutcome.Team2Win.value,
        )
        validate_lifecycle_update(match, update, scores=(6, 6))

    def test_a_golden_strike_needs_a_level_scorecard(self):
        match, update = played(
            MatchCategory.Final,
            extra=EXTRA_SECONDS,
            golden_strike=True,
            outcome=MatchOutcome.Team1Win.value,
        )
        self.reject(match, update, (6, 5), "only when the scorecard is level")

    def test_the_result_has_to_follow_the_scorecard(self):
        match, update = played(MatchCategory.Final, outcome=MatchOutcome.Team1Win.value, net_points=2)
        validate_lifecycle_update(match, update, scores=(7, 5))
        self.reject(match, update, (5, 7), "leads the scorecard")
        tied_update = dict(update, outcome=MatchOutcome.NotDecided.value)
        self.reject(match, tied_update, (7, 5), "leads the scorecard")

    def test_extra_time_starts_only_when_the_scorecard_is_level(self):
        match = live_match(MatchCategory.Final)
        match.extra_started_at = None
        validate_lifecycle_update(match, {"extra": 0}, scores=(3, 3))
        self.reject(match, {"extra": 0}, (4, 3), "level after regulation")
        self.reject(match, {"extra": 0}, (9, 3), "cleared its 9 coins")

    def test_golden_strike_can_be_chosen_live_only_after_extra_time_with_a_level_scorecard(self):
        match = live_match(MatchCategory.Final)
        match.extra_started_at = None
        self.reject(match, {"golden_strike": True}, (3, 3), "after extra time has been played")
        match.extra_started_at = "2026-11-22T10:00:00"
        validate_lifecycle_update(match, {"golden_strike": True}, scores=(3, 3))
        self.reject(match, {"golden_strike": True}, (4, 3), "scorecard is level")
        league = live_match(MatchCategory.League)
        self.reject(league, {"golden_strike": True}, (3, 3), "knockout")

    def test_league_results_are_not_judged_against_the_knockout_rules(self):
        match, update = played(MatchCategory.League, outcome=MatchOutcome.NotDecided.value)
        validate_lifecycle_update(match, update, scores=(9, 9))


class KnockoutStateTests(unittest.TestCase):
    start = datetime(2026, 11, 22, 10, 0, tzinfo=timezone.utc)

    def state(self, scores, now_seconds, **kwargs):
        category = kwargs.pop("category", MatchCategory.Final.value)
        status = kwargs.pop("status", MatchStatus.InProgress.value)
        return knockout_state(
            category=category,
            status=status,
            scores=scores,
            started_at=kwargs.pop("started_at", self.start),
            now=self.start + timedelta(seconds=now_seconds),
            **kwargs,
        )

    def test_nothing_is_asked_during_regulation(self):
        self.assertIsNone(self.state((4, 4), REGULATION_SECONDS - 1)["decision"])

    def test_a_level_match_asks_about_extra_time_when_regulation_ends(self):
        state = self.state((4, 4), REGULATION_SECONDS)
        self.assertTrue(state["level"])
        self.assertEqual(state["decision"], "extra_time")

    def test_a_match_with_a_leader_asks_nothing(self):
        state = self.state((5, 4), REGULATION_SECONDS + 60)
        self.assertFalse(state["level"])
        self.assertIsNone(state["decision"])

    def test_a_level_match_asks_about_a_golden_strike_when_extra_time_ends(self):
        extra_start = self.start + timedelta(seconds=REGULATION_SECONDS)
        during = self.state((4, 4), REGULATION_SECONDS + EXTRA_SECONDS - 1, extra_started_at=extra_start)
        self.assertIsNone(during["decision"])
        over = self.state((4, 4), REGULATION_SECONDS + EXTRA_SECONDS, extra_started_at=extra_start)
        self.assertEqual(over["decision"], "golden_strike")

    def test_a_chosen_golden_strike_is_not_asked_again(self):
        extra_start = self.start + timedelta(seconds=REGULATION_SECONDS)
        state = self.state(
            (4, 4), REGULATION_SECONDS + EXTRA_SECONDS + 5, extra_started_at=extra_start, golden_strike=True
        )
        self.assertIsNone(state["decision"])

    def test_league_matches_and_unscored_matches_ask_nothing(self):
        self.assertIsNone(self.state((4, 4), REGULATION_SECONDS, category=MatchCategory.League.value)["decision"])
        self.assertIsNone(self.state(None, REGULATION_SECONDS)["decision"])

    def test_a_finished_knockout_match_with_no_winner_is_tied(self):
        tied = self.state((4, 4), 0, status=MatchStatus.Played.value, outcome=MatchOutcome.NotDecided.value)
        self.assertTrue(tied["tied"])
        won = self.state((5, 4), 0, status=MatchStatus.Played.value, outcome=MatchOutcome.Team1Win.value)
        self.assertFalse(won["tied"])
        golden = self.state(
            (4, 4), 0, status=MatchStatus.Played.value, outcome=MatchOutcome.Team1Win.value, golden_strike=True
        )
        self.assertFalse(golden["tied"])


class ScorecardSaveTests(unittest.TestCase):
    """The scorecard itself refuses both teams on 9 in a knockout match."""

    def service(self):
        class Repo:
            db = None

            def players_on_match_teams(self, match_id):
                return [{"PlayerId": 1, "TeamId": 10}, {"PlayerId": 2, "TeamId": 20}]

            def player_coin_lines(self, match_id):
                return []

        return MatchService(Repo())

    @staticmethod
    def line(player_id, own, opponent=0):
        return SimpleNamespace(
            player_id=player_id, coins_pocketed=own, opponent_coins_pocketed=opponent, coins_fined=0
        )

    def test_both_colours_cleared_is_refused_in_a_knockout_match(self):
        service = self.service()
        stats = [self.line(1, 9), self.line(2, 9)]
        for category in (MatchCategory.Eliminator, MatchCategory.Final):
            with self.subTest(category=category), self.assertRaises(HTTPException) as raised:
                service._validate_coin_counts(1, stats, category.value)
            self.assertIn("Both teams cannot be on 9", raised.exception.detail)

    def test_both_colours_cleared_is_not_judged_outside_knockout_matches(self):
        self.service()._validate_coin_counts(1, [self.line(1, 9), self.line(2, 9)], MatchCategory.League.value)

    def test_one_cleared_colour_is_fine_in_a_knockout_match(self):
        self.service()._validate_coin_counts(1, [self.line(1, 9), self.line(2, 8)], MatchCategory.Final.value)

    def test_coins_taken_from_the_other_colour_count_toward_nine(self):
        # Each team pocketed 5 of its own colour and 4 of the other's: both colours are on 5 + 4 = 9.
        service = self.service()
        stats = [self.line(1, 5, opponent=4), self.line(2, 5, opponent=4)]
        with self.assertRaises(HTTPException):
            service._validate_coin_counts(1, stats, MatchCategory.Final.value)


class ScorecardScoreTests(unittest.TestCase):
    def test_a_colour_counts_own_coins_less_fines_plus_the_coins_the_other_team_took(self):
        scores = colour_scores(
            {
                "a": {"own": 5, "opponent": 1, "fines": 2},
                "b": {"own": 4, "opponent": 2, "fines": 0},
            }
        )
        self.assertEqual(scores, {"a": 3 + 2, "b": 4 + 1})

    def test_a_fine_that_cannot_be_paid_returns_nothing(self):
        scores = colour_scores({"a": {"own": 1, "opponent": 0, "fines": 4}, "b": {"own": 0, "opponent": 0, "fines": 0}})
        self.assertEqual(scores["a"], 0)


class FakeSurrenderDb:
    def __init__(self, row, participant_count=6, league_table=None, knockout_rows=None):
        self.row = dict(row) if row is not None else None
        self.participant_count = participant_count
        self.league_table = league_table or []
        self.knockout_rows = list(knockout_rows or [])
        self.executed: list[tuple[str, tuple | None]] = []
        self.committed = 0

    def cursor(self, dictionary=False):
        db = self

        class Cursor:
            lastrowid = 99

            def execute(self, sql, params=None):
                normalized = " ".join(sql.split())
                db.executed.append((normalized, params))
                if normalized.startswith("UPDATE tblMatches") and db.row is not None:
                    if "SurrenderedBy = %s" in normalized and params:
                        status, outcome, net_points, surrendered_by, _ = params
                        db.row["Status"] = status
                        db.row["Outcome"] = outcome
                        db.row["NetPoints"] = net_points
                        db.row["SurrenderedBy"] = surrendered_by
                        db.row["CompletedAt"] = db.row.get("CompletedAt") or datetime(
                            2026, 11, 22, 12, 0, tzinfo=timezone.utc
                        )
                    elif "SurrenderedBy = NULL" in normalized and params:
                        status, outcome, toss, _ = params
                        db.row.update(
                            Status=status,
                            Outcome=outcome,
                            TossOutcome=toss,
                            NetPoints=None,
                            Duration=None,
                            Extra=None,
                            GoldenStrike=0,
                            SurrenderedBy=None,
                            ReadyAt=None,
                            StartedAt=None,
                            ExtraStartedAt=None,
                            CompletedAt=None,
                            ConcludedAt=None,
                        )
                self._last_sql = normalized

            def fetchone(self):
                sql = getattr(self, "_last_sql", "")
                if "FROM tblMatches WHERE Id = %s" in sql:
                    return dict(db.row) if db.row is not None else None
                if "COUNT(*) AS ParticipantCount" in sql:
                    return {"ParticipantCount": db.participant_count}
                if "TotalLeagueMatches" in sql:
                    return {"TotalLeagueMatches": 15, "PendingLeagueMatches": 0}
                if "PlayoffDate" in sql:
                    return {"PlayoffDate": date(2026, 12, 27)}
                if "NextOrder" in sql:
                    return {"NextOrder": 20}
                if "PendingCount" in sql:
                    return {"PendingCount": 0}
                if "SELECT TOP (1) Id, Status, Team1, Team2, Outcome, [Order]" in sql:
                    return None
                return dict(db.row) if db.row is not None else None

            def fetchall(self):
                sql = getattr(self, "_last_sql", "")
                if "usp_GetLeagueTable" in sql:
                    return list(db.league_table)
                if "Category IN (%s, %s, %s, %s)" in sql:
                    rows = list(db.knockout_rows)
                    if db.row and db.row.get("Category") in (2, 3, 4, 5):
                        rows = [r for r in rows if r["Id"] != db.row["Id"]] + [dict(db.row)]
                    return rows
                return []

            def nextset(self):
                return False

        return Cursor()

    def commit(self):
        self.committed += 1


def _match_row(**overrides) -> dict:
    row = {
        "Id": 7,
        "Team1": 10,
        "Team2": 20,
        "ScheduledDate": date(2026, 11, 21),
        "Duration": None,
        "Extra": None,
        "GoldenStrike": 0,
        "Category": MatchCategory.League.value,
        "Status": MatchStatus.Scheduled.value,
        "SeasonId": 3,
        "NetPoints": None,
        "Outcome": MatchOutcome.NotDecided.value,
        "Order": 4,
        "TossOutcome": MatchOutcome.NotDecided.value,
        "SurrenderedBy": None,
        "ReadyAt": None,
        "StartedAt": None,
        "ExtraStartedAt": None,
        "CompletedAt": None,
        "ConcludedAt": None,
    }
    row.update(overrides)
    return row


class MatchSurrenderTests(unittest.TestCase):
    def test_surrender_returns_404_when_match_does_not_exist(self):
        db = FakeSurrenderDb(None)
        service = MatchService(MatchRepository(db))
        with self.assertRaises(HTTPException) as raised:
            service.surrender(999, MatchSurrenderRequest(team_id=10))
        self.assertEqual(raised.exception.status_code, 404)

    def test_surrender_rejects_invalid_or_missing_teams_with_400(self):
        for row, bad_team in (
            (_match_row(Team1=10, Team2=20), 30),
            (_match_row(Team1=None, Team2=20, Category=MatchCategory.Final.value), 20),
            (_match_row(Team1=10, Team2=None, Category=MatchCategory.Final.value), 10),
            (_match_row(Team1=None, Team2=None, Category=MatchCategory.Eliminator.value), 10),
        ):
            with self.subTest(team1=row["Team1"], team2=row["Team2"], bad_team=bad_team):
                db = FakeSurrenderDb(row)
                service = MatchService(MatchRepository(db))
                with self.assertRaises(HTTPException) as raised:
                    service.surrender(7, MatchSurrenderRequest(team_id=bad_team))
                self.assertEqual(raised.exception.status_code, 400)
                self.assertEqual(db.committed, 0)

    def test_surrender_rejects_already_played_match_without_overwriting_result(self):
        row = _match_row(
            Status=MatchStatus.Played.value,
            Outcome=MatchOutcome.Team1Win.value,
            NetPoints=5,
            Duration=REGULATION_SECONDS,
        )
        db = FakeSurrenderDb(row)
        service = MatchService(MatchRepository(db))
        with self.assertRaises(HTTPException) as raised:
            service.surrender(7, MatchSurrenderRequest(team_id=10))
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(db.row["Outcome"], MatchOutcome.Team1Win.value)
        self.assertEqual(db.row["NetPoints"], 5)
        self.assertIsNone(db.row["SurrenderedBy"])
        self.assertEqual(db.committed, 0)

    def test_league_surrender_awards_other_team_win_with_zero_net_points_and_syncs_playoffs(self):
        for surrendering_team, expected_outcome, winner_team, loser_team in (
            (10, MatchOutcome.Team2Win.value, 20, 10),
            (20, MatchOutcome.Team1Win.value, 10, 20),
        ):
            with self.subTest(surrendering_team=surrendering_team):
                db = FakeSurrenderDb(_match_row(Category=MatchCategory.League.value), participant_count=1)
                repo = MatchRepository(db)
                synced_seasons: list[int] = []
                repo._sync_playoff_schedule = lambda season_id: synced_seasons.append(season_id)
                service = MatchService(repo)

                result = service.surrender(7, MatchSurrenderRequest(team_id=surrendering_team))
                self.assertEqual(result.status, MatchStatus.Played.value)
                self.assertEqual(result.outcome, expected_outcome)
                self.assertEqual(result.net_points, 0)
                self.assertEqual(result.surrendered_by, surrendering_team)
                self.assertFalse(result.golden_strike)
                self.assertIsNone(result.started_at)
                self.assertIsNotNone(result.completed_at)
                self.assertEqual(synced_seasons, [3])
                self.assertTrue(
                    any("CompletedAt = COALESCE(CompletedAt, SYSUTCDATETIME())" in sql for sql, _ in db.executed)
                )

                # League standings award 2 points to the non-surrendering team and 0 net points.
                records: dict[int, dict] = {}
                apply_league_result(records, 10, 20, result.outcome, result.net_points)
                self.assertEqual(records[winner_team]["points"], 2)
                self.assertEqual(records[winner_team]["net"], 0)
                self.assertEqual(records[loser_team]["points"], 0)
                self.assertEqual(records[loser_team]["net"], 0)

    def test_knockout_and_other_categories_surrender_without_scorecard_and_advance_winner(self):
        for category in (
            MatchCategory.Final,
            MatchCategory.Eliminator,
            MatchCategory.Qualifier1,
            MatchCategory.Qualifier2,
            MatchCategory.Friendly,
            MatchCategory.GoldenStrike,
        ):
            with self.subTest(category=category):
                league_table = [
                    {"TeamId": 1, "Points": 10, "TotalNetPoints": 12, "HeadToHeadWins": 0, "GoldenStrikeWins": 0, "MatchesPlayed": 5},
                    {"TeamId": 10, "Points": 8, "TotalNetPoints": 6, "HeadToHeadWins": 0, "GoldenStrikeWins": 0, "MatchesPlayed": 5},
                    {"TeamId": 20, "Points": 6, "TotalNetPoints": 2, "HeadToHeadWins": 0, "GoldenStrikeWins": 0, "MatchesPlayed": 5},
                ]
                db = FakeSurrenderDb(
                    _match_row(Category=category.value, Team1=10, Team2=20, Order=16),
                    participant_count=6,
                    league_table=league_table,
                )
                repo = MatchRepository(db)
                service = MatchService(repo)

                result = service.surrender(7, MatchSurrenderRequest(team_id=10))
                self.assertEqual(result.status, MatchStatus.Played.value)
                self.assertEqual(result.outcome, MatchOutcome.Team2Win.value)
                self.assertEqual(result.net_points, 0)
                self.assertEqual(result.surrendered_by, 10)
                self.assertFalse(result.golden_strike)
                self.assertIsNone(result.started_at)
                self.assertEqual(repo._knockout_winner(3, db.row), 20)

                if category == MatchCategory.Eliminator:
                    # Eliminator surrender by Team 10 advances Team 20 into the Final alongside #1 seed (Team 1).
                    inserts = [
                        params
                        for sql, params in db.executed
                        if sql.startswith("INSERT INTO tblMatches") and params and params[3] == MatchCategory.Final.value
                    ]
                    self.assertEqual(len(inserts), 1)
                    self.assertEqual((inserts[0][0], inserts[0][1]), (1, 20))

    def test_reset_clears_surrendered_by_along_with_other_result_fields(self):
        db = FakeSurrenderDb(
            _match_row(
                Status=MatchStatus.Played.value,
                Outcome=MatchOutcome.Team1Win.value,
                NetPoints=0,
                SurrenderedBy=20,
                CompletedAt=datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc),
            )
        )
        repo = MatchRepository(db)
        service = MatchService(repo)
        reset_match = service.reset(7)
        self.assertEqual(reset_match.status, MatchStatus.Scheduled.value)
        self.assertEqual(reset_match.outcome, MatchOutcome.NotDecided.value)
        self.assertIsNone(reset_match.net_points)
        self.assertIsNone(reset_match.surrendered_by)
        self.assertIsNone(reset_match.completed_at)
        self.assertTrue(any("SurrenderedBy = NULL" in sql for sql, _ in db.executed))

    def test_schedule_repository_includes_surrendered_by_and_winner(self):
        fixture_row = {
            "Id": 7,
            "SeasonId": 3,
            "Order": 1,
            "Category": MatchCategory.League.value,
            "Status": MatchStatus.Played.value,
            "ScheduledDate": date(2026, 11, 21),
            "Team1": 10,
            "Team2": 20,
            "Team1Name": "Alpha",
            "Team2Name": "Beta",
            "Outcome": MatchOutcome.Team1Win.value,
            "NetPoints": 0,
            "GoldenStrike": 0,
            "TossOutcome": MatchOutcome.NotDecided.value,
            "SurrenderedBy": 20,
            "StartedAt": None,
            "ExtraStartedAt": None,
            "Duration": None,
            "Extra": None,
        }

        class ScheduleFakeDb:
            def cursor(self, dictionary=False):
                class C:
                    def execute(self, sql, params=None):
                        self.sql = " ".join(sql.split())

                    def fetchall(self):
                        if "t1.Name AS Team1Name" in self.sql:
                            return [dict(fixture_row)]
                        if "FROM tblMatches WHERE Void = 0 AND Status = %s" in self.sql:
                            return [dict(fixture_row)]
                        if "FROM tblSeasonsTeams" in self.sql:
                            return [{"TeamId": 10}, {"TeamId": 20}]
                        return []

                return C()

        schedule = ScheduleRepository(ScheduleFakeDb()).get_schedule(3)
        self.assertEqual(len(schedule.matches), 1)
        match = schedule.matches[0]
        self.assertEqual(match.surrendered_by, 20)
        self.assertEqual(match.winner_team_id, 10)
        self.assertEqual(match.net_points, 0)
        self.assertEqual(match.rank_changes[0].team_id, 10)
        self.assertEqual(match.rank_changes[0].points, 2)
        self.assertEqual(match.rank_changes[0].net, 0)

    def test_notify_summary_describes_surrender_and_awarded_winner_instead_of_won_by_zero(self):
        team2_surrendered = {
            "status": 3,
            "outcome": 1,
            "net_points": 0,
            "team1_id": 10,
            "team2_id": 20,
            "team1_name": "Ghoshpara Strikers",
            "team2_name": "Sasthitala Smashers",
            "surrendered_by": 20,
        }
        text1 = summary(team2_surrendered)
        self.assertIn("Sasthitala Smashers surrendered", text1)
        self.assertIn("Ghoshpara Strikers awarded the match", text1)
        self.assertNotIn("won by 0", text1)

        team1_surrendered = {
            **team2_surrendered,
            "outcome": 2,
            "surrendered_by": 10,
        }
        text2 = summary(team1_surrendered)
        self.assertIn("Ghoshpara Strikers surrendered", text2)
        self.assertIn("Sasthitala Smashers awarded the match", text2)
        self.assertNotIn("won by 0", text2)

    def test_widget_snapshots_and_match_route_include_surrendered_by(self):
        from controllers.match_controller import MatchController
        from routes import match_routes
        from services.widget_service import WidgetSnapshots

        class Source:
            def match(self, match_id):
                return {
                    "id": match_id,
                    "season_id": 3,
                    "order": 1,
                    "scheduled_date": "2026-11-21",
                    "category": MatchCategory.Qualifier1.value,
                    "status": MatchStatus.Played.value,
                    "outcome": MatchOutcome.Team1Win.value,
                    "net_points": 0,
                    "duration": None,
                    "extra": None,
                    "golden_strike": False,
                    "toss_outcome": 3,
                    "surrendered_by": 20,
                    "team1": 10,
                    "team2": 20,
                }

            def stats(self, match_id):
                return []

            def teams(self):
                return {10: {"name": "Alpha", "logo_url": None}, 20: {"name": "Beta", "logo_url": None}}

            def team_roster(self, season_id, team_id):
                return []

            def season(self, season_id):
                return {"id": season_id, "name": "Season 3"}

            def season_matches(self, season_id):
                return [self.match(7)]

            def knockout(self, season_id):
                return {
                    "format": "eliminator",
                    "slots": [
                        {
                            "key": "eliminator",
                            "label": "Eliminator",
                            "sources": ["#2", "#3"],
                            "match_id": 7,
                            "status": 3,
                            "outcome": 1,
                            "net_points": 0,
                            "surrendered_by": 20,
                            "team1_id": 10,
                            "team2_id": 20,
                            "winner_id": 10,
                            "tied": False,
                        }
                    ],
                }

        snap = WidgetSnapshots(Source()).build("scorecard", 7, None)
        self.assertEqual(snap["match"]["surrendered_by"], 20)
        flow = WidgetSnapshots(Source()).build("season_flow", None, 3)
        self.assertEqual(flow["matches"][0]["surrendered_by"], 20)
        self.assertEqual(flow["knockout"]["slots"][0]["surrendered_by"], 20)

        db = FakeSurrenderDb(_match_row(Category=MatchCategory.League.value), participant_count=1)
        controller = MatchController(MatchService(MatchRepository(db)))
        response = match_routes.surrender(7, MatchSurrenderRequest(team_id=20), db=None, controller=controller)
        self.assertTrue(response.success)
        self.assertEqual(response.data.surrendered_by, 20)
        self.assertEqual(response.data.outcome, MatchOutcome.Team1Win.value)
        self.assertEqual(response.data.net_points, 0)

    def test_completed_league_match_rank_changes_keep_queen_outcome_and_net_points(self):
        fixture_row = {
            "Id": 11,
            "SeasonId": 3,
            "Order": 1,
            "Category": MatchCategory.League.value,
            "Status": MatchStatus.Played.value,
            "ScheduledDate": date(2026, 12, 27),
            "Team1": 10,
            "Team2": 20,
            "Team1Name": "Alpha",
            "Team2Name": "Beta",
            "Outcome": MatchOutcome.Team1Win.value,
            "NetPoints": 1,
            "GoldenStrike": 0,
            "TossOutcome": 1,
            "SurrenderedBy": None,
            "StartedAt": None,
            "ExtraStartedAt": None,
            "Duration": REGULATION_SECONDS,
            "Extra": None,
        }
        # Scorecard shows 5 coins each (level on white/black coins), while saved result has Team 1 winning +1 via Queen
        stat_rows = [
            {
                "MatchId": 11,
                "PlayerId": 101,
                "FirstName": "A",
                "LastName": "One",
                "AvatarUrl": None,
                "RosterTeamId": 10,
                "CoinsPocketed": 5,
                "OpponentCoinsPocketed": 0,
                "SingleFines": 0,
                "DoubleFines": 0,
                "CoinsFined": 0,
                "StrikersPocketed": 0,
            },
            {
                "MatchId": 11,
                "PlayerId": 201,
                "FirstName": "B",
                "LastName": "One",
                "AvatarUrl": None,
                "RosterTeamId": 20,
                "CoinsPocketed": 5,
                "OpponentCoinsPocketed": 0,
                "SingleFines": 0,
                "DoubleFines": 0,
                "CoinsFined": 0,
                "StrikersPocketed": 0,
            },
        ]

        class QueenScheduleDb:
            def cursor(self, dictionary=False):
                class C:
                    def execute(self, sql, params=None):
                        self.sql = " ".join(sql.split())

                    def fetchall(self):
                        if "t1.Name AS Team1Name" in self.sql:
                            return [dict(fixture_row)]
                        if "FROM tblMatches WHERE Void = 0 AND Status = %s" in self.sql:
                            return [dict(fixture_row)]
                        if "FROM tblMatchStats" in self.sql:
                            return [dict(r) for r in stat_rows]
                        if "FROM tblSeasonsTeams" in self.sql:
                            return [{"TeamId": 10}, {"TeamId": 20}]
                        return []

                return C()

        schedule = ScheduleRepository(QueenScheduleDb()).get_schedule(3)
        match = schedule.matches[0]
        self.assertEqual(match.rank_changes[0].team_id, 10)
        self.assertEqual(match.rank_changes[0].points, 2)
        self.assertEqual(match.rank_changes[0].net, 1)
        self.assertEqual(match.rank_changes[1].team_id, 20)
        self.assertEqual(match.rank_changes[1].points, 0)
        self.assertEqual(match.rank_changes[1].net, -1)

    def test_qualifier_placeholder_matches_allow_tbd_teams(self):
        from schemas.match_schema import MatchCreateRequest

        for cat in (
            MatchCategory.Final,
            MatchCategory.Eliminator,
            MatchCategory.Qualifier1,
            MatchCategory.Qualifier2,
        ):
            req = MatchCreateRequest(
                team1=None,
                team2=None,
                scheduled_date=date(2026, 12, 27),
                category=cat,
                status=MatchStatus.Scheduled,
                order=10,
                season_id=3,
                outcome=MatchOutcome.NotDecided,
            )
            self.assertIsNone(req.team1)
            self.assertIsNone(req.team2)

    def test_reset_and_soft_delete_resync_playoff_schedule(self):
        class StubDb:
            def __init__(self):
                self.commits = 0

            def cursor(self, dictionary=False):
                class C:
                    rowcount = 1

                    def execute(self, sql, params=None):
                        pass

                    def fetchone(self):
                        return None

                    def fetchall(self):
                        return []

                return C()

            def commit(self):
                self.commits += 1

        synced = []
        repo = MatchRepository(StubDb())
        repo.get_by_id = lambda mid: SimpleNamespace(
            id=mid, season_id=3, category=MatchCategory.Eliminator.value, status=MatchStatus.Played.value
        )
        repo._sync_playoff_schedule = lambda sid: synced.append(sid)

        repo.reset(7)
        self.assertEqual(synced, [3])

        repo.soft_delete(7)
        self.assertEqual(synced, [3, 3])

    def test_undo_ready_clears_saved_match_lineup_and_toss(self):
        executed = []

        class StubDb:
            def cursor(self, dictionary=False):
                class C:
                    rowcount = 1

                    def execute(self, sql, params=None):
                        executed.append((" ".join(sql.split()), params))

                    def fetchone(self):
                        return None

                    def fetchall(self):
                        return []

                return C()

            def commit(self):
                pass

        repo = MatchRepository(StubDb())
        repo.get_by_id = lambda mid: SimpleNamespace(
            id=mid, season_id=3, category=MatchCategory.League.value, status=MatchStatus.Scheduled.value
        )

        repo.update(7, MatchUpdateRequest(is_ready=False))
        self.assertTrue(
            any("DELETE FROM tblMatchPlayers WHERE MatchId = %s" in sql and params == (7,) for sql, params in executed),
            f"Expected DELETE FROM tblMatchPlayers on undo ready, got: {executed}",
        )
        self.assertTrue(
            any(
                "ReadyAt = NULL" in sql
                and "TossOutcome = %s" in sql
                and params == (MatchOutcome.NotDecided.value, 7)
                for sql, params in executed
            ),
            f"Expected TossOutcome reset to NotDecided on undo ready, got: {executed}",
        )


