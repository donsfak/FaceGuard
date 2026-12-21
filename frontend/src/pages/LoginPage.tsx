import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ApiError } from '../api/client';
import { Icon } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { useAuth } from '../hooks/useAuth';
import { safeNext } from '../lib/format';

export default function LoginPage() {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await login(password);
      navigate(safeNext(params.get('next')), { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Serveur injoignable.');
      setPassword('');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="app-shell no-nav">
      <main className="content" id="main">
        <div className="login-wrap">
          <Link className="brand" to="/login">
            <span className="brand-mark" aria-hidden="true"><Icon name="scan" /></span>
            <span className="brand-text">
              <span className="brand-name">FaceGuard</span>
              <span className="brand-sub">Contrôle d'accès IA</span>
            </span>
          </Link>
          <PageHeader title="Connexion" sub="Espace réservé à l'opérateur du poste de contrôle." />
          <section className="card" aria-label="Connexion">
            <form className="login-body" onSubmit={submit}>
              <div className={`field ${error ? 'invalid' : ''}`}>
                <label className="label" htmlFor="password">Mot de passe opérateur</label>
                <input className="input" type="password" id="password" autoComplete="current-password" required
                  autoFocus value={password} onChange={e => setPassword(e.target.value)}
                  aria-invalid={!!error} aria-describedby={error ? 'password-error' : undefined} />
                <span className="field-error" id="password-error" aria-live="polite">{error}</span>
              </div>
              <button type="submit" className="btn btn-primary btn-lg btn-block" disabled={busy}>
                <Icon name="lock" />{busy ? 'Connexion…' : 'Se connecter'}
              </button>
            </form>
          </section>
        </div>
      </main>
    </div>
  );
}
