// Épreuve de relief de l'enrôlement par caméra (voir core/tracking.py) : pour les
// poses « Gauche » et « Droite », la photo n'est prise que si le nez s'est assez
// décalé, dans le repère (yeux, bouche), par rapport à la photo de face — et dans
// des sens opposés. Une photo ou un écran présenté à la caméra ne peut pas le faire.
// Le serveur revérifie l'ensemble des photos (config.ENROLL_PARALLAX).
import type { CheckFaceResult } from '../api/types';

export const FACE_POSE = 0, LEFT_POSE = 1, RIGHT_POSE = 2;

export interface TakenPhoto { source: 'camera' | 'import'; parallax?: number | null }
/** Renvoie le message à afficher tant que la condition n'est pas remplie, sinon null. */
export type TurnRule = (res: CheckFaceResult) => string | null;

export function turnRuleFor(pose: number, taken: (TakenPhoto | null | undefined)[], minTurn: number): TurnRule | null {
  if (pose !== LEFT_POSE && pose !== RIGHT_POSE) return null;
  const front = taken[FACE_POSE];
  const base = front?.source === 'camera' ? front.parallax : null;
  if (base == null) return null;                   // pas de référence de face : le serveur vérifiera
  const leftPhoto = taken[LEFT_POSE];
  const left = leftPhoto?.source === 'camera' ? leftPhoto.parallax : null;
  const side = pose === LEFT_POSE ? 'gauche' : 'droite';
  return res => {
    if (res.parallax == null) return null;
    const delta = res.parallax - base;
    if (pose === RIGHT_POSE && left != null && Math.abs(delta) > 0.05
        && Math.sign(delta) === Math.sign(left - base)) {
      return "Tournez la tête de l'autre côté, vers votre droite";
    }
    return Math.abs(delta) >= minTurn ? null : `Tournez davantage la tête vers votre ${side}`;
  };
}
