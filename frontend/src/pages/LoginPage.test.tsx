import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthProvider } from '../hooks/useAuth';
import LoginPage from './LoginPage';

function respond(status: number, body: unknown = null) {
  return Promise.resolve({ ok: status < 300, status, json: () => Promise.resolve(body) });
}

it('affiche l’erreur puis redirige vers la page demandée', async () => {
  const fetchMock = vi.fn()
    .mockImplementationOnce(() => respond(200, { authenticated: false }))       // GET /api/session
    .mockImplementationOnce(() => respond(401, { detail: 'Mot de passe incorrect.' }))
    .mockImplementationOnce(() => respond(204))                                  // POST /api/session
    .mockImplementationOnce(() => respond(200, { authenticated: true, role: 'admin' }));  // rôle
  globalThis.fetch = fetchMock as unknown as typeof fetch;

  render(
    <MemoryRouter initialEntries={['/login?next=/people']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/people" element={<p>page personnes</p>} />
        </Routes>
      </AuthProvider>
    </MemoryRouter>,
  );

  const input = screen.getByLabelText('Mot de passe opérateur');
  fireEvent.change(input, { target: { value: 'faux' } });
  fireEvent.click(screen.getByRole('button', { name: /se connecter/i }));
  expect(await screen.findByText('Mot de passe incorrect.')).toBeInTheDocument();
  expect(input).toHaveAttribute('aria-invalid', 'true');

  fireEvent.change(input, { target: { value: 'bon' } });
  fireEvent.click(screen.getByRole('button', { name: /se connecter/i }));
  await waitFor(() => expect(screen.getByText('page personnes')).toBeInTheDocument());
  expect(fetchMock).toHaveBeenCalledTimes(4);
});
