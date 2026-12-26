"""Proposed MVP API models. Requires Pydantic 2.x.

These are contracts, not persistence models. Runtime handlers must validate requests.
Pattern format and instrument identifiers must be agreed with the sequencer owner.
"""
from enum import Enum
from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from datetime import datetime

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]
PromptText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
ChallengeTheme = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Identifier = Annotated[str, StringConstraints(min_length=1)]

MIN_PLAYERS = 3
MAX_PLAYERS = 6
MIN_RELAY_CIRCLES = 1
MAX_RELAY_CIRCLES = 3
MAX_CONTRIBUTIONS_PER_CHAIN = 12
SUGGESTION_COUNT = 3
MAX_IDEA_LENGTH = 120

PromptCategory = Literal["song", "creative", "genre", "emotion", "scenario"]
IdeaText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_IDEA_LENGTH)]

class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

class ErrorResponse(APIModel):
    code: str
    detail: str

class GameMode(str, Enum):
    player_created = "player_created"
    ai_secret = "ai_secret"


class GameStatus(str, Enum):
    lobby = "lobby"
    prompt_submission = "prompt_submission"
    composing = "composing"
    transitioning = "transitioning"
    listening = "listening"
    guessing = "guessing"
    guess_reveal = "guess_reveal"
    prompt_reveal = "prompt_reveal"
    voting = "voting"
    finished = "finished"

class CreateSessionRequest(APIModel):
    player_name: Name
    max_players: int = Field(default=MAX_PLAYERS, ge=MIN_PLAYERS, le=MAX_PLAYERS, description="Room capacity. Game needs 3-6 players.")

class JoinSessionRequest(APIModel):
    player_name: Name

class PlayerCredentials(APIModel):
    player_id: Identifier
    player_token: str = Field(description="Secret token sent in X-Player-Token. Never include in shared room state.")

class SessionCreated(PlayerCredentials):
    session_code: str = Field(min_length=4, max_length=4)

class PlayerInfo(APIModel):
    player_id: Identifier
    name: str
    is_host: bool
    is_ready: bool

class SessionState(APIModel):
    session_code: str
    status: GameStatus
    state_version: int = Field(ge=0, description="Monotonic revision for conditional state-changing requests.")
    max_players: int = Field(default=MAX_PLAYERS, ge=MIN_PLAYERS, le=MAX_PLAYERS)
    relay_circles: int = Field(default=1, ge=MIN_RELAY_CIRCLES, le=MAX_RELAY_CIRCLES)
    game_mode: GameMode = GameMode.player_created
    challenge_theme: str | None = None
    current_round: int = Field(ge=0, description="0 before composing; composing rounds are numbered 1..total_rounds.")
    total_rounds: int = Field(ge=0, description="0 before start; relay_circles * player_count after start.")
    players: list[PlayerInfo]
    prompted_player_ids: list[str]
    submitted_player_ids: list[str] = Field(description="Accepted, persisted contributions for the current composing round only.")
    round_deadline: datetime | None = None

class SessionStatus(APIModel):
    session_code: str
    status: GameStatus
    player_count: int = Field(ge=0)
    max_players: int = Field(ge=MIN_PLAYERS, le=MAX_PLAYERS)
    is_full: bool

class ReadyRequest(APIModel):
    is_ready: bool

class StartGameRequest(APIModel):
    expected_state_version: int = Field(ge=0)
    relay_circles: int = Field(default=1, ge=MIN_RELAY_CIRCLES, le=MAX_RELAY_CIRCLES)
    game_mode: GameMode = GameMode.player_created
    challenge_theme: ChallengeTheme | None = None

    @field_validator("challenge_theme", mode="after")
    @classmethod
    def _normalise_theme(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

class SubmitPromptRequest(APIModel):
    prompt: PromptText

class PromptSuggestionsRequest(APIModel):
    mode: Literal["random", "guided"] = Field(default="random", description="guided requires guidance; random does not accept it.")
    category: Literal["any"] | PromptCategory = "any"
    guidance: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    exclude: list[IdeaText] = Field(default=[], max_length=SUGGESTION_COUNT, description="Ideas just shown, to avoid repeating them.")

    @model_validator(mode="after")
    def _match_guidance_to_mode(self):
        if (self.mode == "guided") != bool(self.guidance):
            raise ValueError("Guided mode requires guidance and random mode does not accept it.")
        return self

class PromptIdea(APIModel):
    text: IdeaText
    category: PromptCategory

class PromptSuggestionsResponse(APIModel):
    suggestions: list[PromptIdea] = Field(min_length=SUGGESTION_COUNT, max_length=SUGGESTION_COUNT)
    source: Literal["ai", "fallback"] = Field(description="fallback means ready-made ideas, not AI output.")

class PatternTrack(APIModel):
    instrument: Identifier = Field(description="Agreed sequencer instrument ID, e.g. kick. No audio file required.")
    steps: list[bool] = Field(min_length=16, max_length=16, description="One on/off value for each of the 16 steps.")

class MusicalPattern(APIModel):
    schema_version: Literal["1.0"] = "1.0"
    tempo: float = Field(ge=30, le=300, description="BPM; proposed bounds to agree with the team.")
    step_count: Literal[16] = 16
    tracks: list[PatternTrack] = Field(min_length=1, max_length=16, description="Proposed percussion-only MVP format. Instrument IDs must be unique.")

class PromptAssignment(APIModel):
    kind: Literal["prompt"] = "prompt"
    chain_id: Identifier
    round: Literal[1] = 1
    prompt: str

class PatternAssignment(APIModel):
    kind: Literal["pattern"] = "pattern"
    chain_id: Identifier
    round: int = Field(ge=2)
    previous_version_id: Identifier
    pattern: MusicalPattern

class AssignmentResponse(APIModel):
    assignment: Annotated[Union[PromptAssignment, PatternAssignment], Field(discriminator="kind")]

class SubmitPatternRequest(APIModel):
    chain_id: Identifier
    expected_round: int = Field(ge=1)
    submission_id: Identifier = Field(description="Client-generated unique ID retained across retries; conflicting reuse is rejected.")
    pattern: MusicalPattern

class AdvanceRoundRequest(APIModel):
    expected_round: int = Field(ge=1)
    expected_state_version: int = Field(ge=0)


class PlayAgainRequest(APIModel):
    expected_state_version: int | None = Field(default=None, ge=0)

class StageResult(APIModel):
    version_id: Identifier
    round: int = Field(ge=1)
    player_id: Identifier
    player_name: str
    pattern: MusicalPattern
    automatically_generated: bool = False

class ChainResult(APIModel):
    chain_id: Identifier
    original_prompt: str
    stages: list[StageResult]
    final_version_id: Identifier
    prompt_automatically_generated: bool = False

class RevealResponse(APIModel):
    session_code: str
    chains: list[ChainResult]
