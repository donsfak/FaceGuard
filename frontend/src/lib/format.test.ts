import { fmtRelative, isAlert, isToday, percent, plural, safeNext } from './format';

const now = new Date('2026-12-20T15:00:00');

describe('dates', () => {
  it('relatif en français', () => {
    expect(fmtRelative('2026-12-20T14:59:40', now)).toBe("à l'instant");
    expect(fmtRelative('2026-12-20T14:40:00', now)).toBe('il y a 20 min');
    expect(fmtRelative('2026-12-20T12:00:00', now)).toBe('il y a 3 h');
    expect(fmtRelative('2026-12-19T09:05:00', now)).toMatch(/^hier à 09:05$/);
    expect(fmtRelative(null, now)).toBe('—');
    expect(fmtRelative('pas une date', now)).toBe('—');
  });
  it("aujourd'hui", () => {
    expect(isToday('2026-12-20T00:01:00', now)).toBe(true);
    expect(isToday('2026-12-19T23:59:00', now)).toBe(false);
  });
});

describe('utilitaires', () => {
  it('pluriel et pourcentage borné', () => {
    expect(plural(1, 'photo')).toBe('1 photo');
    expect(plural(3, 'photo')).toBe('3 photos');
    expect(percent(0.876)).toBe(88);
    expect(percent('1.4')).toBe(100);
    expect(percent(null)).toBe(0);
  });
  it('alertes', () => {
    expect(isAlert('SPOOF (Photo)')).toBe(true);
    expect(isAlert('VIVANT')).toBe(false);
    expect(isAlert(null)).toBe(false);
  });
  it('redirection après connexion : chemin local uniquement', () => {
    expect(safeNext('/scanner')).toBe('/scanner');
    expect(safeNext('//site-pirate.com')).toBe('/');
    expect(safeNext('/\\site-pirate.com')).toBe('/');
    expect(safeNext('https://site-pirate.com')).toBe('/');
    expect(safeNext(null)).toBe('/');
    // Caractères que le navigateur supprime ou convertit avant d'analyser l'adresse.
    expect(safeNext('/\t/site-pirate.com')).toBe('/');
    expect(safeNext('/\n/site-pirate.com')).toBe('/');
    expect(safeNext('/\r\n/site-pirate.com')).toBe('/');
    expect(safeNext('/\\\\site-pirate.com')).toBe('/');
    expect(safeNext('/%2F%2Fsite-pirate.com')).toBe('/%2F%2Fsite-pirate.com');   // reste un chemin local
    expect(safeNext('/people?q=a#top')).toBe('/people?q=a#top');
    expect(safeNext('')).toBe('/');
  });
});
