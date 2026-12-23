// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('./realtime', () => ({
  connectLobbyRealtime: vi.fn((opts: { onConnectedChange?: (connected: boolean) => void }) => {
    opts?.onConnectedChange?.(true);
    return () => {};
  }),
}));

vi.mock('../game/MusicEditor', () => ({
  MusicEditor: () => null,
  default: () => null,
}));

vi.mock('../game/PromptSubmission', () => ({
  PromptSubmission: () => null,
  default: () => null,
}));

vi.mock('../game/Endgame', () => ({
  Endgame: () => null,
  default: () => null,
}));

import { LobbyRoom } from './LobbyRoom';

function jsonResponse(data: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(data),
    text: () => Promise.resolve(JSON.stringify(data)),
  } as Response;
}

function makeLobbyState(overrides: Record<string, unknown> = {}) {
  return {
    session_code: 'K7QX',
    status: 'lobby',
    state_version: 2,
    max_players: 6,
    relay_circles: 1,
    game_mode: 'player_created',
    challenge_theme: null,
    current_round: 0,
    total_rounds: 0,
    players: [
      { player_id: 'p1', name: 'Host', is_host: true, is_ready: true },
      { player_id: 'p2', name: 'Alice', is_host: false, is_ready: true },
      { player_id: 'p3', name: 'Bob', is_host: false, is_ready: true },
    ],
    prompted_player_ids: [],
    submitted_player_ids: [],
    round_deadline: null,
    ...overrides,
  };
}

function makeSession(playerId: string, token: string, name: string) {
  return {
    session_code: 'K7QX',
    player_id: playerId,
    player_token: token,
    player_name: name,
  } as Parameters<typeof LobbyRoom>[0]['session'];
}

describe('P2 LobbyRoom contract', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('shows Game mode defaulting to player_created and hides Challenge theme until ai_secret is selected', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(makeLobbyState())));
    vi.stubGlobal('fetch', fetchMock);

    render(
      <LobbyRoom
        session={makeSession('p1', 'tok-1', 'Host')}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    const modeSelect = (await screen.findByLabelText(/game mode/i)) as HTMLSelectElement;
    expect(modeSelect.value).toBe('player_created');
    expect(screen.queryByLabelText(/challenge theme/i)).toBeNull();

    fireEvent.change(modeSelect, { target: { value: 'ai_secret' } });
    expect(screen.getByLabelText(/challenge theme/i)).toBeTruthy();
  });

  it('does not show Game mode or Challenge theme to non-host players', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse(makeLobbyState())));
    vi.stubGlobal('fetch', fetchMock);

    render(
      <LobbyRoom
        session={makeSession('p2', 'tok-2', 'Alice')}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    await screen.findByText('Alice');
    expect(screen.queryByLabelText(/game mode/i)).toBeNull();
    expect(screen.queryByLabelText(/challenge theme/i)).toBeNull();
  });

  it('sends game_mode ai_secret and challenge_theme "Space Opera" when starting game', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/start') && init?.method === 'POST') {
        return Promise.resolve(
          jsonResponse(
            makeLobbyState({
              status: 'composing',
              state_version: 3,
              game_mode: 'ai_secret',
              challenge_theme: 'Space Opera',
              current_round: 1,
              total_rounds: 3,
            }),
          ),
        );
      }
      return Promise.resolve(jsonResponse(makeLobbyState()));
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <LobbyRoom
        session={makeSession('p1', 'tok-1', 'Host')}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    const modeSelect = await screen.findByLabelText(/game mode/i);
    fireEvent.change(modeSelect, { target: { value: 'ai_secret' } });

    const themeInput = screen.getByLabelText(/challenge theme/i);
    fireEvent.change(themeInput, { target: { value: 'Space Opera' } });

    const startButton = screen.getByRole('button', { name: /start game/i });
    fireEvent.click(startButton);

    await waitFor(() => {
      const startCall = fetchMock.mock.calls.find(
        ([url, init]) => String(url).endsWith('/api/sessions/K7QX/start') && init?.method === 'POST',
      );
      expect(startCall).toBeDefined();
      const body = JSON.parse(String(startCall![1]?.body));
      expect(body.game_mode).toBe('ai_secret');
      expect(body.challenge_theme).toBe('Space Opera');
    });
  });

  it('sends game_mode ai_secret and challenge_theme null when theme is blank', async () => {
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/start') && init?.method === 'POST') {
        return Promise.resolve(
          jsonResponse(
            makeLobbyState({
              status: 'composing',
              state_version: 3,
              game_mode: 'ai_secret',
              challenge_theme: null,
              current_round: 1,
              total_rounds: 3,
            }),
          ),
        );
      }
      return Promise.resolve(jsonResponse(makeLobbyState()));
    });
    vi.stubGlobal('fetch', fetchMock);

    render(
      <LobbyRoom
        session={makeSession('p1', 'tok-1', 'Host')}
        onExit={vi.fn()}
        onOpenEditor={vi.fn()}
      />,
    );

    const modeSelect = await screen.findByLabelText(/game mode/i);
    fireEvent.change(modeSelect, { target: { value: 'ai_secret' } });

    const themeInput = screen.getByLabelText(/challenge theme/i);
    fireEvent.change(themeInput, { target: { value: '   ' } });

    const startButton = screen.getByRole('button', { name: /start game/i });
    fireEvent.click(startButton);

    await waitFor(() => {
      const startCall = fetchMock.mock.calls.find(
        ([url, init]) => String(url).endsWith('/api/sessions/K7QX/start') && init?.method === 'POST',
      );
      expect(startCall).toBeDefined();
      const body = JSON.parse(String(startCall![1]?.body));
      expect(body.game_mode).toBe('ai_secret');
      expect(body.challenge_theme).toBeNull();
    });
  });
});
