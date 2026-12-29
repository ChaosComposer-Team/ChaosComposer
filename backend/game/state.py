from dataclasses import dataclass, field
from enum import Enum
from datetime import datetime


class GamePhase(str, Enum):
    LOBBY = "lobby"
    PROMPT_SUBMISSION = "prompt_submission"
    COMPOSING = "composing"
    TRANSITIONING = "transitioning"
    LISTENING = "listening"
    GUESSING = "guessing"
    GUESS_REVEAL = "guess_reveal"
    PROMPT_REVEAL = "prompt_reveal"
    VOTING = "voting"
    FINISHED = "finished"


@dataclass
class GameState:
    id: str
    host_id: str

    phase: GamePhase = GamePhase.LOBBY
    round_index: int | None = None
    relay_circles: int = 1
    game_mode: str = "player_created"
    challenge_theme: str | None = None
    # Length of every composition in this game. The host chooses it once, at the start.
    bars: int = 1
    # The host can change it only in the lobby, so it is fixed for the whole game.
    prompt_matching: bool = True

    player_order: list[str] = field(default_factory=list)
    chain_ids: list[str] = field(default_factory=list)
    initial_assignments: dict[str, str] = field(default_factory=dict)
    prompt_chain_ids: dict[str, str] = field(default_factory=dict)
    submitted_player_ids: set[str] = field(default_factory=set)
    departed_player_ids: set[str] = field(default_factory=set)
    state_version: int = 0
    round_started_at: datetime | None = None
    round_deadline: datetime | None = None
    # Set while the host holds the timer. See game/pause.py.
    paused_at: datetime | None = None
    endgame: dict = field(default_factory=dict)
    game_number: int = 1

    @property
    def total_rounds(self) -> int:
        if self.phase == GamePhase.LOBBY:
            return 0
        return len(self.player_order) * self.relay_circles

    @property
    def current_round(self) -> int:
        if self.round_index is None:
            return 0
        return self.round_index + 1
