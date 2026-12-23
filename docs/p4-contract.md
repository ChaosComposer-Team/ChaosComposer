# P4 Contractual Framework — Play Again

This document defines the strict black-box contract for **P4 (Play Again)**.
Contract tests must be written solely against this specification without inspecting implementation internals.

---

## 1. Domain Rules
- Players in a `finished` room can begin another game without manually recreating the room.
- Only the **host** can trigger Play Again.
- Calling Play Again when the room is **not** in `finished` status must be rejected with HTTP `409`.
- Calling Play Again as a non-host player must be rejected with HTTP `403`.
- When Play Again succeeds:
  - Room `session_code` and `players` membership are **retained** (same `player_id`s, names, and host).
  - All players' `is_ready` flags are reset to `false`.
  - Game-specific state is reset:
    - `status` -> `"lobby"`
    - `current_round` -> `0`
    - `total_rounds` -> `0`
    - `prompted_player_ids` -> `[]`
    - `submitted_player_ids` -> `[]`
    - `round_deadline` -> `null`
    - `game_mode` -> `"player_created"`
    - `challenge_theme` -> `null`
    - `relay_circles` -> `1`
    - `state_version` increments monotonically.
  - A second full game (in either `player_created` or `ai_secret` mode) can then be readied, started, played, and finished in the same room without any prompts, contributions, or scores from the previous game leaking into the new game.

---

## 2. Backend HTTP Contract

### 2.1 Test Harness Wiring
- Same repository wiring as P1/P2 (`function_app.get_room_repository`, `function_app.get_gameplay_room_repository` -> shared `InMemoryRoomRepository`, `function_app.get_chain_repository` -> `InMemoryChainRepository`).

### 2.2 Endpoint: `function_app.play_again` — `POST /api/sessions/{session_code}/play-again`
- `route_params={"session_code": code}`
- Headers: `{"X-Player-Token": token}`
- Body: optional `{}` or `{"expected_state_version"?: int}` (if `expected_state_version` is provided and does not match current `state_version`, return `409`).
- Responses:
  - `200`: `SessionState` JSON with `status == "lobby"`, retained `players` (all `is_ready == false`), `current_round == 0`, `total_rounds == 0`, `prompted_player_ids == []`, `submitted_player_ids == []`, `round_deadline == null`.
  - `401`: missing/invalid player token.
  - `403`: caller is not the host.
  - `404`: room not found.
  - `409`: room is not in `finished` status, or stale `expected_state_version`.

---

## 3. Frontend UI Contract (`Endgame` & `LobbyRoom`)
- In `Endgame` (`frontend/src/game/Endgame.tsx`), props:
  `{ session: PlayerSession; apiBaseUrl?: string; onExit?: () => void; onPlayAgain?: () => void }`
- When `state.room.status === "finished"`:
  - If the current player (`session.player_id`) is the **host**, render a `"Play again"` button (accessible name matching `/play again/i`).
  - If the current player is **not** the host, do **not** render the `"Play again"` button.
  - Clicking `"Play again"` sends `POST /api/sessions/{session_code}/play-again` with header `X-Player-Token: session.player_token` and invokes `onPlayAgain?.()` on success.
