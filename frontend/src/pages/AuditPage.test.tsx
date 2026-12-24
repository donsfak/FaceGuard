import { fireEvent, render, screen, within } from '@testing-library/react';
import type { AuditEntry } from '../api/types';
import AuditPage from './AuditPage';

const NOW = new Date().toISOString();
const ENTRIES: AuditEntry[] = [
  { id: 4, timestamp: NOW, actor: '?', ip: '10.0.0.9', action: 'login_failed', target_id: null, detail: '' },
  { id: 3, timestamp: NOW, actor: 'admin', ip: '127.0.0.1', action: 'delete', target_id: 'p1', detail: 'Alice' },
  { id: 2, timestamp: NOW, actor: 'admin', ip: '127.0.0.1', action: 'enroll', target_id: 'p1', detail: 'Alice : 8 photo(s) enrôlée(s)' },
  { id: 1, timestamp: NOW, actor: 'admin', ip: '127.0.0.1', action: 'login', target_id: null, detail: '' },
];

function serve(response: { ok: boolean; status: number; body: unknown }) {
  globalThis.fetch = vi.fn(() => Promise.resolve({
    ok: response.ok, status: response.status, json: () => Promise.resolve(response.body),
  })) as unknown as typeof fetch;
}

it('affiche chaque action avec son type, son origine et un texte par défaut', async () => {
  serve({ ok: true, status: 200, body: ENTRIES });
  render(<AuditPage />);
  const rows = await screen.findAllByRole('row');
  expect(rows).toHaveLength(5); // en-tête + 4 actions
  const [, failed, , enroll, login] = rows as [HTMLElement, HTMLElement, HTMLElement, HTMLElement, HTMLElement];
  expect(within(failed).getByText('Mot de passe refusé')).toBeInTheDocument();
  expect(within(failed).getByText('Échec de connexion')).toHaveClass('badge-danger');
  expect(within(failed).getByText(/Non connecté/)).toBeInTheDocument();
  expect(within(failed).getByText(/10\.0\.0\.9/)).toBeInTheDocument();
  expect(within(enroll).getByText('Alice : 8 photo(s) enrôlée(s)')).toBeInTheDocument();
  expect(within(login).getByText('Connexion réussie')).toBeInTheDocument();
});

it('filtre par catégorie et par recherche', async () => {
  serve({ ok: true, status: 200, body: ENTRIES });
  render(<AuditPage />);
  await screen.findAllByRole('row');
  fireEvent.click(screen.getByRole('button', { name: 'Personnes' }));
  expect(screen.getAllByRole('row')).toHaveLength(3);
  fireEvent.click(screen.getByRole('button', { name: 'Connexions' }));
  expect(screen.getAllByRole('row')).toHaveLength(3);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: '10.0.0' } });
  expect(screen.getAllByRole('row')).toHaveLength(2);
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } });
  expect(screen.getByText('Aucun résultat')).toBeInTheDocument();
});

it('journal vide', async () => {
  serve({ ok: true, status: 200, body: [] });
  render(<AuditPage />);
  expect(await screen.findByText('Aucune action enregistrée')).toBeInTheDocument();
  expect(screen.queryByRole('table')).not.toBeInTheDocument();
});

it('serveur en erreur : le journal est signalé indisponible', async () => {
  serve({ ok: false, status: 500, body: { detail: 'panne' } });
  render(<AuditPage />);
  expect(await screen.findByText('Journal indisponible')).toBeInTheDocument();
});

it('signale les tentatives refusées pendant un blocage', async () => {
  serve({ ok: true, status: 200, body: [
    { id: 5, timestamp: NOW, actor: '?', ip: '10.0.0.9', action: 'login_blocked', target_id: null, detail: '' },
  ] });
  render(<AuditPage />);
  const [, row] = (await screen.findAllByRole('row')) as [HTMLElement, HTMLElement];
  expect(within(row).getByText('Connexion bloquée')).toHaveClass('badge-danger');
  expect(within(row).getByText('Trop de tentatives : mot de passe non vérifié')).toBeInTheDocument();
});
