import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';

export type Facing = 'user' | 'environment';

/** Message lisible pour une erreur getUserMedia ; `fallback` est ajouté quand une
 *  autre voie existe (ex. « ou importez des photos » sur la page d'enrôlement). */
export function cameraError(err: unknown, fallback = ''): string {
  const name = (err as { name?: string } | null)?.name;
  const tail = fallback ? `, ${fallback}` : ' puis réessayez';
  switch (name) {
    case 'NotAllowedError': case 'SecurityError':
      return `Accès à la caméra refusé. Autorisez-la via l'icône à gauche de l'adresse du site${tail}.`;
    case 'NotFoundError': case 'OverconstrainedError':
      return `Aucune caméra détectée. Branchez une webcam${tail}.`;
    case 'NotReadableError': case 'AbortError':
      return `La caméra est déjà utilisée (autre onglet, visio…). Fermez-la${tail}.`;
    default:
      return window.isSecureContext
        ? `Caméra indisponible (${(err as Error | null)?.message ?? 'erreur inconnue'})${fallback ? `. ${fallback}` : ''}`
        : 'La caméra exige HTTPS (ou localhost). Ouvrez le site en https://';
  }
}

interface Camera {
  ready: boolean;
  error: string | null;
  /** plusieurs caméras : afficher le bouton « changer de caméra » */
  canSwitch: boolean;
  facing: Facing;
  start: (facing?: Facing) => Promise<void>;
  stop: () => void;
}

/** Webcam du navigateur dans `videoRef`. Libérée en quittant la page (sinon une
 *  autre page, ou un autre onglet, ne peut pas l'ouvrir). */
export function useCamera(videoRef: RefObject<HTMLVideoElement | null>, fallback = ''): Camera {
  const streamRef = useRef<MediaStream | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [canSwitch, setCanSwitch] = useState(false);
  const [facing, setFacing] = useState<Facing>('user');

  const stop = useCallback(() => {
    streamRef.current?.getTracks().forEach(t => t.stop());
    streamRef.current = null;
    setReady(false);
  }, []);

  const start = useCallback(async (wanted: Facing = 'user') => {
    stop();
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: wanted, width: { ideal: 1280 }, height: { ideal: 720 } },
      });
      streamRef.current = stream;
      const video = videoRef.current;
      if (!video) { stream.getTracks().forEach(t => t.stop()); return; }
      video.srcObject = stream;
      await video.play();
      setFacing(wanted);
      setReady(true);
      const devices = await navigator.mediaDevices.enumerateDevices();
      setCanSwitch(devices.filter(d => d.kind === 'videoinput').length > 1);
    } catch (err) {
      console.error('Caméra :', err);
      setError(cameraError(err, fallback));
    }
  }, [videoRef, stop, fallback]);

  useEffect(() => {
    window.addEventListener('pagehide', stop);
    return () => { window.removeEventListener('pagehide', stop); stop(); };
  }, [stop]);

  return { ready, error, canSwitch, facing, start, stop };
}

/** Image JPEG de la vidéo, réduite à `maxWidth` pixels de large. */
export function grabFrame(video: HTMLVideoElement, maxWidth: number, quality: number): Promise<Blob | null> {
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext('2d')!.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
}

/** Préférence mémorisée dans ce navigateur (sans effet si le stockage est bloqué). */
export function usePref(key: string, initial: boolean): [boolean, (v: boolean) => void] {
  const [value, setValue] = useState<boolean>(() => {
    try {
      const v = localStorage.getItem(`fg.${key}`);
      return v === null ? initial : v === '1';
    } catch { return initial; }
  });
  const set = useCallback((v: boolean) => {
    setValue(v);
    try { localStorage.setItem(`fg.${key}`, v ? '1' : '0'); } catch { /* navigation privée */ }
  }, [key]);
  return [value, set];
}
