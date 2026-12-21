import { SPOOF, UNKNOWN, type FaceResult } from '../api/types';
import { COLORS, colorFor, labelFor, scaleFace } from './drawFaces';

const face = (over: Partial<FaceResult> = {}): FaceResult => ({
  box: [10, 20, 110, 140], kps: [[30, 50], [70, 50]], identity: 'Kadi', person_id: 'id', similarity: 0.734,
  liveness: 'VIVANT', is_real: true, track_id: 1, liveness_progress: 1, liveness_hint: null, live_score: 0.99,
  confirmed: true, ...over,
});

it('couleur selon le statut', () => {
  expect(colorFor(face())).toBe(COLORS.ok);
  expect(colorFor(face({ is_real: false }))).toBe(COLORS.pending);
  expect(colorFor(face({ identity: UNKNOWN }))).toBe(COLORS.unknown);
  expect(colorFor(face({ identity: SPOOF }))).toBe(COLORS.danger);
});

it('étiquette au-dessus du visage', () => {
  expect(labelFor(face())).toBe('Kadi  73%');
  expect(labelFor(face({ identity: SPOOF }))).toBe('FRAUDE');
});

it("remise à l'échelle de l'image envoyée vers la vidéo", () => {
  const f = scaleFace(face(), 2);
  expect(f.box).toEqual([20, 40, 220, 280]);
  expect(f.kps).toEqual([[60, 100], [140, 100]]);
});
