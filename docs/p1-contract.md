# P1 Contractual Framework — Configurable Multiplayer Game Lifecycle

This document defines the strict black-box contract for **P1 (Configurable multiplayer game lifecycle)**.
Contract tests must be written solely against this specification without inspecting implementation internals.

---

## 1. Domain Rules

### 1.1 Player Limits
- **Minimum players to start a game:** `3`
- **Maximum players in a room:** `6`
- Room creation accepts `max_players` in `[3, 6]` (default `6`). Values `< 3` or `> 6` are rejected with HTTP `422`.
- A game can only be started by the **host**, from the `lobby` phase, when `3 <= len(players) <= 6` and **all** players have `is_ready == true`.

### 1.2 Relay Circle Rules
- A **full relay circle** occurs when a musical chain has passed through every player once.
- **Default:** `1` circle.
- **Maximum circles:** `3`.
- **Maximum contributions per chain (total composing rounds):** `12`.
- **Allowed `relay_circles` by player count (`N`):**
  - `N = 3`: `1, 2, or 3` -> `total_rounds` = `3, 6, or 9`
  - `N = 4`: `1, 2, or 3` -> `total_rounds` = `4, 8, or 12`
  - `N = 5`: `1 or 2` -> `total_rounds` = `5 or 10`
  - `N = 6`: `1 or 2` -> `total_rounds` = `6 or 12`
- Starting a game with a `relay_circles` value outside `[1, 3]` or invalid for the current player count (e.g., `relay_circles=3` with 5 or 6 players) must be rejected (`409` or `422`).

### 1.3 Chain & Round Progression
- Once started, one musical chain is created per player.
- `total_rounds`: `0` while in `lobby`; `relay_circles * len(players)` once started (`prompt_submission` and `composing`).
- `current_round`: `0` before composing (`lobby`, `prompt_submission`); `1 .. total_rounds` during `composing`.
- In each composing round `1 .. total_rounds`, every player is assigned exactly one chain, and no two players are assigned the same chain in the same round.
- Within any single circle (`N` consecutive rounds), each player contributes to each of the `N` chains once. Across `relay_circles` circles, each player contributes to each chain `relay_circles` times.
- Submitting to the wrong `chain_id`, wrong `expected_round`, or submitting twice in the same round (with a different `submission_id` or conflicting content) is rejected with `409`.
- Repeating the exact same `submission_id` and identical `pattern` is idempotent (`200`).
- After all `N` players submit in round `total_rounds` (or the round deadline expires), the game transitions into the endgame lifecycle (`listening` -> `guessing` -> `guess_reveal` -> `prompt_reveal` -> `voting` -> `finished`).

---

## 2. Backend HTTP Contract

### 2.1 Test Harness Wiring (Azure Functions)
Backend endpoints are exposed as Azure Function HTTP triggers in `backend/function_app.py`.
For in-memory black-box testing in `pytest`:
- `import function_app`
- Monkeypatch `function_app.get_room_repository`, `function_app.get_gameplay_room_repository`, and `function_app.get_chain_repository`:
  - `get_room_repository` and `get_gameplay_room_repository` should return the **same** `InMemoryRoomRepository` instance (imported from `gameplay_service`) so lobby creation/joining and gameplay share state.
  - `get_chain_repository` should return an `InMemoryChainRepository` instance (imported from `pattern_store`).
- Each handler accepts `azure.functions.HttpRequest(method=..., url=..., headers=..., route_params=..., body=...)` and returns `azure.functions.HttpResponse` (`.status_code`, `.get_body()`).

### 2.2 Endpoints & Schemas

1. **`function_app.create_session`** — `POST /api/sessions`
   - Body: `{"player_name": str, "max_players"?: int}` (`max_players` default `6`, valid `3..6`)
   - `201`: `{"session_code": str, "player_id": str, "player_token": str}`
   - `422`: invalid `player_name` or `max_players` outside `3..6`.

2. **`function_app.join_session`** — `POST /api/sessions/{session_code}/players`
   - `route_params={"session_code": code}`
   - Body: `{"player_name": str}`
   - `201`: `{"player_id": str, "player_token": str}`

3. **`function_app.set_ready`** — `PUT /api/sessions/{session_code}/players/me/ready`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - Body: `{"is_ready": bool}`
   - `200`: `SessionState` JSON.

4. **`function_app.get_session`** — `GET /api/sessions/{session_code}`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - `200`: `SessionState` JSON:
     ```json
     {
       "session_code": "ABCD",
       "status": "lobby | prompt_submission | composing | transitioning | listening | guessing | guess_reveal | prompt_reveal | voting | finished",
       "state_version": 0,
       "max_players": 6,
       "relay_circles": 1,
       "current_round": 0,
       "total_rounds": 0,
       "players": [{"player_id": "...", "name": "...", "is_host": true, "is_ready": false}],
       "prompted_player_ids": [],
       "submitted_player_ids": [],
       "round_deadline": null
     }
     ```

5. **`function_app.start_session`** — `POST /api/sessions/{session_code}/start`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - Body: `{"expected_state_version": int, "relay_circles"?: int}` (`relay_circles` defaults to `1`)
   - `200`: `SessionState` with `status == "prompt_submission"`, `relay_circles`, `total_rounds == relay_circles * len(players)`, `current_round == 0`.
   - `403`: caller is not the host.
   - `409`: fewer than 3 players, not all players ready, wrong phase, stale `expected_state_version`, or `relay_circles` invalid for the current player count.
   - `422`: `relay_circles` outside global bounds (`< 1` or `> 3`) or malformed body.

6. **`function_app.submit_prompt`** — `POST /api/sessions/{session_code}/prompts`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - Body: `{"prompt": str}`
   - `200`: `SessionState`. Once all players submit, `status == "composing"`, `current_round == 1`, `total_rounds == relay_circles * len(players)`.

7. **`function_app.get_assignment`** — `GET /api/sessions/{session_code}/assignment`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - `200`: `{"assignment": {"kind": "prompt" | "pattern", "chain_id": str, "round": int, ...}}`

8. **`function_app.submit_pattern`** — `POST /api/sessions/{session_code}/patterns`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - Body:
     ```json
     {
       "chain_id": "...",
       "expected_round": 1,
       "submission_id": "unique-id",
       "pattern": {
         "schema_version": "1.0",
         "tempo": 120,
         "step_count": 16,
         "tracks": [{"instrument": "kick", "steps": [true, false, false, false, false, false, false, false, false, false, false, false, false, false, false, false]}]
       }
     }
     ```
   - `200`: `SessionState`. Advances `current_round` through `total_rounds`, then transitions to `listening`.
   - `409`: wrong `chain_id`, wrong `expected_round`, or duplicate submission with different content/ID.

---

## 3. Frontend UI Contract (`LobbyRoom` & `LobbyApi`)

### 3.1 `LobbyRoom` (`frontend/src/lobby/LobbyRoom.tsx`)
- Props: `{ session: PlayerSession, onExit: () => void, onOpenEditor: () => void, autoOpenEditor?: boolean }`
- In Vitest (`@vitest-environment jsdom`), tests mock `./realtime` (`connectLobbyRealtime` immediately calling `onConnectedChange(true)`) and stub global `fetch` to serve `SessionState` responses.
- **Minimum 3 players:**
  - When `players.length < 3`, the host's start button (`Start game →`) is **disabled**, and the UI indicates 3–6 players are required (no longer `4–6`).
  - When `3 <= players.length <= 6` and all players have `is_ready === true` (and `syncState === 'connected'`), the host's start button is **enabled**.
- **Relay circles selector (host only in lobby):**
  - Rendered as an accessible `<select>` (or labelled control) with label/accessible name `"Relay circles"` (`aria-label="Relay circles"` or `<label>` text `"Relay circles"`).
  - Defaults to `"1"`.
  - Options dynamically match the player count:
    - `< 3` or `3` or `4` players: options `1`, `2`, `3`
    - `5` or `6` players: options `1`, `2` (option `3` must NOT be selectable/present)
  - Non-host players do **not** see the host start/configuration controls.
  - Clicking `Start game →` sends `POST /api/sessions/{code}/start` with JSON body `{"expected_state_version": <number>, "relay_circles": <selected_number>}`.
