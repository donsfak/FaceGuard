import { api, ApiError, UNAUTHORIZED_EVENT } from './client';

function mockFetch(status: number, body: unknown) {
  globalThis.fetch = vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body),
  }) as unknown as typeof fetch;
}

afterEach(() => vi.restoreAllMocks());

it('erreur simple de FastAPI', async () => {
  mockFetch(409, { detail: '« BOB » est déjà le nom d\'une autre personne.' });
  await expect(api.renamePerson('id', 'BOB')).rejects.toMatchObject({ status: 409, message: expect.stringContaining('BOB') });
});

it("erreur d'enrôlement avec photos écartées", async () => {
  mockFetch(400, { detail: { message: 'Visage exploitable sur 3 photo(s)', rejected: [{ file: 'a.jpg', reason: 'flou' }] } });
  const err = await api.enroll('Kadi', []).catch(e => e as ApiError);
  expect(err).toBeInstanceOf(ApiError);
  expect((err as ApiError).rejected).toEqual([{ file: 'a.jpg', reason: 'flou' }]);
});

it('401 : session expirée -> événement global', async () => {
  const listener = vi.fn();
  window.addEventListener(UNAUTHORIZED_EVENT, listener);
  mockFetch(401, { detail: 'Authentification requise.' });
  await expect(api.people()).rejects.toBeInstanceOf(ApiError);
  expect(listener).toHaveBeenCalledTimes(1);
  // Un mauvais mot de passe n'est pas une session expirée.
  await expect(api.login('faux')).rejects.toBeInstanceOf(ApiError);
  expect(listener).toHaveBeenCalledTimes(1);
  window.removeEventListener(UNAUTHORIZED_EVENT, listener);
});

it('envoie du JSON', async () => {
  mockFetch(204, null);
  await api.login('secret');
  const [path, init] = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0]!;
  expect(path).toBe('/api/session');
  expect(init.method).toBe('POST');
  expect(init.body).toBe('{"password":"secret"}');
  expect(new Headers(init.headers).get('Content-Type')).toBe('application/json');
});
