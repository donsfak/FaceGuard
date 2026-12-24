import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router';
import { api, UNAUTHORIZED_EVENT } from '../api/client';
import { SPOOF, UNKNOWN, type DetectMessage, type FaceResult } from '../api/types';
import { Avatar } from '../components/Avatar';
import { Icon } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { useToast } from '../components/Toast';
import { useCamera, usePref } from '../hooks/useCamera';
import { drawFaces, scaleFace } from '../lib/drawFaces';
import { fmtTime, isAlert, isToday, percent } from '../lib/format';

type Live = 'warn' | 'ok' | 'down' | 'paused';
interface ScanEvent { key: string; name: string; personId: string | null; similarity: number; time: string }

const SEND_WIDTH = 640;          // image envoyée : suffisant pour la détection, réseau léger
const MAX_EVENTS = 12;

export default function ScannerPage() {
  const toast = useToast();
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const cardRef = useRef<HTMLElement>(null);
  const camera = useCamera(videoRef);

  const [mirrored, setMirrored] = usePref('mirror', true);
  const [showKps, setShowKps] = usePref('kps', true);
  const [paused, setPaused] = useState(false);
  const [live, setLive] = useState<{ kind: Live; text: string }>({ kind: 'warn', text: 'Connexion…' });
  const [faces, setFaces] = useState<FaceResult[]>([]);
  const [metrics, setMetrics] = useState('—');
  const [events, setEvents] = useState<ScanEvent[]>([]);
  const [welcome, setWelcome] = useState<ScanEvent | null>(null);

  // État mutable de la boucle d'envoi (ne doit pas provoquer de rendu).
  const loop = useRef({ ws: null as WebSocket | null, waiting: false, scale: 1, sendTimer: 0, reconnectTimer: 0,
    attempts: 0, respTimes: [] as number[], paused: false });

  // --- Canvas aligné sur la vidéo -------------------------------------------------
  const syncSize = useCallback(() => {
    const video = videoRef.current, canvas = canvasRef.current, stage = stageRef.current;
    if (!video || !canvas || !stage) return;
    const w = video.videoWidth || 640, h = video.videoHeight || 480;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    if (!document.fullscreenElement) stage.style.aspectRatio = `${w} / ${h}`;
  }, []);

  const redraw = useCallback((list: FaceResult[]) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    syncSize();
    drawFaces(canvas.getContext('2d')!, list, { mirrored, showKps, displayWidth: canvas.clientWidth });
  }, [mirrored, showKps, syncSize]);
  const facesRef = useRef<FaceResult[]>([]);
  useEffect(() => { redraw(facesRef.current); }, [redraw]);

  // --- Envoi des images et réception des résultats -----------------------------------
  const sendFrame = useCallback(() => {
    const l = loop.current, video = videoRef.current;
    if (!l.ws || l.ws.readyState !== WebSocket.OPEN || l.waiting || l.paused || document.hidden || !video) return;
    if (!video.videoWidth || video.readyState < 2) { l.sendTimer = window.setTimeout(sendFrame, 200); return; }
    const capture = document.createElement('canvas');
    l.scale = Math.min(1, SEND_WIDTH / video.videoWidth);
    capture.width = Math.round(video.videoWidth * l.scale);
    capture.height = Math.round(video.videoHeight * l.scale);
    capture.getContext('2d')!.drawImage(video, 0, 0, capture.width, capture.height);
    l.waiting = true;
    l.ws.send(capture.toDataURL('image/jpeg', 0.75));
  }, []);

  const scheduleSend = useCallback((delay: number) => {
    window.clearTimeout(loop.current.sendTimer);
    loop.current.sendTimer = window.setTimeout(sendFrame, delay);
  }, [sendFrame]);

  const handleResult = useCallback((data: DetectMessage) => {
    const list = (data.faces ?? []).map(f => scaleFace(f, 1 / (loop.current.scale || 1)));
    facesRef.current = list;
    setFaces(list);
    redraw(list);
    const logged = list.filter(f => f.logged);
    if (logged.length) {
      const time = new Date().toISOString();
      const fresh = logged.map(f => ({ key: `${f.track_id}-${time}`, name: f.identity, personId: f.person_id,
        similarity: f.similarity, time }));
      setEvents(prev => [...fresh, ...prev].slice(0, MAX_EVENTS));
      setWelcome(fresh[0]!);
    }
    const fps = loop.current.respTimes.length / 3;
    const known = list.filter(f => f.identity !== UNKNOWN && f.identity !== SPOOF).length;
    setMetrics(`${list.length} visage${list.length > 1 ? 's' : ''} · ${known} reconnu${known > 1 ? 's' : ''}`
      + (data.processing_ms != null ? ` · ${Math.round(data.processing_ms)} ms · ${fps.toFixed(1)} img/s` : ''));
  }, [redraw]);

  // Lu à travers une référence : basculer le miroir ou les points du visage change
  // handleResult, et ne doit PAS rouvrir le WebSocket (le serveur repartirait d'un
  // suivi vierge : la vivacité déjà validée serait perdue).
  const handleRef = useRef(handleResult);
  useEffect(() => { handleRef.current = handleResult; }, [handleResult]);

  useEffect(() => {
    const l = loop.current;
    // Drapeau propre à CETTE exécution de l'effet : une connexion fermée par le nettoyage
    // ne doit jamais se reconnecter, même si son « onclose » arrive plus tard.
    let disposed = false;
    const connect = () => {
      window.clearTimeout(l.reconnectTimer);
      if (disposed) return;
      const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/detect`);
      l.ws = ws;
      setLive({ kind: 'warn', text: "Connexion à l'IA…" });
      ws.onopen = () => {
        l.attempts = 0;
        if (!l.paused) setLive({ kind: 'ok', text: 'Analyse en direct' });
        scheduleSend(0);
      };
      ws.onclose = ev => {
        l.waiting = false;
        if (disposed || l.ws !== ws) return;
        if (ev.code === 1008) { window.dispatchEvent(new Event(UNAUTHORIZED_EVENT)); return; }  // session expirée
        l.attempts++;
        const delay = Math.min(1000 * l.attempts, 5000);
        const reason = ev.code === 1013 ? 'Trop de scanners ouverts' : 'IA déconnectée';  // limite du serveur
        setLive({ kind: 'down', text: `${reason} — nouvelle tentative dans ${Math.round(delay / 1000)} s` });
        l.reconnectTimer = window.setTimeout(connect, delay);
      };
      ws.onmessage = ev => {
        try {
          const now = performance.now();
          l.respTimes = [...l.respTimes, now].filter(t => now - t < 3000);
          if (!l.paused && !disposed) handleRef.current(JSON.parse(ev.data) as DetectMessage);
        } catch (e) {
          console.error('Réponse illisible', e);
        } finally {
          l.waiting = false;
          scheduleSend(60);
        }
      };
    };
    connect();
    const onVisible = () => { if (!document.hidden) scheduleSend(0); };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      disposed = true;
      window.clearTimeout(l.sendTimer);
      window.clearTimeout(l.reconnectTimer);
      l.ws?.close();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [scheduleSend]);

  // --- Caméra --------------------------------------------------------------------------
  useEffect(() => { camera.start('user'); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (camera.ready) { syncSize(); scheduleSend(0); } }, [camera.ready, syncSize, scheduleSend]);
  useEffect(() => { if (camera.error) setLive({ kind: 'down', text: 'Caméra indisponible' }); }, [camera.error]);

  // --- Pointages du jour (historique) -----------------------------------------------
  useEffect(() => {
    api.dashboard(40).then(d => {
      const history = d.logs.filter(l => isToday(l.timestamp) && !isAlert(l.liveness_status)).slice(0, MAX_EVENTS)
        .map(l => ({ key: `${l.timestamp}|${l.user_name}`, name: l.user_name, personId: l.person_id ?? null,
          similarity: Number(l.confidence_score) || 0, time: l.timestamp }));
      setEvents(prev => [...prev, ...history].slice(0, MAX_EVENTS));
    }).catch(() => { /* le journal se remplira en direct */ });
  }, []);

  useEffect(() => {
    if (!welcome) return;
    const id = window.setTimeout(() => setWelcome(null), 3500);
    return () => window.clearTimeout(id);
  }, [welcome]);

  // --- Contrôles -------------------------------------------------------------------------
  const togglePause = useCallback(() => {
    setPaused(p => {
      const next = !p;
      loop.current.paused = next;
      const video = videoRef.current;
      if (next) {
        canvasRef.current?.getContext('2d')?.clearRect(0, 0, canvasRef.current.width, canvasRef.current.height);
        setLive({ kind: 'paused', text: 'En pause' });
        video?.pause();
      } else {
        video?.play();
        if (loop.current.ws?.readyState === WebSocket.OPEN) setLive({ kind: 'ok', text: 'Analyse en direct' });
        scheduleSend(0);
      }
      return next;
    });
  }, [scheduleSend]);

  const toggleFullscreen = useCallback(() => {
    if (document.fullscreenElement) document.exitFullscreen();
    else cardRef.current?.requestFullscreen?.().catch(() => toast('Plein écran non disponible.', 'warn'));
  }, [toast]);

  useEffect(() => {
    const onFullscreen = () => {
      if (document.fullscreenElement && stageRef.current) stageRef.current.style.aspectRatio = '';
      redraw(facesRef.current);
    };
    const onKey = (e: KeyboardEvent) => {
      const target = e.target instanceof Element ? e.target : null;
      if (target?.closest('input, textarea') || e.ctrlKey || e.metaKey || e.altKey) return;
      if (target?.closest('button') && e.key === ' ') return;
      const k = e.key.toLowerCase();
      if (k === ' ') { e.preventDefault(); togglePause(); }
      else if (k === 'm') setMirrored(!mirrored);
      else if (k === 'p') setShowKps(!showKps);
      else if (k === 'f') toggleFullscreen();
    };
    document.addEventListener('fullscreenchange', onFullscreen);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('fullscreenchange', onFullscreen);
      document.removeEventListener('keydown', onKey);
    };
  }, [mirrored, showKps, setMirrored, setShowKps, togglePause, toggleFullscreen, redraw]);

  // Défi anti-rejeu : consigne du serveur pour le premier visage reconnu en attente
  // (regarder la caméra, tourner d'un côté tiré au sort, revenir de face).
  const challenged = faces.find(f => f.liveness_hint && f.identity !== SPOOF);
  // Côté de l'écran où se trouve la gauche (ou la droite) de la personne : à gauche
  // avec l'effet miroir, à droite sans (l'image brute de la caméra est inversée).
  const towardScreenLeft = challenged?.challenge_direction
    ? (challenged.challenge_direction === 'gauche') === mirrored
    : null;

  return (
    <>
      <PageHeader title="Scanner en direct" sub="Placez-vous face à la caméra : le pointage est enregistré automatiquement." />
      <div className="scanner-layout">
        <section className="card stage-card" ref={cardRef} aria-label="Flux vidéo analysé">
          <div className={`stage ${mirrored ? 'mirrored' : ''}`} ref={stageRef}>
            <video ref={videoRef} autoPlay playsInline muted onLoadedMetadata={syncSize} />
            <canvas ref={canvasRef} aria-hidden="true" />

            {!camera.ready && (
              <div className="stage-placeholder">
                <Icon name="camera" />
                <p>{camera.error ?? 'Activation de la caméra…'}</p>
                {camera.error && (
                  <button type="button" className="btn btn-secondary" onClick={() => camera.start('user')}>
                    <Icon name="refresh" />Réessayer
                  </button>
                )}
              </div>
            )}

            <span className="corner corner-tl" /><span className="corner corner-tr" />
            <span className="corner corner-bl" /><span className="corner corner-br" />

            <div className={`live-pill ${live.kind}`} role="status" aria-live="polite">
              <span className="status-dot" /><span>{live.text}</span>
            </div>

            {challenged && !paused && (
              <div className="turn-hint" role="status" aria-live="polite">
                <span className="turn-hint-arrows" aria-hidden="true">
                  <span className={towardScreenLeft === true ? '' : 'turn-hint-off'}>‹</span>
                  <span className={`turn-hint-face ${towardScreenLeft === null ? '' : towardScreenLeft ? 'to-left' : 'to-right'}`}>
                    <Icon name="scan" />
                  </span>
                  <span className={towardScreenLeft === false ? '' : 'turn-hint-off'}>›</span>
                </span>
                <span>{challenged.liveness_hint}</span>
              </div>
            )}

            <div className={`welcome-banner ${welcome ? 'show' : ''}`} aria-live="assertive">
              {welcome && <>
                <Avatar name={welcome.name} id={welcome.personId} />
                <div><strong>Bonjour {welcome.name} !</strong><span>Pointage enregistré à {fmtTime(welcome.time)}</span></div>
              </>}
            </div>
          </div>

          <div className="stage-toolbar">
            <button type="button" className="btn btn-secondary btn-icon" aria-pressed={paused}
              title="Pause (Espace)" aria-label={paused ? 'Reprendre' : 'Mettre en pause'} onClick={togglePause}>
              <Icon name={paused ? 'play' : 'pause'} />
            </button>
            <button type="button" className="btn btn-secondary btn-icon" aria-pressed={mirrored}
              title="Effet miroir (M)" aria-label="Effet miroir" onClick={() => setMirrored(!mirrored)}>
              <Icon name="flip" />
            </button>
            <button type="button" className="btn btn-secondary btn-icon" aria-pressed={showKps}
              title="Points du visage (P)" aria-label="Afficher les points du visage" onClick={() => setShowKps(!showKps)}>
              <Icon name="dots" />
            </button>
            <button type="button" className="btn btn-secondary btn-icon" title="Plein écran (F)" aria-label="Plein écran"
              onClick={toggleFullscreen}>
              <Icon name="expand" />
            </button>
            <span className="spacer" />
            <span className="stage-metrics">{metrics}</span>
          </div>
          <div className="legend" aria-label="Légende des couleurs">
            <span><i style={{ background: '#2DD4BF' }} />Reconnu et vérifié</span>
            <span><i style={{ background: '#60A5FA' }} />Vérification en cours</span>
            <span><i style={{ background: '#F59E0B' }} />Inconnu</span>
            <span><i style={{ background: '#EF4444' }} />Fraude suspectée</span>
          </div>
        </section>

        <aside className="side-panel">
          <section className="card" aria-labelledby="faces-title">
            <div className="card-header">
              <h2 id="faces-title">Devant la caméra</h2>
              <span className="count-badge">{faces.length}</span>
            </div>
            <ul className="face-list" aria-live="polite">
              {faces.map(f => <FaceItem key={f.track_id} face={f} />)}
            </ul>
            {faces.length === 0 && <p className="panel-empty">Aucun visage détecté pour l'instant.</p>}
          </section>

          <section className="card" aria-labelledby="events-title">
            <div className="card-header">
              <h2 id="events-title">Pointages du jour</h2>
              <Link className="btn btn-ghost" to="/" style={{ minHeight: 32, padding: '4px 10px', fontSize: 13 }}>Tout voir</Link>
            </div>
            <ul className="event-list">
              {events.map(e => (
                <li key={e.key} className="event-item">
                  <Avatar name={e.name} id={e.personId} />
                  <div className="face-info"><span className="face-name">{e.name}</span>
                    <span className="event-time">{fmtTime(e.time)} · {percent(e.similarity)}%</span></div>
                </li>
              ))}
            </ul>
            {events.length === 0 && <p className="panel-empty">Aucun pointage aujourd'hui.</p>}
          </section>
        </aside>
      </div>
    </>
  );
}

function FaceItem({ face: f }: { face: FaceResult }) {
  const score = `${percent(f.similarity)}%`;
  const live = f.live_score != null ? ` · vivacité ${percent(f.live_score)}%` : '';
  const name = f.identity === UNKNOWN ? 'Personne inconnue' : f.identity === SPOOF ? 'Fraude suspectée' : f.identity;
  let meta;
  if (f.identity === SPOOF) meta = <span className="badge badge-danger">Photo ou écran détecté</span>;
  else if (f.identity === UNKNOWN) meta = <span>Non enregistré(e) · meilleure ressemblance {score}{live}</span>;
  else if (f.is_real) meta = <><span className="badge badge-ok">Vérifié</span><span>confiance {score}{live}</span></>;
  else {
    const p = Math.round((f.liveness_progress ?? 0) * 100);
    meta = <><span>{f.liveness_hint ?? `Vérification ${p}%`}{live}</span></>;
  }
  const pending = f.identity !== SPOOF && f.identity !== UNKNOWN && !f.is_real;
  return (
    <li className="face-item">
      <Avatar name={f.identity} id={f.person_id} />
      <div className="face-info">
        <span className="face-name">{name}</span>
        <div className="face-meta">{meta}</div>
        {pending && (
          <div className="progress-mini"><span style={{ width: `${Math.round((f.liveness_progress ?? 0) * 100)}%` }} /></div>
        )}
      </div>
    </li>
  );
}
