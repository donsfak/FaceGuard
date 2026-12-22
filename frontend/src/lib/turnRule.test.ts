import type { CheckFaceResult } from '../api/types';
import { FACE_POSE, LEFT_POSE, RIGHT_POSE, turnRuleFor } from './turnRule';

const check = (parallax: number | null): CheckFaceResult => ({
  status: 'ok', message: 'Parfait', faces: 1, box: null, frame_size: [640, 480], parallax,
});
const front = { source: 'camera' as const, parallax: 0.50 };

it("ne s'applique qu'aux poses Gauche et Droite", () => {
  expect(turnRuleFor(FACE_POSE, [front], 0.3)).toBeNull();
  expect(turnRuleFor(5, [front], 0.3)).toBeNull();
});

it('pose Gauche : la tête doit avoir assez tourné', () => {
  const rule = turnRuleFor(LEFT_POSE, [front], 0.3)!;
  expect(rule(check(0.55))).toMatch(/davantage.*gauche/);
  expect(rule(check(0.15))).toBeNull();
  expect(rule(check(0.85))).toBeNull();
});

it('une photo présentée à la caméra ne passe jamais (le nez ne bouge pas)', () => {
  const rule = turnRuleFor(LEFT_POSE, [front], 0.3)!;
  for (const p of [0.48, 0.5, 0.53, 0.61]) expect(rule(check(p))).not.toBeNull();
});

it('pose Droite : dans le sens opposé à la pose Gauche', () => {
  const taken = [front, { source: 'camera' as const, parallax: 0.10 }];   // gauche : delta négatif
  const rule = turnRuleFor(RIGHT_POSE, taken, 0.3)!;
  expect(rule(check(0.05))).toMatch(/autre côté/);                      // encore à gauche
  expect(rule(check(0.62))).toMatch(/davantage.*droite/);               // bon sens, pas assez
  expect(rule(check(0.90))).toBeNull();
});

it('sans photo de face prise à la caméra : pas de contrôle local (le serveur vérifie)', () => {
  expect(turnRuleFor(LEFT_POSE, [{ source: 'import', parallax: 0.5 }], 0.3)).toBeNull();
  expect(turnRuleFor(LEFT_POSE, [null], 0.3)).toBeNull();
});
