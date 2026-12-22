import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../hooks/useAuth';
import { Layout } from './Layout';

function renderAs(role: 'admin' | 'viewer') {
  globalThis.fetch = vi.fn((path: string) => Promise.resolve({
    ok: true, status: 200,
    json: () => Promise.resolve(path === '/api/session' ? { authenticated: true, role } : { status: 'ok', people: 3 }),
  })) as unknown as typeof fetch;
  render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <AuthProvider><Layout><p>contenu</p></Layout></AuthProvider>
    </MemoryRouter>,
  );
}

it("l'administrateur voit le menu Enrôler", async () => {
  renderAs('admin');
  expect(await screen.findByRole('link', { name: /Enrôler/ })).toBeInTheDocument();
});

it('le lecteur ne voit pas le menu Enrôler', async () => {
  renderAs('viewer');
  await waitFor(() => expect(screen.getByText(/Se déconnecter \(lecteur\)/)).toBeInTheDocument());
  expect(screen.queryByRole('link', { name: /Enrôler/ })).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: /Tableau de bord/ })).toBeInTheDocument();
});
