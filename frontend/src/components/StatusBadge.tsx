import { Icon } from './Icon';

export function StatusBadge({ status }: { status: string | null | undefined }) {
  const s = (status ?? '').toUpperCase();
  if (s.includes('SPOOF') || s.includes('FRAUDE')) {
    return <span className="badge badge-danger"><Icon name="alert" />Fraude suspectée</span>;
  }
  if (s.includes('VIVANT')) return <span className="badge badge-ok"><Icon name="shield" />Vérifié</span>;
  if (s.includes('ANALYSE')) return <span className="badge badge-info">Analyse…</span>;
  return <span className="badge">{status || '—'}</span>;
}
