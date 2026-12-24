import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import { useAuth } from '../hooks/useAuth';
import { useHealth } from '../hooks/useHealth';
import { Icon, type IconName } from './Icon';

/** `short` : libellé de la barre du bas sur mobile, quand le libellé complet n'y tient pas. */
const NAV: { to: string; label: string; short?: string; icon: IconName; adminOnly?: boolean }[] = [
  { to: '/', label: 'Tableau de bord', short: 'Accueil', icon: 'grid' },
  { to: '/scanner', label: 'Scanner', icon: 'scan' },
  { to: '/register', label: 'Enrôler', icon: 'user-plus', adminOnly: true },
  { to: '/people', label: 'Personnes', icon: 'users' },
  { to: '/audit', label: 'Journal', icon: 'lock', adminOnly: true },
];

function SystemStatus({ compact = false }: { compact?: boolean }) {
  const health = useHealth();
  const down = health === 'down';
  const ok = !!health && !down;
  const people = ok && typeof health === 'object' ? health.people : undefined;
  const text = down ? 'Serveur injoignable'
    : !ok ? (compact ? '…' : 'Connexion au serveur…')
    : compact || people == null ? 'En ligne'
    : `IA en ligne · ${people} personne${people > 1 ? 's' : ''}`;
  return (
    <span className={`system-status ${compact ? 'compact' : ''} ${ok ? 'ok' : ''} ${down ? 'down' : ''}`}
      role="status" aria-live="polite">
      <span className="status-dot" />
      <span className="system-status-text">{text}</span>
    </span>
  );
}

function Brand({ withSub = false }: { withSub?: boolean }) {
  return (
    <Link className="brand" to="/">
      <span className="brand-mark" aria-hidden="true"><Icon name="scan" /></span>
      {withSub ? (
        <span className="brand-text">
          <span className="brand-name">FaceGuard</span>
          <span className="brand-sub">Contrôle d'accès IA</span>
        </span>
      ) : <span className="brand-name">FaceGuard</span>}
    </Link>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const { logout, isAdmin } = useAuth();
  return (
    <>
      <a className="skip-link" href="#main">Aller au contenu</a>
      <div className="app-shell">
        <header className="mobile-topbar">
          <Brand />
          <span className="mobile-topbar-actions">
            <SystemStatus compact />
            <button type="button" className="btn btn-ghost btn-icon" title="Se déconnecter" aria-label="Se déconnecter"
              onClick={logout}>
              <Icon name="logout" />
            </button>
          </span>
        </header>
        <nav className="sidebar" aria-label="Navigation principale">
          <Brand withSub />
          <div className="nav-links">
            {NAV.filter(item => isAdmin || !item.adminOnly).map(item => (
              <NavLink key={item.to} to={item.to} end={item.to === '/'}
                className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
                <Icon name={item.icon} />
                {item.short ? <><span className="nav-full">{item.label}</span><span className="nav-short">{item.short}</span></>
                  : <span>{item.label}</span>}
              </NavLink>
            ))}
          </div>
          <div className="logout-form">
            <button type="button" className="btn btn-ghost btn-block" onClick={logout}
              title={isAdmin ? 'Connecté en administrateur' : 'Connecté en lecteur (consultation et pointage)'}>
              <Icon name="logout" />Se déconnecter{isAdmin ? '' : ' (lecteur)'}
            </button>
          </div>
          <SystemStatus />
        </nav>
        <main className="content" id="main" tabIndex={-1}>{children}</main>
      </div>
    </>
  );
}

/** En-tête de page commun : titre, sous-titre, actions à droite. */
export function PageHeader({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {sub && <p className="page-sub">{sub}</p>}
      </div>
      {children && <div className="header-actions">{children}</div>}
    </header>
  );
}
