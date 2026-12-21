import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { api, UNAUTHORIZED_EVENT } from '../api/client';
import type { Role } from '../api/types';

type State = 'loading' | 'in' | 'out';
interface Auth {
  state: State;
  role: Role | null;
  /** administrateur : peut enrôler, renommer, retirer (le serveur le vérifie aussi) */
  isAdmin: boolean;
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
  const [role, setRole] = useState<Role | null>(null);

  const refresh = useCallback(async () => {
    try {
      const s = await api.session();
      setRole(s.role);
      setState(s.authenticated ? 'in' : 'out');
    } catch {
      setRole(null);
      setState('out');
    }
  }, []);

  useEffect(() => {
    refresh();
    // Toute réponse 401 de l'API (session expirée, serveur redémarré) ramène à la connexion.
    const onUnauthorized = () => { setRole(null); setState('out'); };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, [refresh]);

  const login = useCallback(async (password: string) => {
    await api.login(password);
    await refresh();                  // le rôle dépend du mot de passe utilisé
  }, [refresh]);

  const logout = useCallback(async () => {
    await api.logout().catch(() => {});
    setRole(null);
    setState('out');
  }, []);

  return (
    <AuthContext.Provider value={{ state, role, isAdmin: role === 'admin', login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}
