import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api/client';
import type { Dashboard, LogEntry } from '../api/types';
import { Avatar } from '../components/Avatar';
import { Icon } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { StatusBadge } from '../components/StatusBadge';
import { useAuth } from '../hooks/useAuth';
import { useInterval } from '../hooks/useInterval';
import { fmtDateTime, fmtRelative, fmtTime, isAlert, isToday, percent } from '../lib/format';

const REFRESH_MS = 5000;
type Filter = 'all' | 'ok' | 'alert';
const keyOf = (l: LogEntry) => `${l.id ?? ""}|${l.timestamp}|${l.user_name}`;

export default function DashboardPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [failed, setFailed] = useState(false);
  const [lastUpdate, setLastUpdate] = useState(Date.now());
  const [now, setNow] = useState(Date.now());
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');
  const [shown, setShown] = useState(15);
  // Lignes déjà vues : les nouvelles sont mises en évidence à leur arrivée.
  const knownKeys = useRef<Set<string> | null>(null);
  const [freshKeys, setFreshKeys] = useState<Set<string>>(new Set());

  // `force` : le premier chargement se fait même si l'onglet est en arrière-plan.
  const refresh = useCallback(async (force = false) => {
    if (document.hidden && !force) return;
    try {
      const d = await api.dashboard(100);
      const keys = new Set(d.logs.map(keyOf));
      setFreshKeys(knownKeys.current ? new Set([...keys].filter(k => !knownKeys.current!.has(k))) : new Set());
      knownKeys.current = keys;
      setData(d);
      setLastUpdate(Date.now());
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);

  useEffect(() => {
    refresh(true);
    const onVisible = () => { if (!document.hidden) refresh(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refresh]);
  useInterval(refresh, REFRESH_MS);
  useInterval(() => setNow(Date.now()), 1000);

  const rows = useMemo(() => {
    if (!data) return [];
    const q = query.trim().toLowerCase();
    return data.logs.filter(l =>
      (filter === 'all' || (filter === 'alert') === isAlert(l.liveness_status)) &&
      (!q || l.user_name.toLowerCase().includes(q)));
  }, [data, filter, query]);

  const seconds = Math.round((now - lastUpdate) / 1000);
  const updatedText = failed ? 'Hors connexion — nouvelle tentative…' : seconds < 3 ? 'À jour' : `Mis à jour il y a ${seconds} s`;
  const sbOk = data?.source === 'Supabase';

  return (
    <>
      <PageHeader title="Tableau de bord" sub="Présences et pointages, mis à jour en direct.">
        <span className={`updated ${failed ? 'stale' : ''}`}><span className="status-dot" /><span>{updatedText}</span></span>
        {data && (
          <span className="chip" title={sbOk ? 'Données synchronisées avec Supabase'
            : `Pointages enregistrés dans la base locale. Raison : ${data.supabase_status || 'inconnue'}`}>
            <Icon name="database" /><span>{data.source}</span>
          </span>
        )}
        <Link to="/scanner" className="btn btn-primary"><Icon name="scan" />Ouvrir le scanner</Link>
      </PageHeader>

      {data && !sbOk && (
        <div className="card notice" role="status">
          <Icon name="database" />
          <div><strong>Supabase non utilisé — pointages enregistrés en local.</strong>
            <span className="muted"> Raison : {data.supabase_status || 'raison inconnue'}. Diagnostic : <span className="mono">python scripts/diagnostic_supabase.py</span></span>
          </div>
        </div>
      )}

      <Stats data={data} />

      <div className="dash-grid">
        <section className="card" aria-labelledby="journal-title">
          <div className="card-header">
            <h2 id="journal-title">Journal des pointages</h2>
            <span className="count-badge">{rows.length}</span>
          </div>
          <div className="toolbar">
            <div className="input-icon">
              <Icon name="search" />
              <input type="search" className="input" placeholder="Rechercher une personne" aria-label="Rechercher une personne"
                value={query} onChange={e => { setQuery(e.target.value); setShown(15); }} />
            </div>
            <div className="segmented" role="group" aria-label="Filtrer">
              {([['all', 'Tous'], ['ok', 'Vérifiés'], ['alert', 'Alertes']] as const).map(([value, label]) => (
                <button key={value} type="button" aria-pressed={filter === value}
                  onClick={() => { setFilter(value); setShown(15); }}>{label}</button>
              ))}
            </div>
          </div>
          <table className="table">
            <thead><tr><th>Personne</th><th>Sécurité</th><th>Confiance</th><th>Heure</th></tr></thead>
            <tbody>
              {rows.slice(0, shown).map(l => {
                const score = percent(l.confidence_score);
                return (
                  <tr key={keyOf(l)} className={freshKeys.has(keyOf(l)) ? 'row-new' : ''}>
                    <td><div className="person-cell"><Avatar name={l.user_name} id={l.person_id} /><span>{l.user_name}</span></div></td>
                    <td className="col-status"><StatusBadge status={l.liveness_status} /></td>
                    <td className="col-score">
                      <div className="score"><div className="score-bar"><span style={{ width: `${score}%` }} /></div>
                        <span className="score-val">{score}%</span></div>
                    </td>
                    <td className="col-time time-cell" title={fmtDateTime(l.timestamp)}>
                      {fmtRelative(l.timestamp, new Date(now))}
                      <span className="abs">{isToday(l.timestamp) ? fmtTime(l.timestamp) : fmtDateTime(l.timestamp)}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {rows.length > shown && (
            <div style={{ padding: '12px 20px', borderTop: '1px solid var(--border)' }}>
              <button type="button" className="btn btn-secondary btn-block" onClick={() => setShown(s => s + 25)}>
                Afficher plus ({rows.length - shown} restants)
              </button>
            </div>
          )}
          {data && rows.length === 0 && (
            <div className="empty">
              <Icon name="scan" />
              <strong>{data.logs.length ? 'Aucun résultat' : 'Aucun pointage pour le moment'}</strong>
              <span>{data.logs.length ? 'Modifiez la recherche ou le filtre.' : 'Ouvrez le scanner et passez devant la caméra.'}</span>
            </div>
          )}
        </section>

        <section className="card" aria-labelledby="presence-title">
          <div className="card-header">
            <h2 id="presence-title">Présence du jour</h2>
            <Link className="btn btn-ghost" to="/people" style={{ minHeight: 32, padding: '4px 10px', fontSize: 13 }}>Gérer</Link>
          </div>
          {data && <Presence data={data} />}
        </section>
      </div>
    </>
  );
}

function Stats({ data }: { data: Dashboard | null }) {
  const stats = data?.stats;
  const present = stats?.present_today.length ?? 0;
  const last = data?.logs.find(l => !isAlert(l.liveness_status));
  return (
    <div className="stats-row">
      <div className="card stat">
        <span className="stat-label"><Icon name="users" />Présents aujourd'hui</span>
        <span className="stat-value">{stats ? <>{present} <small>/ {stats.registered}</small></> : '—'}</span>
        <div className="meter" aria-hidden="true">
          <span style={{ width: stats?.registered ? `${(present / stats.registered) * 100}%` : '0' }} />
        </div>
      </div>
      <div className="card stat">
        <span className="stat-label"><Icon name="check" />Pointages aujourd'hui</span>
        <span className="stat-value">{stats ? stats.today : '—'}</span>
        <span className="stat-foot">
          {stats && (stats.today ? `${present} personne${present > 1 ? 's' : ''} différente${present > 1 ? 's' : ''}` : 'aucun passage')}
        </span>
      </div>
      <div className="card stat">
        <span className="stat-label"><Icon name="clock" />Dernier passage</span>
        <span className="stat-value" style={{ fontSize: 20, paddingTop: 6 }}>{last ? last.user_name : '—'}</span>
        <span className="stat-foot">{last ? fmtRelative(last.timestamp) : ''}</span>
      </div>
      <div className={`card stat ${stats?.alerts ? 'alert' : ''}`}>
        <span className="stat-label"><Icon name="alert" />Alertes anti-fraude</span>
        <span className="stat-value">{stats ? stats.alerts : '—'}</span>
        <span className="stat-foot">aujourd'hui · photos ou écrans détectés</span>
      </div>
    </div>
  );
}

function Presence({ data }: { data: Dashboard }) {
  const { isAdmin } = useAuth();
  const { stats, logs, person_ids: ids } = data;
  if (stats.registered === 0) {
    return (
      <div className="empty">
        <strong>Aucune personne enregistrée</strong>
        {isAdmin && <Link className="btn btn-primary" to="/register">Enrôler une personne</Link>}
      </div>
    );
  }
  // Heure d'arrivée = premier pointage vérifié de la journée (logs du plus récent au plus ancien).
  const arrival: Record<string, string> = {};
  logs.filter(l => isToday(l.timestamp) && !isAlert(l.liveness_status)).forEach(l => { arrival[l.user_name] = l.timestamp; });
  const present = [...stats.present_today].sort(
    (a, b) => new Date(arrival[a] ?? 0).getTime() - new Date(arrival[b] ?? 0).getTime());
  return (
    <>
      {present.length > 0 && <>
        <p className="presence-section">Présents · {present.length}</p>
        <ul className="presence-list">
          {present.map(n => (
            <li key={n} className="presence-item">
              <Avatar name={n} id={ids[n]} />
              <div className="face-info"><span className="face-name">{n}</span>
                <span className="event-time">arrivé(e) à {fmtTime(arrival[n])}</span></div>
              <span className="badge badge-ok">Présent</span>
            </li>
          ))}
        </ul>
      </>}
      {stats.absent_today.length > 0 && <>
        <p className="presence-section">Absents · {stats.absent_today.length}</p>
        <ul className="presence-list">
          {stats.absent_today.map(n => (
            <li key={n} className="presence-item absent">
              <Avatar name={n} id={ids[n]} />
              <div className="face-info"><span className="face-name">{n}</span>
                <span className="event-time">pas encore vu(e)</span></div>
            </li>
          ))}
        </ul>
      </>}
    </>
  );
}
