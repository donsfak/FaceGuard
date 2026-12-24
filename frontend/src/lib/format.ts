// Dates lisibles en français (reprise de l'ancien static/js/common.js).

export function parseDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function fmtTime(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' }) : '—';
}

export function fmtDateTime(iso: string | null | undefined): string {
  const d = parseDate(iso);
  return d ? d.toLocaleString('fr-FR', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—';
}

export function isToday(iso: string | null | undefined, now = new Date()): boolean {
  const d = parseDate(iso);
  return !!d && d.toDateString() === now.toDateString();
}

export function fmtRelative(iso: string | null | undefined, now = new Date()): string {
  const d = parseDate(iso);
  if (!d) return '—';
  const s = Math.round((now.getTime() - d.getTime()) / 1000);
  if (s < 45) return "à l'instant";
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
  if (isToday(iso, now)) return `il y a ${Math.floor(s / 3600)} h`;
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return `hier à ${fmtTime(iso)}`;
  return fmtDateTime(iso);
}

export const plural = (n: number, word: string) => `${n} ${word}${n > 1 ? 's' : ''}`;

export const percent = (value: number | string | null | undefined) =>
  Math.round(Math.max(0, Math.min(1, Number(value) || 0)) * 100);

export function isAlert(status: string | null | undefined): boolean {
  return /SPOOF|FRAUDE/i.test(status ?? '');
}

const SAFE_BASE = 'http://faceguard.invalid';

/** Redirection après connexion : chemin de ce site uniquement. Plutôt que de deviner les
 *  pièges (« //site », « /\site », tabulation ou retour à la ligne que le navigateur
 *  supprime : « /\t/site » devient « //site »), on laisse l'analyseur d'URL du navigateur
 *  trancher : la cible doit rester sur la même origine qu'une adresse de base fictive. */
export function safeNext(target: string | null | undefined): string {
  if (!target || !target.startsWith('/')) return '/';
  try {
    const url = new URL(target, SAFE_BASE);
    if (url.origin !== SAFE_BASE) return '/';
    return url.pathname + url.search + url.hash;
  } catch {
    return '/';
  }
}
