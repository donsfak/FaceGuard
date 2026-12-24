import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import ScannerPage from './ScannerPage';

/** Faux WebSocket : compte les connexions ouvertes par la page. */
class FakeSocket {
  static instances: FakeSocket[] = [];
  static OPEN = 1;
  readyState = 1;
  onopen: (() => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  closed = false;
  constructor(readonly url: string) { FakeSocket.instances.push(this); }
  send() {}
  close() { this.closed = true; this.readyState = 3; }
}

beforeEach(() => {
  FakeSocket.instances = [];
  // Les réglages (effet miroir, points du visage) sont gardés dans localStorage, que
  // jsdom partage entre les tests du fichier : chaque test part des réglages par défaut.
  localStorage.clear();
  vi.stubGlobal('WebSocket', FakeSocket);
  // jsdom n'a ni canvas 2D ni caméra : le minimum pour que la page s'affiche.
  const ctx = new Proxy({ canvas: { width: 640, height: 480 } }, {
    get: (target, key) => (key in target ? (target as Record<string | symbol, unknown>)[key] : () => ({ width: 10 })),
  });
  HTMLCanvasElement.prototype.getContext = vi.fn(() => ctx) as unknown as HTMLCanvasElement['getContext'];
  globalThis.fetch = vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ logs: [] }) })) as unknown as typeof fetch;
});
afterEach(() => {
  // Ici et non en fin de test : un test en échec ne laisse pas les faux minuteurs aux suivants.
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function renderScanner() {
  render(
    <MemoryRouter>
      <ScannerPage />
    </MemoryRouter>,
  );
}

it("basculer le miroir ou les points du visage ne rouvre pas le WebSocket", async () => {
  renderScanner();
  await act(async () => {});
  expect(FakeSocket.instances).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Effet miroir' }));
  fireEvent.click(screen.getByRole('button', { name: 'Afficher les points du visage' }));
  fireEvent.keyDown(document.body, { key: 'm' });
  await act(async () => {});
  // Avant le correctif : une nouvelle connexion (et un suivi vierge côté serveur) à chaque bascule.
  expect(FakeSocket.instances).toHaveLength(1);
  expect(FakeSocket.instances[0]!.closed).toBe(false);
});

it("une connexion fermée en quittant la page ne se reconnecte pas", async () => {
  vi.useFakeTimers();
  render(
    <MemoryRouter>
      <ScannerPage />
    </MemoryRouter>,
  ).unmount();
  const first = FakeSocket.instances[0]!;
  expect(first.closed).toBe(true);
  first.onclose?.({ code: 1006 });           // l'événement « close » arrive après le nettoyage
  vi.advanceTimersByTime(10000);
  expect(FakeSocket.instances).toHaveLength(1);
});

it("défi anti-rejeu : consigne du serveur et flèche du côté demandé, selon l'effet miroir", async () => {
  renderScanner();
  await act(async () => {});
  const face = {
    box: [100, 100, 200, 220], kps: [], identity: 'alice', person_id: 'id-a', similarity: 0.8,
    liveness: 'Analyse...', is_real: false, track_id: 1, liveness_progress: 0.33,
    liveness_hint: 'Tournez la tête vers votre gauche', challenge_direction: 'gauche', live_score: null, confirmed: false,
  };
  await act(async () => {
    FakeSocket.instances[0]!.onmessage?.({ data: JSON.stringify({ faces: [face], frame_size: [640, 480] }) });
  });
  const hint = document.querySelector('.turn-hint')!;
  expect(hint.textContent).toContain('Tournez la tête vers votre gauche');
  const [left, , right] = Array.from(hint.querySelectorAll('.turn-hint-arrows > span'));
  // Effet miroir (par défaut) : la gauche de la personne est à gauche de l'écran.
  expect(left!.className).not.toContain('turn-hint-off');
  expect(right!.className).toContain('turn-hint-off');
  // Sans miroir, l'image brute de la caméra montre sa gauche à droite de l'écran.
  fireEvent.click(screen.getByRole('button', { name: 'Effet miroir' }));
  expect(left!.className).toContain('turn-hint-off');
  expect(right!.className).not.toContain('turn-hint-off');
});
