from .state import GameState, GamePhase
from .rotation import create_initial_assignments, get_round_assignments
from datetime import datetime, timezone, timedelta


MIN_PLAYERS = 3
MAX_PLAYERS = 6
MAX_RELAY_CIRCLES = 3
MAX_CONTRIBUTIONS_PER_CHAIN = 12
MIN_BARS = 1
MAX_BARS = 4
ROUND_DURATION = timedelta(minutes=4)
FIRST_COMPOSING_ROUND_DURATION = ROUND_DURATION


def allowed_relay_circles(player_count: int) -> list[int]:
    """Return valid relay circle counts for a given player count."""
    if not MIN_PLAYERS <= player_count <= MAX_PLAYERS:
        return []
    return [
        circles
        for circles in range(1, MAX_RELAY_CIRCLES + 1)
        if circles * player_count <= MAX_CONTRIBUTIONS_PER_CHAIN
    ]


def start_game(
    game: GameState,
    requesting_player_id: str,
    relay_circles: int = 1,
    game_mode: str = "player_created",
    challenge_theme: str | None = None,
    bars: int = 1,
) -> None:
    if game.phase != GamePhase.LOBBY:
        raise ValueError("Game can only be started from the lobby")

    if requesting_player_id != game.host_id:
        raise PermissionError("Only the host can start the game")

    if not MIN_PLAYERS <= len(game.player_order) <= MAX_PLAYERS:
        raise ValueError("Game requires between 3 and 6 players")

    if len(set(game.player_order)) != len(game.player_order):
        raise ValueError("Player IDs have to be unique")

    if relay_circles not in allowed_relay_circles(len(game.player_order)):
        raise ValueError("Invalid relay circles for current player count")

    if not MIN_BARS <= bars <= MAX_BARS:
        raise ValueError("Compositions must have between 1 and 4 bars")

    game.relay_circles = relay_circles
    game.game_mode = game_mode
    game.challenge_theme = challenge_theme if game_mode == "ai_secret" else None
    game.bars = bars
    game.phase = GamePhase.PROMPT_SUBMISSION
    game.state_version += 1
    game.round_started_at = datetime.now(timezone.utc)
    game.round_deadline = game.round_started_at + ROUND_DURATION


def start_ai_secret_composing(game: GameState, chain_ids: list[str]) -> None:
    """Start composing round 1 directly for AI-hosted secret challenge mode."""
    if len(chain_ids) != len(game.player_order) or len(set(chain_ids)) != len(chain_ids):
        raise ValueError("Each player must be assigned a unique secret challenge chain")

    game.chain_ids = list(chain_ids)
    game.initial_assignments = create_initial_assignments(game.player_order, chain_ids)
    game.prompt_chain_ids = {}
    game.round_index = 0
    game.submitted_player_ids.clear()
    game.phase = GamePhase.COMPOSING
    game.state_version += 1
    game.round_started_at = datetime.now(timezone.utc)
    game.round_deadline = game.round_started_at + FIRST_COMPOSING_ROUND_DURATION


def start_composing(game: GameState) -> None:
    if game.phase != GamePhase.PROMPT_SUBMISSION:
        raise ValueError("Game can only progress to composing if in prompt submission")

    active_players = [pid for pid in game.player_order if pid not in game.departed_player_ids]
    if len(active_players) < MIN_PLAYERS:
        raise ValueError("Game requires between 3 and 6 players")

    if not set(active_players).issubset(set(game.prompt_chain_ids)):
        raise ValueError("Not everyone has submitted their prompt yet")

    active_prompt_chains = {pid: game.prompt_chain_ids[pid] for pid in active_players}
    if len(set(active_prompt_chains.values())) != len(active_prompt_chains):
        raise ValueError("Not a unique chain per player")

    chain_ids = [active_prompt_chains[player_id] for player_id in active_players]
    rotated_chain_ids = chain_ids[1:] + chain_ids[:1]

    initial_assignments = create_initial_assignments(
        active_players,
        rotated_chain_ids,
    )

    game.player_order = active_players
    game.prompt_chain_ids = active_prompt_chains
    game.departed_player_ids.clear()
    game.chain_ids = chain_ids
    game.initial_assignments = initial_assignments
    game.round_index = 0

    game.submitted_player_ids.clear()
    game.phase = GamePhase.COMPOSING
    game.state_version += 1

    game.round_started_at = datetime.now(timezone.utc)
    game.round_deadline = game.round_started_at + FIRST_COMPOSING_ROUND_DURATION


def get_player_assignment(game: GameState, player_id: str) -> str:
    if game.phase != GamePhase.COMPOSING or game.round_index is None:
        raise ValueError("To get player assignments, game must be in composing phase")

    if player_id not in game.initial_assignments:
        raise ValueError("Referenced player not in game")

    round_assignments = get_round_assignments(
        game.player_order,
        game.initial_assignments,
        game.round_index,
        total_rounds=game.total_rounds,
    )
    return round_assignments[player_id]


def record_player_submission(game: GameState, player_id: str) -> bool:
    if game.phase != GamePhase.COMPOSING:
        raise ValueError("Can only record player submission if game in composing phase")
    if player_id not in game.player_order:
        raise ValueError("Referenced player not in game")
    if player_id in game.submitted_player_ids:
        raise ValueError("Referenced player already submitted")
    if game.round_deadline is not None and game.round_deadline < datetime.now(timezone.utc):
        raise ValueError("Player can't submit when round deadline has passed")

    game.submitted_player_ids.add(player_id)
    game.state_version += 1

    if len(game.player_order) == len(game.submitted_player_ids):
        return True
    return False
    

def begin_round_transition(
    game: GameState, 
    expected_round: int | None = None,
    expected_state_version: int | None = None
) -> None:
    if game.phase != GamePhase.COMPOSING or game.round_index is None:
        raise ValueError("Game must be in composing phase to begin round transition")

    if game.round_deadline is None or game.round_started_at is None:
        raise ValueError("Unknown issue with round timings")

    if expected_round is not None and expected_round != game.current_round:
        raise ValueError("Expected round was provided and does not match the game state's current round")

    if expected_state_version is not None and expected_state_version != game.state_version:
        raise ValueError("Expected state version was provided and is stale")

    if set(game.submitted_player_ids) != set(game.player_order) and datetime.now(timezone.utc) < game.round_deadline:
        raise ValueError("Not all players submitted a composition and round deadline has not passed")

    game.phase = GamePhase.TRANSITIONING
    game.state_version += 1

    game.round_started_at = None
    game.round_deadline = None


def complete_round_transition(
        game: GameState,
        expected_state_version: int | None = None
) -> None:
    if game.phase != GamePhase.TRANSITIONING or game.round_index is None:
        raise ValueError("Game must be in transitioning phase to complete a round transition")

    if expected_state_version is not None and expected_state_version != game.state_version:
        raise ValueError("Expected state version was provided and is stale")

    game.submitted_player_ids.clear()

    if game.current_round >= game.total_rounds:
        from .ending import begin_ending
        begin_ending(game)
    else:
        game.round_index += 1
        game.phase = GamePhase.COMPOSING
        game.round_started_at = datetime.now(timezone.utc)
        game.round_deadline = game.round_started_at + ROUND_DURATION

    game.state_version += 1


def end_game(
    game: GameState,
    requesting_player_id: str,
    *,
    abandon_reason: str | None = None,
    system: bool = False,
) -> None:
    if not system and requesting_player_id != game.host_id:
        raise PermissionError("Only the host can end the game")
    if game.phase in (GamePhase.LOBBY, GamePhase.FINISHED):
        raise ValueError("Game can only be ended while in progress")

    now_iso = datetime.now(timezone.utc).isoformat()
    existing = game.endgame if isinstance(game.endgame, dict) else {}
    chain_order = list(existing.get("chain_order", []))
    tracks = existing.get("tracks", {})

    game.phase = GamePhase.FINISHED
    game.paused_at = None
    game.round_started_at = None
    game.round_deadline = None

    results = existing.get("results")
    if results is None:
        if chain_order and tracks:
            from .ending import calculate_results
            game.endgame = {
                **existing,
                "schema_version": 1,
                "chain_order": chain_order,
                "chain_index": int(existing.get("chain_index", 0)),
                "tracks": tracks,
                "ai_evaluation": existing.get("ai_evaluation"),
            }
            results = calculate_results(game)
        else:
            results = {"best_tracks": [], "fan_favourites": [], "ai_evaluation": None}

    game.endgame = {
        **existing,
        "schema_version": 1,
        "chain_order": chain_order,
        "chain_index": int(existing.get("chain_index", 0)),
        "tracks": tracks,
        "ai_evaluation": existing.get("ai_evaluation"),
        "ended_early": True,
        "abandon_reason": abandon_reason,
        "completed_at": now_iso,
        "results": results,
    }
    game.state_version += 1


def reset_game_for_play_again(game: GameState, requesting_player_id: str) -> None:
    """Reset game-specific state back to the lobby while retaining room membership."""
    if game.phase != GamePhase.FINISHED:
        raise ValueError("Play again is only available after the game has finished")
    if requesting_player_id != game.host_id:
        raise PermissionError("Only the host can start a new game")

    game.phase = GamePhase.LOBBY
    game.round_index = None
    game.relay_circles = 1
    game.game_mode = "player_created"
    game.challenge_theme = None
    game.bars = MIN_BARS
    game.player_order = []
    game.chain_ids = []
    game.initial_assignments = {}
    game.prompt_chain_ids = {}
    game.submitted_player_ids.clear()
    game.departed_player_ids.clear()
    game.round_started_at = None
    game.round_deadline = None
    game.endgame = {}
    game.game_number += 1
    game.state_version += 1
