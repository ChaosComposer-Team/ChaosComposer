# P2 Contractual Framework — AI-Hosted Secret Challenge Game Mode

This document defines the strict black-box contract for **P2 (AI-hosted secret challenge game mode)**.
Contract tests must be written solely against this specification without inspecting implementation internals.

---

## 1. Domain Rules

### 1.1 Game Modes
- **`player_created`** (default): Players submit their own prompts in `prompt_submission` before composing begins.
- **`ai_secret`**: AI generates one distinct secret challenge prompt per musical chain automatically when the game starts.
- Any other `game_mode` value must be rejected with HTTP `422`.

### 1.2 Theme / Realm Configuration
- In `ai_secret` mode, the host may optionally provide `challenge_theme` (string, max 100 chars after trimming).
- If `challenge_theme` is `null`, omitted, or whitespace-only, the service selects/uses random generation (`challenge_theme` stored as `null`).
- In `player_created` mode, `challenge_theme` is stored as `null`.

### 1.3 Secret Challenge Lifecycle & Secrecy
- When the host starts a game with `game_mode == "ai_secret"`:
  1. The backend calls the secret challenge generator with `(count=len(players), theme=challenge_theme)`.
  2. The generator must return `count` distinct, non-empty prompt strings. If the generator fails or returns invalid/duplicate prompts, the room must remain in `lobby` and return HTTP `503`.
  3. One chain is created per player with its generated secret prompt. Chain IDs are unique to each start attempt, so a retried start uses one consistent set.
  4. The game transitions **directly** from `lobby` to `composing` (`status == "composing"`, `current_round == 1`, `total_rounds == relay_circles * len(players)`), skipping `prompt_submission`.
- **Secrecy rules:**
  - `SessionState` (`GET /api/sessions/{code}` and `POST /api/sessions/{code}/start`) must **never** contain any generated prompt text.
  - In composing **round 1**, `GET /api/sessions/{code}/assignment` returns `{"assignment": {"kind": "prompt", "chain_id": str, "round": 1, "prompt": str}}` privately to each chain's initial composer.
  - In composing **round 2+**, `GET /api/sessions/{code}/assignment` returns `{"assignment": {"kind": "pattern", "chain_id": str, "round": int, "previous_version_id": str, "pattern": ...}}` with **no** `prompt` field.
  - Calling `POST /api/sessions/{code}/prompts` in an `ai_secret` game must be rejected with `409`.
  - After all composing rounds finish (`listening` -> `guessing` -> `guess_reveal` -> `prompt_reveal` -> `voting` -> `finished`), `GET /api/sessions/{code}/reveal` reveals each chain's `original_prompt`.

---

## 2. Backend HTTP Contract

### 2.1 Test Harness Wiring
- Same repository wiring as P1 (`function_app.get_room_repository`, `function_app.get_gameplay_room_repository` -> shared `InMemoryRoomRepository`, `function_app.get_chain_repository` -> `InMemoryChainRepository`).
- **Prompt generator hook:** `function_app.get_secret_challenge_generator()` returns a callable `(count: int, theme: str | None) -> list[str]`.
  - By default, it returns `ai_prompts.generate_secret_challenges`, which uses the shared AI service and falls back to ready-made prompts if AI fails (see [ai-prompts.md](ai-prompts.md)). `503` is then a last resort.
  - Tests may monkeypatch `function_app.get_secret_challenge_generator` to return a custom/spy callable or raise an error.

### 2.2 Updated Endpoints & Schemas

1. **`function_app.start_session`** — `POST /api/sessions/{session_code}/start`
   - Body:
     ```json
     {
       "expected_state_version": 0,
       "relay_circles": 1,
       "game_mode": "player_created | ai_secret",
       "challenge_theme": "optional string or null"
     }
     ```
     (`relay_circles` defaults to `1`, `game_mode` defaults to `"player_created"`, `challenge_theme` defaults to `null`.)
   - `200`: `SessionState` including:
     - `"game_mode": "player_created" | "ai_secret"`
     - `"challenge_theme": str | null`
     - When `game_mode == "ai_secret"`: `status == "composing"`, `current_round == 1`, `total_rounds == relay_circles * len(players)`, `round_deadline != null`.
   - `422`: invalid `game_mode`, `challenge_theme` > 100 chars, or a theme rejected by prompt moderation (once implemented).
   - `503`: secret challenge generator unavailable / failed (room stays in `lobby`).

2. **`function_app.get_session`** — `GET /api/sessions/{session_code}`
   - `200`: `SessionState` including `"game_mode"` and `"challenge_theme"`. Must never leak secret prompts.

3. **`function_app.get_reveal`** — `GET /api/sessions/{session_code}/reveal`
   - Headers: `{"X-Player-Token": token}`, `route_params={"session_code": code}`
   - `200` (when `status == "finished"`): `{"chains": [{"chain_id": str, "original_prompt": str, ...}]}`

4. **`function_app.submit_endgame`** — `POST /api/sessions/{session_code}/endgame/{action}`
   - `route_params={"session_code": code, "action": action}`, Headers: `{"X-Player-Token": token}`
   - Used to advance through `listening` -> `guessing` -> `guess_reveal` -> `prompt_reveal` -> `voting` -> `finished` (or via deadline expiry).

---

## 3. Frontend UI Contract (`LobbyRoom`)

- In `LobbyRoom` (`frontend/src/lobby/LobbyRoom.tsx`), when `status === "lobby"` and the current player is the **host**:
  - **Game mode selector:** Accessible label `"Game mode"` (e.g. `<label htmlFor="...">Game mode</label><select ...>`):
    - Option `"player_created"` (label containing `"Player-created"`, default)
    - Option `"ai_secret"` (label containing `"AI-hosted secret"`)
  - **Theme / realm input:** Accessible label `"Challenge theme"` (e.g. `<label htmlFor="...">Challenge theme</label><input ...>`):
    - Visible when `"ai_secret"` is selected; hidden when `"player_created"` is selected.
    - Optional (leaving it blank means random generation).
  - Non-host players do **not** see the game mode selector or challenge theme input.
  - Clicking `Start game →` sends `POST /api/sessions/{code}/start` with `game_mode` and `challenge_theme` (`null` if blank or `player_created`) alongside `expected_state_version` and `relay_circles`.
