// Accès à l'API FastAPI. Même origine : le cookie de session part tout seul.
import type {
  AuditEntry, CheckFaceResult, Dashboard, EnrollConfig, EnrollResult, Health, PersonSummary, Rejection, SessionState,
} from './types';

/** Émis quand le serveur répond 401 : la session a expiré (ou le serveur a redémarré). */
export const UNAUTHORIZED_EVENT = 'faceguard:unauthorized';

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly rejected: Rejection[] = []) {
    super(message);
  }
}

/** FastAPI renvoie `detail` sous trois formes : texte, objet {message, rejected}, ou liste de validation. */
function errorFrom(status: number, body: unknown): ApiError {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') return new ApiError(detail, status);
  if (Array.isArray(detail)) {
    return new ApiError(detail.map(d => (d as { msg?: string }).msg ?? '').join(' ; '), status);
  }
  if (detail && typeof detail === 'object') {
    const d = detail as { message?: string; rejected?: Rejection[] };
    return new ApiError(d.message ?? `Erreur serveur (${status})`, status, d.rejected ?? []);
  }
  return new ApiError(`Erreur serveur (${status})`, status);
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const response = await fetch(path, { ...init, headers, cache: 'no-store' });
  const body: unknown = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 && path !== '/api/session') {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    throw errorFrom(response.status, body);
  }
  return body as T;
}

const json = (data: unknown): RequestInit => ({ body: JSON.stringify(data) });

export const api = {
  session: () => request<SessionState>('/api/session'),
  login: (password: string) => request<null>('/api/session', { method: 'POST', ...json({ password }) }),
  logout: () => request<null>('/api/session', { method: 'DELETE' }),
  health: () => request<Health>('/health'),
  config: () => request<EnrollConfig>('/api/config'),
  dashboard: (limit = 100) => request<Dashboard>(`/api/logs?limit=${limit}`),
  people: () => request<PersonSummary[]>('/api/people'),
  audit: (limit = 200) => request<AuditEntry[]>(`/api/audit?limit=${limit}`),
  renamePerson: (id: string, name: string) =>
    request<{ name: string; message: string }>(`/api/people/${encodeURIComponent(id)}/rename`,
      { method: 'POST', ...json({ name }) }),
  deletePerson: (id: string) =>
    request<{ message: string }>(`/api/people/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  checkFace: (image: Blob, mode: 'camera' | 'import') => {
    const form = new FormData();
    form.append('file', image, mode === 'import' ? 'import.jpg' : 'check.jpg');
    form.append('mode', mode);
    return request<CheckFaceResult>('/api/check-face', { method: 'POST', body: form });
  },
  enroll: (name: string, photos: { blob: Blob; filename: string }[]) => {
    const form = new FormData();
    form.append('name', name);
    photos.forEach(p => form.append('files', p.blob, p.filename));
    return request<EnrollResult>('/api/enrollments', { method: 'POST', body: form });
  },
};

export const photoUrl = (personId: string) => `/api/people/${encodeURIComponent(personId)}/photo`;
