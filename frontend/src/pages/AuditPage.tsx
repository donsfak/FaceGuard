import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, ApiError } from '../api/client';
import type { AuditEntry } from '../api/types';
import { Icon, type IconName } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { useToast } from '../components/Toast';
import { fmtDateTime, fmtRelative, fmtTime, isToday } from '../lib/format';

type Filter = 'all' | 'people' | 'session';

interface ActionInfo { label: string; badge: string; icon: IconName; fallback: string; group: Filter | null }

const ACTIONS: Record<AuditEntry['action'], ActionInfo> = {
  login: { label: 'Connexion', badge: '', icon: 'lock', fallback: 'Connexion réussie', group: 'session' },
  login_failed: { label: 'Échec de connexion', badge: 'badge-danger', icon: 'alert', fallback: 'Mot de passe refusé', group: 'session' },
  login_blocked: { label: 'Connexion bloquée', badge: 'badge-danger', icon: 'lock', fallback: 'Trop de tentatives : mot de passe non vérifié', group: 'session' },
  logout: { label: 'Déconnexion', badge: '', icon: 'logout', fallback: 'Session fermée', group: 'session' },
  enroll: { label: 'Enrôlement', badge: 'badge-ok', icon: 'user-plus', fallback: 'Personne enrôlée', group: 'people' },
  rename: { label: 'Renommage', badge: 'badge-info', icon: 'edit', fallback: 'Personne renommée', group: 'people' },
  delete: { label: 'Retrait', badge: 'badge-warn', icon: 'trash', fallback: 'Personne retirée', group: 'people' },
};

const ACTORS: Record<string, string> = { admin: 'Administrateur', viewer: 'Lecteur', '?': 'Non connecté' };

/** Action inconnue (serveur plus récent que l'interface) : affichée telle quelle. */
const describe = (e: AuditEntry): ActionInfo =>
  ACTIONS[e.action] ?? { label: e.action, badge: '', icon: 'dots', fallback: '', group: null };

export default function AuditPage() {
  const toast = useToast();
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');

  const load = useCallback(async (manual = false) => {
    setLoading(true);
    try {
      setEntries(await api.audit());
      setFailed(false);
    } catch (err) {
      const reason = err instanceof ApiError ? err.message : 'serveur injoignable';
      if (manual) toast(`Impossible d'actualiser le journal : ${reason}`, 'error');
      else setFailed(true);
    } finally {
      setLoading(false);
    }
  }, [toast]);
  useEffect(() => { load(); }, [load]);

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (entries ?? []).filter(e => {
      const d = describe(e);
      return (filter === 'all' || d.group === filter) &&
        (!q || [e.detail, d.label, d.fallback, e.ip ?? ''].some(t => t.toLowerCase().includes(q)));
    });
  }, [entries, filter, query]);

  return (
    <>
      <PageHeader title="Journal d'audit" sub="Qui a fait quoi, et quand : connexions et modifications des personnes.">
        <button type="button" className="btn btn-secondary" onClick={() => load(true)} disabled={loading}>
          <Icon name="refresh" />Actualiser
        </button>
      </PageHeader>

      <section className="card" aria-labelledby="audit-title">
        <div className="card-header">
          <h2 id="audit-title">Dernières actions</h2>
          <span className="count-badge">{rows.length}</span>
        </div>
        {!!entries?.length && (
          <div className="toolbar">
            <div className="input-icon">
              <Icon name="search" />
              <input type="search" className="input" placeholder="Rechercher" aria-label="Rechercher dans le journal"
                value={query} onChange={e => setQuery(e.target.value)} />
            </div>
            <div className="segmented" role="group" aria-label="Filtrer">
              {([['all', 'Tous'], ['people', 'Personnes'], ['session', 'Connexions']] as const).map(([value, label]) => (
                <button key={value} type="button" aria-pressed={filter === value}
                  onClick={() => setFilter(value)}>{label}</button>
              ))}
            </div>
          </div>
        )}
        {!!rows.length && (
          <table className="table">
            <thead><tr><th>Événement</th><th>Type</th><th>Origine</th><th>Heure</th></tr></thead>
            <tbody>
              {rows.map(e => {
                const d = describe(e);
                return (
                  <tr key={e.id}>
                    <td>{e.detail || d.fallback}</td>
                    <td className="col-status"><span className={`badge ${d.badge}`}><Icon name={d.icon} />{d.label}</span></td>
                    <td className="time-cell">{ACTORS[e.actor] ?? e.actor}{e.ip && <span className="abs">{e.ip}</span>}</td>
                    <td className="col-time time-cell" title={fmtDateTime(e.timestamp)}>
                      {fmtRelative(e.timestamp)}
                      <span className="abs">{isToday(e.timestamp) ? fmtTime(e.timestamp) : fmtDateTime(e.timestamp)}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {failed && (
          <div className="empty">
            <Icon name="alert" />
            <strong>Journal indisponible</strong>
            <span>Le serveur n'a pas répondu. Réessayez avec le bouton Actualiser.</span>
          </div>
        )}
        {entries && rows.length === 0 && (
          <div className="empty">
            <Icon name="lock" />
            <strong>{entries.length ? 'Aucun résultat' : 'Aucune action enregistrée'}</strong>
            <span>{entries.length ? 'Modifiez la recherche ou le filtre.'
              : 'Les connexions et les modifications des personnes apparaîtront ici.'}</span>
          </div>
        )}
      </section>
    </>
  );
}
