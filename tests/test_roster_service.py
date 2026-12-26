import unittest

from schemas.roster_schema import RosterResponse, TeamRosterPlayer, TeamRosterResponse
from services.roster_service import RosterService


def player(player_id):
    return TeamRosterPlayer(player_id=player_id, first_name="A", last_name="B", avatar_url=None)


class Repository:
    def __init__(self, players, in_season=True):
        self.players = players
        self.in_season = in_season
        self.assigned = None

    def is_team_in_season(self, season_id, team_id):
        return self.in_season

    def get_team_roster(self, season_id, team_id):
        return TeamRosterResponse(team_id=team_id, season_id=season_id, players=self.players)

    def assign_player(self, season_id, team_id, player_id):
        self.assigned = (season_id, team_id, player_id)
        return RosterResponse(id=1, player_id=player_id, season_id=season_id, team_id=team_id)


class TestRosterLimit(unittest.TestCase):
    def test_a_third_player_can_be_assigned(self):
        repository = Repository([player(1), player(2)])
        RosterService(repository).assign_player(1, 2, 3)
        self.assertEqual(repository.assigned, (1, 2, 3))

    def test_a_fourth_player_can_be_assigned(self):
        repository = Repository([player(1), player(2), player(3)])
        RosterService(repository).assign_player(1, 2, 4)
        self.assertEqual(repository.assigned, (1, 2, 4))

    def test_a_player_already_on_the_team_can_stay(self):
        repository = Repository([player(1), player(2)])
        RosterService(repository).assign_player(1, 2, 2)
        self.assertEqual(repository.assigned, (1, 2, 2))

    def test_an_open_place_can_be_filled(self):
        repository = Repository([player(1)])
        RosterService(repository).assign_player(1, 2, 3)
        self.assertEqual(repository.assigned, (1, 2, 3))

    def test_unassociated_team_is_rejected(self):
        from fastapi import HTTPException

        repository = Repository([], in_season=False)
        with self.assertRaises(HTTPException) as raised:
            RosterService(repository).assign_player(1, 99, 3)
        self.assertEqual(raised.exception.status_code, 400)
        self.assertIsNone(repository.assigned)


if __name__ == "__main__":
    unittest.main()
