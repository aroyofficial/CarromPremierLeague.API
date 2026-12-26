from datetime import date

from repositories.season_repository import SeasonRepository, arrange_standings, show_placeholder_table
from schemas.season_schema import LeagueTableStanding, SeasonResponse


def standing(team_id, team_name, played=0, points=0, net_points=0):
    return LeagueTableStanding(
        team_id=team_id,
        team_name=team_name,
        matches_played=played,
        wins=0,
        points=points,
        net_points=net_points,
        head_to_head_wins=0,
    )


class TestPlaceholderTable:
    def test_future_season_with_no_results_stays_blank(self):
        assert show_placeholder_table(date(2026, 12, 27), date(2026, 11, 13), 0) is True

    def test_completed_match_updates_the_table_before_the_start_date(self):
        assert show_placeholder_table(date(2026, 12, 27), date(2026, 11, 13), 2) is False

    def test_started_season_uses_recorded_results(self):
        assert show_placeholder_table(date(2026, 1, 25), date(2026, 11, 13), 0) is False

    def test_missing_start_date_uses_recorded_results(self):
        assert show_placeholder_table(None, date(2026, 11, 13), 0) is False


class TestArrangeStandings:
    def test_no_results_are_alphabetical_and_keep_every_team(self):
        rows = arrange_standings([
            standing(2, "Sasthitala Smashers"),
            standing(1, "Dum Dum Diamonds"),
            standing(3, "Nischinda Ninjas"),
        ])
        assert [row.team_name for row in rows] == [
            "Dum Dum Diamonds",
            "Nischinda Ninjas",
            "Sasthitala Smashers",
        ]

    def test_unplayed_teams_stay_on_a_table_that_has_results(self):
        rows = arrange_standings([
            standing(1, "Dum Dum Diamonds", played=1, points=2, net_points=5),
            standing(2, "Nischinda Ninjas"),
        ])
        assert [row.team_name for row in rows] == ["Dum Dum Diamonds", "Nischinda Ninjas"]
        assert rows[1].matches_played == 0


class _FakeCursor:
    def __init__(self, sp_rows=None, season_status=1, rowcount=1):
        self._sp_rows = sp_rows or []
        self._season_status = season_status
        self._stage = 0
        self.rowcount = rowcount
        self.executed = []

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def fetchall(self):
        return list(self._sp_rows)

    def nextset(self):
        if self._stage == 0:
            self._stage = 1
            return True
        return False

    def fetchone(self):
        if self._stage == 1:
            return {"SeasonStatus": self._season_status}
        return None

    def close(self):
        pass


class _FakeDb:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0

    def cursor(self, dictionary=False):
        return self._cursor

    def commit(self):
        self.commits += 1


class TestSeasonTeamsTableAndRemoval:
    def test_started_season_with_associated_teams_and_no_matches_keeps_standings(self):
        cursor = _FakeCursor(
            sp_rows=[
                {"TeamId": 2, "TeamName": "Palpara Panthers", "MatchesPlayed": 0, "Wins": 0, "Draws": 0, "Points": 0, "TotalNetPoints": 0, "HeadToHeadWins": 0, "GoldenStrikeWins": 0, "IsWinner": 0},
                {"TeamId": 1, "TeamName": "Dum Dum Diamonds", "MatchesPlayed": 0, "Wins": 0, "Draws": 0, "Points": 0, "TotalNetPoints": 0, "HeadToHeadWins": 0, "GoldenStrikeWins": 0, "IsWinner": 0},
            ],
            season_status=1,
        )
        repo = SeasonRepository(_FakeDb(cursor))
        repo.get_by_id = lambda season_id: SeasonResponse(
            id=season_id, name="Season 3", start_date=date(2026, 1, 1), end_date=None, show=True
        )
        repo._played_match_count = lambda season_id: 0

        table = repo.get_league_table(3)

        assert table.data_available is True
        assert [row.team_name for row in table.standings] == ["Dum Dum Diamonds", "Palpara Panthers"]

    def test_season_with_no_associated_teams_returns_unavailable(self):
        cursor = _FakeCursor(sp_rows=[], season_status=1)
        repo = SeasonRepository(_FakeDb(cursor))
        repo.get_by_id = lambda season_id: SeasonResponse(
            id=season_id, name="Season 4", start_date=date(2026, 1, 1), end_date=None, show=True
        )
        repo._played_match_count = lambda season_id: 0

        table = repo.get_league_table(4)

        assert table.data_available is False
        assert table.standings == []

    def test_removing_team_from_season_also_voids_its_season_roster(self):
        cursor = _FakeCursor(rowcount=1)
        db = _FakeDb(cursor)
        repo = SeasonRepository(db)

        removed = repo.remove_team(3, 5)

        assert removed is True
        assert db.commits == 1
        assert any("tblSeasonsTeams" in sql for sql, _ in cursor.executed)
        assert any("tblPlayersSeasonsTeams" in sql for sql, _ in cursor.executed)
