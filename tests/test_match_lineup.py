import unittest
from datetime import date
from types import SimpleNamespace

from fastapi import HTTPException

from enums.match_status import MatchStatus
from schemas.match_schema import MatchLineupRequest, MatchUpdateRequest
from services.match_service import MatchService


def match(status=MatchStatus.Scheduled.value):
    return SimpleNamespace(
        id=9,
        team1=10,
        team2=20,
        season_id=1,
        status=status,
        category=1,
        scheduled_date=date(2026, 12, 27),
        outcome=3,
        duration=None,
        extra=None,
        golden_strike=False,
    )


class FakeDb:
    def cursor(self, dictionary=False):
        class Cursor:
            def execute(self, sql, params=None):
                pass

            def fetchone(self):
                return None

        return Cursor()


class Repository:
    """Rosters: team 10 has three players, team 20 has two."""

    def __init__(self):
        self.db = FakeDb()
        self.lineup = {}
        self.replaced = None

    def get_by_id(self, match_id):
        return match()

    def get_match_roster_players(self, match_id):
        return [
            {"PlayerId": 1, "TeamId": 10},
            {"PlayerId": 2, "TeamId": 10},
            {"PlayerId": 3, "TeamId": 10},
            {"PlayerId": 4, "TeamId": 20},
            {"PlayerId": 5, "TeamId": 20},
        ]

    def get_lineup(self, match_id):
        return [
            {"TeamId": team_id, "PlayerId": player_id}
            for team_id, player_ids in self.lineup.items()
            for player_id in player_ids
        ]

    def replace_lineup(self, match_id, selections):
        self.replaced = selections
        self.lineup = dict(selections)
        return self.get_lineup(match_id)

    def players_on_match_teams(self, match_id):
        if not self.lineup:
            return self.get_match_roster_players(match_id)
        return [
            row
            for row in self.get_match_roster_players(match_id)
            if row["PlayerId"] in self.lineup.get(row["TeamId"], [])
        ]

    def player_coin_lines(self, match_id):
        return []

    def update(self, match_id, request):
        return match(status=MatchStatus.InProgress.value)


def lineup_request(team10=(1, 3), team20=(4, 5)):
    return MatchLineupRequest(
        teams=[
            {"team_id": 10, "player_ids": list(team10)},
            {"team_id": 20, "player_ids": list(team20)},
        ]
    )


class TestMatchLineup(unittest.TestCase):
    def test_the_playing_two_can_be_confirmed_for_a_team_with_a_bench(self):
        repository = Repository()
        saved = MatchService(repository).save_lineup(9, lineup_request())
        self.assertEqual(repository.replaced, {10: [1, 3], 20: [4, 5]})
        by_team = {team.team_id: team.player_ids for team in saved.teams}
        self.assertEqual(by_team, {10: [1, 3], 20: [4, 5]})

    def test_exactly_two_players_are_required_per_team(self):
        with self.assertRaises(HTTPException) as raised:
            MatchService(Repository()).save_lineup(9, lineup_request(team10=(1, 2, 3)))
        self.assertIn("Exactly two", raised.exception.detail)

    def test_a_bench_choice_must_be_on_that_teams_roster(self):
        with self.assertRaises(HTTPException) as raised:
            MatchService(Repository()).save_lineup(9, lineup_request(team10=(1, 4)))
        self.assertIn("roster", raised.exception.detail)

    def test_a_lineup_cannot_change_once_the_match_has_started(self):
        repository = Repository()
        repository.get_by_id = lambda match_id: match(status=MatchStatus.InProgress.value)
        with self.assertRaises(HTTPException) as raised:
            MatchService(repository).save_lineup(9, lineup_request())
        self.assertIn("before the match starts", raised.exception.detail)

    def test_a_match_cannot_start_until_a_team_with_a_bench_confirms_its_two(self):
        service = MatchService(Repository())
        with self.assertRaises(HTTPException) as raised:
            service.update(9, MatchUpdateRequest(status=MatchStatus.InProgress.value, toss_outcome=1))
        self.assertIn("Confirm which two players", raised.exception.detail)

    def test_a_match_starts_once_the_playing_two_are_confirmed(self):
        repository = Repository()
        repository.lineup = {10: [2, 3], 20: [4, 5]}
        updated = MatchService(repository).update(
            9, MatchUpdateRequest(status=MatchStatus.InProgress.value, toss_outcome=1)
        )
        self.assertEqual(updated.status, MatchStatus.InProgress.value)

    def test_a_team_of_exactly_two_needs_no_lineup_to_start(self):
        repository = Repository()
        repository.get_match_roster_players = lambda match_id: [
            {"PlayerId": 1, "TeamId": 10},
            {"PlayerId": 2, "TeamId": 10},
            {"PlayerId": 4, "TeamId": 20},
            {"PlayerId": 5, "TeamId": 20},
        ]
        updated = MatchService(repository).update(
            9, MatchUpdateRequest(status=MatchStatus.InProgress.value, toss_outcome=1)
        )
        self.assertEqual(updated.status, MatchStatus.InProgress.value)

    def test_a_bench_player_is_refused_on_the_scorecard(self):
        repository = Repository()
        repository.lineup = {10: [1, 3], 20: [4, 5]}
        service = MatchService(repository)
        stat = SimpleNamespace(
            player_id=2,
            coins_pocketed=0,
            opponent_coins_pocketed=0,
            single_fines=0,
            double_fines=0,
            strikers_pocketed=0,
            coins_fined=0,
            shots_taken=0,
        )
        request = SimpleNamespace(stats=[stat])
        with self.assertRaises(HTTPException) as raised:
            service.upsert_stats(9, request)
        self.assertIn("must belong to one of the two teams", raised.exception.detail)


if __name__ == "__main__":
    unittest.main()
