from pydantic import BaseModel, Field, field_serializer, model_validator
from typing import Optional, List
from datetime import date, datetime, timezone

from enums.match_category import MatchCategory
from enums.match_outcome import MatchOutcome
from enums.match_status import MatchStatus


class MatchCreateRequest(BaseModel):
    team1: Optional[int] = None
    team2: Optional[int] = None
    scheduled_date: date
    duration: Optional[int] = None
    extra: Optional[int] = None
    golden_strike: Optional[bool] = None
    category: MatchCategory
    status: MatchStatus
    order: Optional[int]
    season_id: int
    net_points: Optional[int] = None
    outcome: MatchOutcome

    @model_validator(mode="after")
    def validate_teams(self):
        if (
            self.team1 is None
            and self.team2 is None
            and self.category
            in (
                MatchCategory.Final,
                MatchCategory.Eliminator,
                MatchCategory.Qualifier1,
                MatchCategory.Qualifier2,
            )
        ):
            return self
        if self.team1 == self.team2:
            raise ValueError("team1 and team2 cannot be the same")
        return self

class MatchUpdateRequest(BaseModel):
    team1: Optional[int] = None
    team2: Optional[int] = None
    scheduled_date: Optional[date] = None
    duration: Optional[int] = Field(default=None, ge=0)
    extra: Optional[int] = Field(default=None, ge=0)
    golden_strike: Optional[bool] = None
    status: Optional[int] = Field(default=None, ge=1, le=3)
    # Nine coins separate the colours. A league Queen adds one more, so the margin can be 10.
    net_points: Optional[int] = Field(default=None, ge=0, le=10)
    outcome: Optional[int] = Field(default=None, ge=1, le=3)
    toss_outcome: Optional[int] = Field(default=None, ge=1, le=3)
    is_ready: Optional[bool] = None
    # Marks a finished match complete so the stream moves on from its result, or reopens it.
    is_concluded: Optional[bool] = None


class MatchSurrenderRequest(BaseModel):
    team_id: int


class MatchResponse(BaseModel):
    id: int
    team1: Optional[int] = None
    team2: Optional[int] = None
    scheduled_date: date
    duration: Optional[int]
    extra: Optional[int]
    golden_strike: bool
    category: int
    status: int
    season_id: int
    net_points: Optional[int]
    outcome: Optional[int]
    order: int
    toss_outcome: int
    surrendered_by: Optional[int] = None
    ready_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    extra_started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    concluded_at: Optional[datetime] = None

    # SQL Server stores these with SYSUTCDATETIME() and returns them without an offset.
    @field_serializer("ready_at", "started_at", "extra_started_at", "completed_at", "concluded_at")
    def _utc(self, value: Optional[datetime]) -> Optional[str]:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

class MatchOrderResponse(BaseModel):
    order: int


class MatchStatUpsertItem(BaseModel):
    player_id: int = Field(gt=0)
    coins_pocketed: int = Field(default=0, ge=0, le=255)
    opponent_coins_pocketed: int = Field(default=0, ge=0, le=9)
    single_fines: int = Field(default=0, ge=0, le=255)
    double_fines: int = Field(default=0, ge=0, le=255)
    strikers_pocketed: int = Field(default=0, ge=0, le=255)
    coins_fined: int = Field(default=0, ge=0, le=255)
    shots_taken: int = Field(default=0, ge=0, le=255)


class MatchStatsUpsertRequest(BaseModel):
    stats: List[MatchStatUpsertItem] = Field(min_length=1)


class MatchLineupTeamRequest(BaseModel):
    team_id: int = Field(gt=0)
    player_ids: List[int]


class MatchLineupRequest(BaseModel):
    teams: List[MatchLineupTeamRequest] = Field(min_length=1)


class MatchLineupTeamResponse(BaseModel):
    team_id: int
    player_ids: List[int]


class MatchLineupResponse(BaseModel):
    match_id: int
    teams: List[MatchLineupTeamResponse]


class MatchStatResponse(BaseModel):
    match_id: int
    player_id: int
    coins_pocketed: Optional[int]
    opponent_coins_pocketed: int = 0
    single_fines: int = 0
    double_fines: int = 0
    strikers_pocketed: Optional[int]
    coins_fined: Optional[int]
    shots_taken: Optional[int]
