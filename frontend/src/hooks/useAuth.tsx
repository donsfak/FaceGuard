import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { api, UNAUTHORIZED_EVENT } from '../api/client';

type State = 'loading' | 'in' | 'out';
interface Auth {
  state: State;
  login: (password: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth hors de <AuthProvider>');
  return ctx;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>('loading');

  useEffect(() => {
    api.session().then(s => setState(s.authenticated ? 'in' : 'out')).catch(() => setState('out'));
    // Toute réponse 401 de l'API (session expirée, serveur redémarré) ramène à la connexion.
    const onUnauthorized = () => setState('out');
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const login = useCallback(async (password: string) => {
    await api.login(password);
    setState('in');
  }, []);

  const logout = useCallback(async () => {
    await api.logout().catch(() => {});
    setState('out');
  }, []);

  return <AuthContext.Provider value={{ state, login, logout }}>{children}</AuthContext.Provider>;
}
