// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { Endgame } from './Endgame';

vi.mock('../lobby/realtime', () => ({
  connectLobbyRealtime: vi.fn((options: { onConnectedChange?: (connected: boolean) => void }) => {
    options.onConnectedChange?.(true);
    return () => {};
  }),
}));

vi.mock('./CompositionPlayer', () => ({
  CompositionPlayer: () => <div data-testid="composition-player-stub" />,
}));

function makeFinishedEndgameState() {
  return {
    room: {
      session_code: 'K7QX',
      status: 'finished',
      state_version: 10,
      max_players: 6,
      relay_circles: 1,
      current_round: 3,
      total_rounds: 3,
      game_mode: 'player_created',
      challenge_theme: null,
      players: [
        { player_id: 'p1', name: 'Alice', is_host: true, is_ready: true },
        { player_id: 'p2', name: 'Bob', is_host: false, is_ready: true },
        { player_id: 'p3', name: 'Carol', is_host: false, is_ready: true },
      ],
      prompted_player_ids: [],
      submitted_player_ids: [],
      round_deadline: null,
    },
    endgame: {
      stage: 'finished',
      stage_deadline: null,
    },
    chains: [],
    results: {
      best_tracks: [],
      fan_favourites: [],
    },
  };
}

function makeResetLobbyState() {
  return {
    session_code: 'K7QX',
    status: 'lobby',
    state_version: 11,
    max_players: 6,
    relay_circles: 1,
    current_round: 0,
    total_rounds: 0,
    game_mode: 'player_created',
    challenge_theme: null,
    players: [
      { player_id: 'p1', name: 'Alice', is_host: true, is_ready: false },
      { player_id: 'p2', name: 'Bob', is_host: false, is_ready: false },
      { player_id: 'p3', name: 'Carol', is_host: false, is_ready: false },
    ],
    prompted_player_ids: [],
    submitted_player_ids: [],
    round_deadline: null,
  };
}

function stubFetch() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input.toString();
    const method = (init?.method ?? 'GET').toUpperCase();

    if (method === 'GET' && url.includes('/api/sessions/K7QX/endgame')) {
      return {
        ok: true,
        status: 200,
        json: async () => makeFinishedEndgameState(),
      } as Response;
    }

    if (method === 'POST' && url.includes('/api/sessions/K7QX/play-again')) {
      return {
        ok: true,
        status: 200,
        json: async () => makeResetLobbyState(),
      } as Response;
    }

    return {
      ok: false,
      status: 404,
      json: async () => ({ detail: `Unhandled ${method} ${url}` }),
    } as Response;
  });

  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('P4 Play Again Frontend Contract (Endgame)', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('renders a Play again button for the host when room status is finished', async () => {
    stubFetch();

    render(
      <Endgame
        session={{
          session_code: 'K7QX',
          player_id: 'p1',
          player_token: 'tok-host',
        }}
        onExit={vi.fn()}
        onPlayAgain={vi.fn()}
      />,
    );

    const playAgainButton = await screen.findByRole('button', { name: /play again/i });
    expect(playAgainButton).toBeTruthy();
  });

  it('does not render the Play again button for a non-host player', async () => {
    stubFetch();

    render(
      <Endgame
        session={{
          session_code: 'K7QX',
          player_id: 'p2',
          player_token: 'tok-bob',
        }}
        onExit={vi.fn()}
        onPlayAgain={vi.fn()}
      />,
    );

    await waitFor(() => {
      expect(screen.queryByText(/loading/i)).toBeNull();
    });

    expect(screen.queryByRole('button', { name: /play again/i })).toBeNull();
  });

  it('clicking Play again sends POST /api/sessions/K7QX/play-again with X-Player-Token and calls onPlayAgain', async () => {
    const fetchMock = stubFetch();
    const onPlayAgain = vi.fn();

    render(
      <Endgame
        session={{
          session_code: 'K7QX',
          player_id: 'p1',
          player_token: 'tok-host',
        }}
        onExit={vi.fn()}
        onPlayAgain={onPlayAgain}
      />,
    );

    const playAgainButton = await screen.findByRole('button', { name: /play again/i });
    fireEvent.click(playAgainButton);

    await waitFor(() => {
      expect(onPlayAgain).toHaveBeenCalledTimes(1);
    });

    const playAgainCall = fetchMock.mock.calls.find(([input, init]) => {
      const url = typeof input === 'string' ? input : input.toString();
      const method = (init?.method ?? 'GET').toUpperCase();
      return method === 'POST' && url.includes('/api/sessions/K7QX/play-again');
    });

    expect(playAgainCall).toBeDefined();
    const requestInit = playAgainCall?.[1];
    const headers = new Headers(requestInit?.headers);
    expect(headers.get('X-Player-Token')).toBe('tok-host');
  });
});
