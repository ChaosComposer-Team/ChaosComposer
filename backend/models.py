"""Proposed MVP API models. Requires Pydantic 2.x.

These are contracts, not persistence models. Runtime handlers must validate requests.
Pattern format and instrument identifiers must be agreed with the sequencer owner.
"""
from enum import Enum
from typing import Annotated, Literal, Union
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator, model_validator, TypeAdapter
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
STEPS_PER_BAR = 16
MIN_BARS = 1
MAX_BARS = 4
MAX_STEPS = STEPS_PER_BAR * MAX_BARS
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
    bars: int = Field(default=MIN_BARS, ge=MIN_BARS, le=MAX_BARS, description="Length of every composition in this game. One bar has 16 steps.")
    prompt_matching: bool = Field(default=True, description="Whether AI rates how well each final chain fits its prompt. The host can change it in the lobby.")
    current_round: int = Field(ge=0, description="0 before composing; composing rounds are numbered 1..total_rounds.")
    total_rounds: int = Field(ge=0, description="0 before start; relay_circles * player_count after start.")
    players: list[PlayerInfo]
    prompted_player_ids: list[str]
    submitted_player_ids: list[str] = Field(description="Accepted, persisted contributions for the current composing round only.")
    guessed_player_ids: list[str] = Field(default_factory=list)
    voted_player_ids: list[str] = Field(default_factory=list)
    round_started_at: datetime | None = Field(default=None, description="Start of the current timed stage. With round_deadline it gives the real stage length.")
    round_deadline: datetime | None = None
    paused_at: datetime | None = Field(default=None, description="Set while the host holds the timer. Every countdown stands still at this moment.")
    server_time: datetime | None = Field(default=None, description="Server clock when this response was created. Never stored.")
    ended_early: bool = False
    abandon_reason: str | None = None

class SessionStatus(APIModel):
    session_code: str
    status: GameStatus
    player_count: int = Field(ge=0)
    max_players: int = Field(ge=MIN_PLAYERS, le=MAX_PLAYERS)
    is_full: bool

class ReadyRequest(APIModel):
    is_ready: bool

class LobbySettingsRequest(APIModel):
    prompt_matching: StrictBool

class StartGameRequest(APIModel):
    expected_state_version: int = Field(ge=0)
    relay_circles: int = Field(default=1, ge=MIN_RELAY_CIRCLES, le=MAX_RELAY_CIRCLES)
    game_mode: GameMode = GameMode.player_created
    challenge_theme: ChallengeTheme | None = None
    bars: int = Field(default=MIN_BARS, ge=MIN_BARS, le=MAX_BARS, strict=True, description="Fixed for the whole game once it starts.")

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
    steps: list[bool] = Field(min_length=STEPS_PER_BAR, max_length=MAX_STEPS, description="One on/off value for each step of the pattern.")

StepCount = Literal[16, 32, 48, 64]


def _check_track_lengths(pattern) -> None:
    if any(len(track.steps) != pattern.step_count for track in pattern.tracks):
        raise ValueError("Every track needs exactly step_count steps")


class MusicalPattern(APIModel):
    schema_version: Literal["1.0"] = "1.0"
    tempo: float = Field(ge=30, le=300, description="BPM; proposed bounds to agree with the team.")
    step_count: StepCount = Field(default=STEPS_PER_BAR, description="16 steps for each bar, 1 to 4 bars.")
    tracks: list[PatternTrack] = Field(min_length=1, max_length=16, description="Proposed percussion-only MVP format. Instrument IDs must be unique.")

    @model_validator(mode="after")
    def equal_lengths(self):
        _check_track_lengths(self)
        return self

MELODIC_INSTRUMENTS = {"bass", "synth", "piano"}
PATTERN_INSTRUMENTS = MELODIC_INSTRUMENTS | {"kick", "snare", "hihat", "clap", "tom"}


# 32 full one-bar rows of the piano roll for each instrument. A full 12-round chain stays below 1 MB.
MAX_NOTES = 512


class MusicalNote(APIModel):
    pitch: int = Field(strict=True, ge=0, le=127, description="MIDI pitch")
    start: int = Field(strict=True, ge=0, le=MAX_STEPS - 1, description="Zero-based sixteenth-note onset")
    duration: int = Field(strict=True, ge=1, le=MAX_STEPS, description="Length in sixteenth-note steps")


class PatternTrackV2(PatternTrack):
    steps: list[Annotated[bool, Field(strict=True)]] = Field(min_length=STEPS_PER_BAR, max_length=MAX_STEPS)
    notes: list[MusicalNote] = Field(max_length=MAX_NOTES)

    @model_validator(mode="after")
    def validate_notes(self):
        self.instrument = self.instrument.strip().lower()
        if self.instrument not in PATTERN_INSTRUMENTS:
            raise ValueError("Unsupported instrument")
        if self.instrument not in MELODIC_INSTRUMENTS:
            if self.notes:
                raise ValueError("Percussion tracks must have empty notes")
            return self
        positions = set()
        for note in self.notes:
            if note.start + note.duration > len(self.steps):
                raise ValueError("Notes must end within the pattern")
            key = (note.pitch, note.start)
            if key in positions:
                raise ValueError("Duplicate note onset and pitch")
            positions.add(key)
        if self.steps != [any(note.start == step for note in self.notes) for step in range(len(self.steps))]:
            raise ValueError("Melodic steps must match note onsets")
        return self


class MusicalPatternV2(APIModel):
    schema_version: Literal["2.0"]
    tempo: float = Field(ge=30, le=300)
    step_count: StepCount = STEPS_PER_BAR
    tracks: list[PatternTrackV2] = Field(min_length=1, max_length=8)
    recordings: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]] = Field(
        default_factory=list, max_length=4, exclude_if=lambda value: not value)


    @model_validator(mode="after")
    def unique_instruments(self):
        _check_track_lengths(self)
        if len(set(self.recordings)) != len(self.recordings):
            raise ValueError("Duplicate recordings")
        instruments = [track.instrument for track in self.tracks]
        if len(set(instruments)) != len(instruments):
            raise ValueError("Duplicate instrument tracks")
        return self


Pattern = Union[MusicalPattern, MusicalPatternV2]
_pattern_adapter = TypeAdapter(Pattern)


def parse_musical_pattern(value):
    return _pattern_adapter.validate_python(value)


class PromptAssignment(APIModel):
    kind: Literal["prompt"] = "prompt"
    chain_id: Identifier
    round: Literal[1] = 1
    prompt: str
    bars: int = Field(default=MIN_BARS, ge=MIN_BARS, le=MAX_BARS, description="Length of the new composition.")

class PatternAssignment(APIModel):
    kind: Literal["pattern"] = "pattern"
    chain_id: Identifier
    round: int = Field(ge=2)
    previous_version_id: Identifier
    pattern: Pattern

class AssignmentResponse(APIModel):
    assignment: Annotated[Union[PromptAssignment, PatternAssignment], Field(discriminator="kind")]

class SubmitPatternRequest(APIModel):
    chain_id: Identifier
    expected_round: int = Field(ge=1)
    submission_id: Identifier = Field(description="Client-generated unique ID retained across retries; conflicting reuse is rejected.")
    pattern: Pattern

class AdvanceRoundRequest(APIModel):
    expected_round: int | None = Field(default=None, ge=1)
    expected_state_version: int = Field(ge=0)


class EndGameRequest(APIModel):
    expected_state_version: int | None = Field(default=None, ge=0)


class PauseRequest(APIModel):
    paused: bool = Field(strict=True)


class PlayAgainRequest(APIModel):
    expected_state_version: int | None = Field(default=None, ge=0)

class StageResult(APIModel):
    version_id: Identifier
    round: int = Field(ge=1)
    player_id: Identifier
    player_name: str
    pattern: Pattern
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
