// Dessin des visages analysés sur le canvas superposé à la vidéo du scanner.
import { SPOOF, UNKNOWN, type FaceResult } from '../api/types';

// Couleurs alignées sur les variables CSS (un <canvas> ne lit pas les variables CSS).
export const COLORS = { ok: '#2DD4BF', pending: '#60A5FA', unknown: '#F59E0B', danger: '#EF4444', kp: '#5EEAD4', ink: '#042F2A' };

export function colorFor(f: FaceResult): string {
  if (f.identity === SPOOF) return COLORS.danger;
  if (f.identity === UNKNOWN) return COLORS.unknown;
  return f.is_real ? COLORS.ok : COLORS.pending;
}

export function labelFor(f: FaceResult): string {
  return f.identity === SPOOF ? 'FRAUDE' : `${f.identity}  ${Math.round(f.similarity * 100)}%`;
}

/** Ramène un visage analysé sur une image réduite à la taille réelle de la vidéo. */
export function scaleFace(f: FaceResult, k: number): FaceResult {
  return {
    ...f,
    box: f.box.map(v => v * k) as FaceResult['box'],
    kps: (f.kps ?? []).map(([x, y]) => [x * k, y * k] as [number, number]),
  };
}

const roundRect = (ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) => {
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
  else ctx.rect(x, y, w, h);
};

export function drawFaces(
  ctx: CanvasRenderingContext2D, faces: FaceResult[],
  { mirrored, showKps, displayWidth }: { mirrored: boolean; showKps: boolean; displayWidth: number },
) {
  const W = ctx.canvas.width;
  ctx.clearRect(0, 0, W, ctx.canvas.height);
  // Tailles adaptées à l'affichage réel (lisible aussi sur téléphone).
  const k = W / Math.max(displayWidth, 1);
  const fontPx = Math.round(15 * k), pad = Math.round(6 * k), lh = Math.round(24 * k);

  for (const f of faces) {
    let [x1, y1, x2, y2] = f.box;
    if (mirrored) [x1, x2] = [W - x2, W - x1];
    const color = colorFor(f);

    ctx.strokeStyle = color;
    ctx.lineWidth = Math.max(2, 3 * k);
    roundRect(ctx, x1, y1, x2 - x1, y2 - y1, 6 * k);
    ctx.stroke();

    // Nom AU-DESSUS du visage (exigence du sujet)
    ctx.font = `600 ${fontPx}px Inter, system-ui, sans-serif`;
    const text = labelFor(f);
    const tw = ctx.measureText(text).width + pad * 2;
    const lx = Math.max(0, Math.min(x1, W - tw));
    let ly = y1 - lh - 4 * k;
    if (ly < 0) ly = y2 + 4 * k;
    ctx.fillStyle = color;
    roundRect(ctx, lx, ly, tw, lh, 5 * k);
    ctx.fill();
    ctx.fillStyle = color === COLORS.danger ? '#fff' : COLORS.ink;
    ctx.textBaseline = 'middle';
    ctx.fillText(text, lx + pad, ly + lh / 2 + 1);

    // Progression de l'épreuve de vivacité, sous le cadre
    if (f.identity !== SPOOF && !f.is_real && f.liveness_progress != null) {
      const bw = x2 - x1, by = y2 + 6 * k;
      ctx.fillStyle = 'rgba(0,0,0,.5)';
      ctx.fillRect(x1, by, bw, 4 * k);
      ctx.fillStyle = COLORS.pending;
      ctx.fillRect(x1, by, bw * f.liveness_progress, 4 * k);
    }

    if (showKps) {
      ctx.fillStyle = COLORS.kp;
      for (const [x, y] of f.kps ?? []) {
        ctx.beginPath();
        ctx.arc(mirrored ? W - x : x, y, 3 * k, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }
}
