import { useCallback, useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Health } from '../api/types';
import { useInterval } from './useInterval';

/** État réel du serveur : chargé immédiatement (même onglet en arrière-plan), puis
 *  rafraîchi toutes les 20 s et au retour sur l'onglet (pas de requêtes inutiles
 *  tant que l'onglet est masqué). */
export function useHealth(): Health | null | 'down' {
  const [health, setHealth] = useState<Health | null | 'down'>(null);
  const load = useCallback(() => { api.health().then(setHealth).catch(() => setHealth('down')); }, []);
  useEffect(() => {
    load();
    const onVisible = () => { if (!document.hidden) load(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [load]);
  useInterval(() => { if (!document.hidden) load(); }, 20000);
  return health;
}
