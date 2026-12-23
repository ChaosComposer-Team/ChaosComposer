// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LobbyRoom } from './LobbyRoom';

vi.mock('./realtime', () => ({
  connectLobbyRealtime: vi.fn((...args: unknown[]) => {
    for (const arg of args) {
      if (arg && typeof arg === 'object' && 'onConnectedChange' in arg) {
        const cb = (arg as { onConnectedChange?: (connected: boolean) => void }).onConnectedChange;
        cb?.(true);
      }
    }
    return () => {};
  }),
}));

vi.mock('../game/MusicEditor', () => ({
  default: () => null,
  MusicEditor: () => null,
}));

vi.mock('../game/PromptSubmission', () => ({
  default: () => null,
  PromptSubmission: () => null,
}));

vi.mock('../game/Endgame', () => ({
  default: () => null,
  Endgame: () => null,
}));

interface MockPlayer {
  player_id: string;
  name: string;
  is_host: boolean;
  is_ready: boolean;
}

interface MockSessionState {
  session_code: string;
  status: string;
  state_version: number;
  max_players: number;
  relay_circles: number;
  current_round: number;
  total_rounds: number;
  players: MockPlayer[];
  prompted_player_ids: string[];
  submitted_player_ids: string[];
  round_deadline: string | null;
}

function makePlayers(count: number, allReady = true): MockPlayer[] {
  return Array.from({ length: count }, (_, idx) => ({
    player_id: `p${idx + 1}`,
    name: idx === 0 ? 'Host' : `Player ${idx + 1}`,
    is_host: idx === 0,
    is_ready: allReady,
  }));
}

function makeSessionState(
  playerCount: number,
  overrides: Partial<MockSessionState> = {},
): MockSessionState {
  return {
    session_code: 'K7QX',
    status: 'lobby',
    state_version: 4,
    max_players: 6,
    relay_circles: 1,
    current_round: 0,
    total_rounds: 0,
    players: makePlayers(playerCount, true),
    prompted_player_ids: [],
    submitted_player_ids: [],
    round_deadline: null,
    ...overrides,
  };
}

function makeJsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function makePlayerSession(isHost: boolean) {
  return {
    session_code: 'K7QX',
    player_id: isHost ? 'p1' : 'p2',
    player_name: isHost ? 'Host' : 'Player 2',
    player_token: isHost ? 'token-host' : 'token-p2',
    is_host: isHost,
  };
}

describe('P1 Contract — LobbyRoom', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('disables Start game button for 2 ready players and mentions 3-6 players', async () => {
    const state = makeSessionState(2);
    fetchMock.mockResolvedValue(makeJsonResponse(state));

    render(
      <LobbyRoom
        session={makePlayerSession(true) as never}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    const startButton = await waitFor(() =>
      screen.getByRole('button', { name: /Start game/i }),
    );
    expect((startButton as HTMLButtonElement).disabled).toBe(true);
    expect(document.body.textContent).toMatch(/3\s*[–-]\s*6/);
  });

  it('enables Start game button when 3 players are all ready', async () => {
    const state = makeSessionState(3);
    fetchMock.mockResolvedValue(makeJsonResponse(state));

    render(
      <LobbyRoom
        session={makePlayerSession(true) as never}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    await waitFor(() => {
      const startButton = screen.getByRole('button', { name: /Start game/i });
      expect((startButton as HTMLButtonElement).disabled).toBe(false);
    });
  });

  it.each([3, 4])(
    'shows Relay circles selector defaulting to 1 with options 1, 2, 3 for %i players',
    async (playerCount) => {
      const state = makeSessionState(playerCount);
      fetchMock.mockResolvedValue(makeJsonResponse(state));

      render(
        <LobbyRoom
          session={makePlayerSession(true) as never}
          onExit={vi.fn()}
          onOpenEditor={vi.fn()}
        />,
      );

      const select = (await waitFor(() =>
        screen.getByLabelText(/Relay circles/i),
      )) as HTMLSelectElement;

      expect(select.value).toBe('1');
      const optionValues = Array.from(select.options).map((opt) => opt.value);
      expect(optionValues).toEqual(['1', '2', '3']);
    },
  );

  it.each([5, 6])(
    'shows Relay circles selector with only options 1 and 2 (no 3) for %i players',
    async (playerCount) => {
      const state = makeSessionState(playerCount);
      fetchMock.mockResolvedValue(makeJsonResponse(state));

      render(
        <LobbyRoom
          session={makePlayerSession(true) as never}
          onExit={vi.fn()}
          onOpenEditor={vi.fn()}
        />,
      );

      const select = (await waitFor(() =>
        screen.getByLabelText(/Relay circles/i),
      )) as HTMLSelectElement;

      expect(select.value).toBe('1');
      const optionValues = Array.from(select.options).map((opt) => opt.value);
      expect(optionValues).toEqual(['1', '2']);
      expect(optionValues).not.toContain('3');
    },
  );

  it('hides host Start game button and Relay circles selector from non-host players', async () => {
    const state = makeSessionState(3);
    fetchMock.mockResolvedValue(makeJsonResponse(state));

    render(
      <LobbyRoom
        session={makePlayerSession(false) as never}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.getByText('Host')).toBeTruthy();
    });

    expect(screen.queryByRole('button', { name: /Start game/i })).toBeNull();
    expect(screen.queryByLabelText(/Relay circles/i)).toBeNull();
  });

  it('sends POST /api/sessions/K7QX/start with relay_circles: 2 and expected_state_version when host starts', async () => {
    const lobbyState = makeSessionState(3, { state_version: 7 });
    const startedState = makeSessionState(3, {
      status: 'prompt_submission',
      state_version: 8,
      relay_circles: 2,
      total_rounds: 6,
    });

    fetchMock.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = init?.method?.toUpperCase() ?? 'GET';
      if (method === 'POST' && url.includes('/api/sessions/K7QX/start')) {
        return makeJsonResponse(startedState);
      }
      return makeJsonResponse(lobbyState);
    });

    render(
      <LobbyRoom
        session={makePlayerSession(true) as never}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    const select = (await waitFor(() =>
      screen.getByLabelText(/Relay circles/i),
    )) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: '2' } });

    const startButton = screen.getByRole('button', { name: /Start game/i });
    await waitFor(() => {
      expect((startButton as HTMLButtonElement).disabled).toBe(false);
    });
    fireEvent.click(startButton);

    await waitFor(() => {
      const startCall = fetchMock.mock.calls.find(([input, init]) => {
        const url = typeof input === 'string' ? input : input.toString();
        const method = (init as RequestInit | undefined)?.method?.toUpperCase() ?? 'GET';
        return method === 'POST' && url.includes('/api/sessions/K7QX/start');
      });
      expect(startCall).toBeDefined();

      const [, init] = startCall!;
      const body = JSON.parse((init as RequestInit).body as string);
      expect(body).toEqual({
        expected_state_version: 7,
        relay_circles: 2,
      });
    });
  });
});
