// Enrôlement d'une personne avec 8 à 10 photos (reprise de l'ancien register.js).
// Deux sources, combinables dans la même limite de photos :
//  • caméra : poses guidées. Contrôle qualité en continu (/api/check-face) ; chaque
//    photo n'est prise que lorsque le visage est bien cadré, net, éclairé et stable ;
//  • import : photos choisies dans les fichiers, réduites dans le navigateur puis
//    vérifiées une par une (/api/check-face, mode "import").
// Enfin envoi à /api/enrollments, qui vérifie que toutes les photos montrent la même personne.
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import type { CheckFaceResult, Rejection } from '../api/types';
import { Icon } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { useToast } from '../components/Toast';
import { grabFrame, useCamera, type Facing } from '../hooks/useCamera';
import { plural } from '../lib/format';
import { turnRuleFor, type TurnRule } from '../lib/turnRule';

const POSES = [
  { short: 'Face', text: 'Regardez droit vers la caméra' },
  { short: 'Gauche', text: 'Tournez légèrement la tête vers votre gauche' },
  { short: 'Droite', text: 'Tournez légèrement la tête vers votre droite' },
  { short: 'Menton haut', text: 'Levez légèrement le menton' },
  { short: 'Menton bas', text: 'Baissez légèrement le menton' },
  { short: 'Sourire', text: 'Regardez la caméra et souriez' },
  { short: 'Penchée', text: 'Penchez légèrement la tête sur le côté' },
  { short: 'Proche', text: 'Rapprochez-vous un peu de la caméra' },
  { short: 'Neutre', text: 'Regardez la caméra, expression neutre' },
  { short: 'Libre', text: 'Changez légèrement de position' },
];
const NAME_RE = /^[\p{L}\p{N}_\- '.]+$/u;
const RESERVED = /^(inconnu|fraude detectee)$/i;
const STABLE_CHECKS = 2;        // vérifications « ok » consécutives avant la photo
const CHECK_PAUSE_MS = 250;     // pause entre deux vérifications
const IMPORT_MAX_SIDE = 1600;   // les photos importées sont réduites avant l'envoi
const MAX_FILE_BYTES = 25 * 1024 * 1024;

type Phase = 'idle' | 'capturing' | 'importing' | 'sending' | 'done';
interface Photo { blob: Blob; url: string; source: 'camera' | 'import'; mirror: boolean; parallax?: number | null }
interface Alert { kind: 'error' | 'warn'; content: ReactNode; sticky: boolean }

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

function nameError(value: string): string {
  const v = value.trim();
  if (!v) return 'Saisissez le nom de la personne.';
  if (!NAME_RE.test(v)) return 'Lettres, chiffres, espaces, tirets, apostrophes et points uniquement.';
  if (RESERVED.test(v)) return 'Ce nom est réservé par le système.';
  return '';
}

function RejectionList({ title, items }: { title: string; items: Rejection[] }) {
  return (
    <>
      <strong>{title}</strong>
      <ul className="reject-list">{items.map((r, i) => <li key={i}><span>{r.file}</span> : {r.reason}</li>)}</ul>
    </>
  );
}

async function loadImage(file: File): Promise<ImageBitmap | HTMLImageElement> {
  if ('createImageBitmap' in window) {
    try { return await createImageBitmap(file, { imageOrientation: 'from-image' }); } catch { /* repli */ }
  }
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    img.src = url;
    await img.decode();
    return img;
  } finally { URL.revokeObjectURL(url); }
}

/** Réduit la photo (orientation EXIF appliquée) et la convertit en JPEG. */
async function normalizeImport(file: File): Promise<Blob> {
  const img = await loadImage(file);
  const scale = Math.min(1, IMPORT_MAX_SIDE / Math.max(img.width, img.height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(img.width * scale);
  canvas.height = Math.round(img.height * scale);
  canvas.getContext('2d')!.drawImage(img, 0, 0, canvas.width, canvas.height);
  if ('close' in img) img.close();
  const blob = await new Promise<Blob | null>(r => canvas.toBlob(r, 'image/jpeg', 0.92));
  if (!blob) throw new Error('conversion');
  return blob;
}

export default function RegisterPage() {
  const toast = useToast();
  const videoRef = useRef<HTMLVideoElement>(null);
  const flashRef = useRef<HTMLDivElement>(null);
  const importRef = useRef<HTMLInputElement>(null);
  const camera = useCamera(videoRef, 'ou importez des photos');

  // Valeurs par défaut remplacées par celles du serveur (/api/config) : une seule source.
  const [limits, setLimits] = useState({ min: 8, max: 10, turn: 0.3, duplicateSim: 0.55 });
  const [known, setKnown] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [nameTouched, setNameTouched] = useState(false);
  const [consent, setConsent] = useState(false);
  const [photos, setPhotos] = useState<(Photo | null)[]>(() => Array(10).fill(null));
  const [phase, setPhase] = useState<Phase>('idle');
  const [alert, setAlert] = useState<Alert | null>(null);
  const [quality, setQuality] = useState({ kind: '', text: "Placez votre visage dans l'ovale" });
  const [instruction, setInstruction] = useState({ step: '', text: '', countdown: '' });
  const [current, setCurrent] = useState(-1);
  const [importLabel, setImportLabel] = useState('');
  const [success, setSuccess] = useState<{ title: string; text: string; name: string } | null>(null);

  // Valeurs lues par les boucles asynchrones (contrôle qualité, prises de vue).
  const phaseRef = useRef(phase); phaseRef.current = phase;
  const nameRef = useRef(name); nameRef.current = name;
  const alertRef = useRef(alert); alertRef.current = alert;
  const cameraReady = useRef(camera.ready); cameraReady.current = camera.ready;
  const limitsRef = useRef(limits); limitsRef.current = limits;
  const okStreak = useRef(0);
  const lastCheck = useRef<CheckFaceResult | null>(null);
  const cancelToken = useRef(0);
  const checking = useRef(false);
  const turnRule = useRef<TurnRule | null>(null);

  useEffect(() => {
    api.config().then(c => {
      setLimits({ min: c.min_photos, max: c.max_photos, turn: c.enroll_turn, duplicateSim: c.duplicate_sim });
      setPhotos(Array(c.max_photos).fill(null));
    }).catch(() => {});
    api.people().then(p => setKnown(p.map(x => x.name))).catch(() => {});
    camera.start('user');
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Libère les vignettes (URL objets) en quittant la page.
  const photosRef = useRef(photos); photosRef.current = photos;
  useEffect(() => () => photosRef.current.forEach(p => p && URL.revokeObjectURL(p.url)), []);

  const poses = POSES.slice(0, limits.max);
  const count = photos.filter(Boolean).length;
  const freeSlots = photos.map((p, i) => (p ? -1 : i)).filter(i => i >= 0);
  const nameErr = nameError(name);
  const formReady = !nameErr && consent;
  const existing = known.find(p => p.toLowerCase() === name.trim().toLowerCase()) ?? null;
  const busy = phase !== 'idle';
  const enough = count >= limits.min;

  const setPhoto = (i: number, photo: Omit<Photo, 'url'> | null) => {
    setPhotos(list => {
      const next = [...list];
      const old = next[i];
      if (old) URL.revokeObjectURL(old.url);
      next[i] = photo ? { ...photo, url: URL.createObjectURL(photo.blob) } : null;
      return next;
    });
  };

  const showAlert = (kind: Alert['kind'], content: ReactNode, sticky = false) => setAlert({ kind, content, sticky });

  // Prévient AVANT l'enregistrement si ce visage est déjà connu sous un autre nom.
  const looksLikeSomeoneElse = (res: CheckFaceResult) =>
    res.status === 'ok' && !!res.known_as && (res.similarity ?? 0) >= limitsRef.current.duplicateSim
    && res.known_as.toLowerCase() !== nameRef.current.trim().toLowerCase();

  // --- Contrôle qualité continu ---------------------------------------------------
  const qualityLoop = useCallback(async () => {
    if (checking.current) return;
    checking.current = true;
    const video = videoRef.current;
    while (video && cameraReady.current && ['idle', 'capturing'].includes(phaseRef.current)) {
      if (document.hidden || !video.videoWidth) { await sleep(500); continue; }
      try {
        const frame = await grabFrame(video, 480, 0.8);
        if (!frame) throw new Error('capture');
        const res = await api.checkFace(frame, 'camera');
        lastCheck.current = res;
        // Pose « Gauche » / « Droite » : en plus d'une image nette, la tête doit avoir tourné.
        const turnMessage = res.status === 'ok' && turnRule.current ? turnRule.current(res) : null;
        const ok = res.status === 'ok' && !turnMessage;
        okStreak.current = ok ? okStreak.current + 1 : 0;
        setQuality({ kind: ok ? 'ok' : 'bad', text: turnMessage ?? res.message });
        const a = alertRef.current;
        if (looksLikeSomeoneElse(res)) {
          if (!a?.sticky) {
            showAlert('warn', `Ce visage ressemble fortement à « ${res.known_as} », déjà enregistré(e). `
              + "Vérifiez qu'il ne s'agit pas de la même personne.");
          }
        } else if (a?.kind === 'warn' && !a.sticky) {
          setAlert(null);
        }
      } catch {
        okStreak.current = 0;
        setQuality({ kind: 'bad', text: 'Serveur injoignable, nouvelle tentative…' });
        await sleep(1500);
      }
      await sleep(CHECK_PAUSE_MS);
    }
    checking.current = false;
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (camera.ready && (phase === 'idle' || phase === 'capturing')) qualityLoop();
  }, [camera.ready, phase, qualityLoop]);

  // --- Photos caméra ----------------------------------------------------------------
  async function waitForGoodFrame(token: number) {
    okStreak.current = 0;
    while (okStreak.current < STABLE_CHECKS) {
      if (token !== cancelToken.current) throw new Error('cancelled');
      await sleep(120);
    }
  }

  async function runCaptures(indices: number[]) {
    setAlert(null);
    const token = ++cancelToken.current;
    setPhase('capturing');
    // Copie locale : les photos prises pendant la boucle servent de référence aux suivantes.
    const taken = [...photos];
    try {
      for (const [k, i] of indices.entries()) {
        turnRule.current = turnRuleFor(i, taken, limits.turn);
        const left = indices.length - k;
        setCurrent(i);
        setInstruction({ step: `Photo ${i + 1} · ${left} restante${left > 1 ? 's' : ''}`, text: poses[i]!.text, countdown: '' });
        await sleep(900);                         // laisse le temps de changer de pose
        await waitForGoodFrame(token);
        for (const n of [3, 2, 1]) {              // petit compte à rebours : on ne bouge plus
          if (token !== cancelToken.current) throw new Error('cancelled');
          setInstruction(s => ({ ...s, countdown: `Ne bougez plus… ${n}` }));
          await sleep(350);
        }
        // Revérifié après le compte à rebours : la personne a pu revenir de face.
        const lc = lastCheck.current;
        if (lc && (lc.status !== 'ok' || turnRule.current?.(lc))) await waitForGoodFrame(token);
        const blob = videoRef.current ? await grabFrame(videoRef.current, 1280, 0.92) : null;
        if (!blob) continue;
        const flash = flashRef.current;
        if (flash) { flash.classList.remove('go'); void flash.offsetWidth; flash.classList.add('go'); }
        const photo = { blob, source: 'camera' as const, mirror: camera.facing === 'user', parallax: lastCheck.current?.parallax };
        taken[i] = { ...photo, url: '' };
        setPhoto(i, photo);
      }
    } catch (e) {
      if ((e as Error).message !== 'cancelled') throw e;
    } finally {
      turnRule.current = null;
    }
    if (token === cancelToken.current) { setCurrent(-1); setPhase('idle'); }
  }

  function startCapture(e: FormEvent) {
    e.preventDefault();
    setNameTouched(true);
    if (nameErr) { document.getElementById('name')?.focus(); return; }
    if (!consent) { showAlert('error', "L'accord de la personne est obligatoire."); return; }
    if (!freeSlots.length) return;
    // D'abord les poses guidées manquantes ; au-delà, une photo facultative à la fois.
    const guided = freeSlots.filter(i => i < limits.min);
    runCaptures(guided.length ? guided : [freeSlots[0]!]);
  }

  function cancelCapture() {
    cancelToken.current++;
    setCurrent(-1);
    setPhase('idle');
  }

  // --- Photos importées -------------------------------------------------------------
  function openImport() {
    setNameTouched(true);
    if (nameErr) { document.getElementById('name')?.focus(); return; }
    if (!consent) { showAlert('error', "L'accord de la personne est obligatoire."); return; }
    if (importRef.current) { importRef.current.value = ''; importRef.current.click(); }
  }

  async function onImport(files: File[]) {
    if (!files.length) return;
    setAlert(null);
    const slots = freeSlots;
    const rejected: Rejection[] = [];
    let added = 0, processed = 0;
    let warnKnown: CheckFaceResult | null = null;
    setPhase('importing');
    // Une photo refusée libère sa place pour le fichier suivant.
    for (const file of files) {
      if (added >= slots.length) break;
      processed++;
      setImportLabel(`Analyse ${processed}/${files.length}…`);
      try {
        if (!/^image\/(jpeg|png|webp)$/.test(file.type)) throw new Error('format non pris en charge (JPEG, PNG ou WebP)');
        if (file.size > MAX_FILE_BYTES) throw new Error('fichier trop lourd (plus de 25 Mo)');
        let blob: Blob;
        try { blob = await normalizeImport(file); } catch { throw new Error('image illisible'); }
        let res: CheckFaceResult;
        try { res = await api.checkFace(blob, 'import'); } catch { throw new Error('image illisible'); }
        if (res.status !== 'ok') throw new Error(res.message.replace(/\.$/, '').toLowerCase());
        if (looksLikeSomeoneElse(res)) warnKnown = res;
        setPhoto(slots[added]!, { blob, source: 'import', mirror: false });
        added++;
      } catch (err) {
        rejected.push({ file: file.name, reason: (err as Error).message || 'erreur inconnue' });
      }
    }
    setImportLabel('');
    setPhase('idle');
    const ignored = files.length - processed;
    const parts: ReactNode[] = [];
    if (rejected.length) {
      parts.push(<RejectionList key="r" items={rejected}
        title={`${plural(rejected.length, 'photo')} refusée${rejected.length > 1 ? 's' : ''} :`} />);
    }
    if (ignored) parts.push(<p key="i">{plural(ignored, 'photo')} non importée{ignored > 1 ? 's' : ''} : limite de {limits.max} photos.</p>);
    if (warnKnown) parts.push(<p key="k">Un visage importé ressemble fortement à « {warnKnown.known_as} », déjà enregistré(e).</p>);
    if (parts.length) showAlert('warn', <>{parts}</>, true);
    if (added) toast(`${plural(added, 'photo')} importée${added > 1 ? 's' : ''}.`, 'success');
  }

  // --- Enregistrement ---------------------------------------------------------------
  function resetAll() {
    cancelToken.current++;
    photos.forEach(p => p && URL.revokeObjectURL(p.url));
    setPhotos(Array(limits.max).fill(null));
    setAlert(null);
    setCurrent(-1);
    setPhase('idle');
  }

  async function save() {
    const clean = name.trim();
    setAlert(null);
    setPhase('sending');
    try {
      const list = photos.flatMap((p, i) => (p ? [{ blob: p.blob, filename: `${p.source}_${i + 1}.jpg` }] : []));
      const data = await api.enroll(clean, list);
      let text = `${data.message} La personne peut maintenant être reconnue par le scanner.`;
      if (data.rejected.length) {
        text += ` ${plural(data.rejected.length, 'photo')} écartée${data.rejected.length > 1 ? 's' : ''} à l'analyse.`;
      }
      setSuccess({ title: data.updated ? `Profil de ${data.name} complété` : `${data.name} est enregistré(e)`, text, name: data.name });
      camera.stop();
      if (!known.some(p => p.toLowerCase() === data.name.toLowerCase())) setKnown(k => [...k, data.name]);
      setPhase('done');
      toast(`${data.name} ajouté(e) à la base.`, 'success');
    } catch (err) {
      setPhase('idle');
      const e = err instanceof ApiError ? err : new ApiError('Serveur injoignable.', 0);
      showAlert('error', e.rejected.length
        ? <><p>{e.message}</p><RejectionList title="Photos écartées :" items={e.rejected} /></>
        : e.message, true);
    }
  }

  function another() {
    resetAll();
    setSuccess(null);
    setName('');
    setNameTouched(false);
    setConsent(false);
    camera.start('user');
    document.getElementById('name')?.focus();
  }

  // --- Libellés ---------------------------------------------------------------------
  const guidedLeft = freeSlots.filter(i => i < limits.min).length;
  const free = limits.max - count;
  const startLabel = count === 0 ? `Prendre ${limits.min} photos guidées`
    : guidedLeft > 0 ? `Compléter avec la caméra (${guidedLeft})`
    : free > 0 ? 'Ajouter une photo (caméra)' : 'Caméra';
  let hint = !formReady ? "Saisissez un nom et cochez l'accord pour commencer."
    : count === 0 ? `Prenez ${limits.min} photos guidées avec la caméra, importez les vôtres, ou combinez les deux (${limits.min} à ${limits.max} photos).`
    : count < limits.min ? `Encore ${plural(limits.min - count, 'photo')} pour atteindre le minimum de ${limits.min}.`
    : free > 0 ? `Vous pouvez enregistrer, ou ajouter jusqu'à ${plural(free, 'photo')} de plus.`
    : `Limite de ${limits.max} photos atteinte : retirez-en une pour la remplacer.`;
  if (!camera.ready && formReady && count < limits.max && phase === 'idle') hint += " Caméra indisponible : utilisez l'import.";
  const stepIndex = phase === 'done' ? 3 : enough ? 2 : (count > 0 || phase === 'capturing' || phase === 'importing') ? 1 : 0;
  const showNameError = nameTouched && !!nameErr;

  return (
    <>
      <PageHeader title="Enrôler une personne"
        sub={`${limits.min} à ${limits.max} photos, prises avec la caméra (poses guidées) ou importées depuis vos fichiers.`} />

      <div className="enroll-layout">
        <section className="card stage-card" aria-label="Caméra">
          <div className={`stage ${camera.facing === 'user' ? 'mirrored' : ''} ${!camera.ready && camera.error ? 'no-camera' : ''} ${phase === 'done' ? 'finished' : ''}`}>
            <video ref={videoRef} autoPlay playsInline muted />
            <div className={`face-guide ${quality.kind}`} aria-hidden="true" />
            <div className="flash" ref={flashRef} aria-hidden="true" />

            {(!camera.ready || phase === 'done') && (
              <div className="stage-placeholder">
                <Icon name="camera" />
                <p>{phase === 'done' && success ? `${success.name} fait maintenant partie de la base de reconnaissance.`
                  : camera.error ?? 'Activation de la caméra…'}</p>
                {camera.error && phase !== 'done' && (
                  <button type="button" className="btn btn-secondary" onClick={() => camera.start(camera.facing)}>
                    <Icon name="refresh" />Réessayer
                  </button>
                )}
              </div>
            )}

            <div className={`quality-pill ${quality.kind}`} role="status" aria-live="polite">
              <span className="status-dot" /><span>{quality.text}</span>
            </div>

            {phase === 'capturing' && (
              <div className="instruction">
                <span className="instruction-step">{instruction.step}</span>
                <strong className="instruction-text">{instruction.text}</strong>
                <span className="countdown" aria-hidden="true">{instruction.countdown}</span>
              </div>
            )}
          </div>
          <div className="stage-toolbar">
            {camera.canSwitch && (
              <button type="button" className="btn btn-secondary btn-icon" title="Changer de caméra" aria-label="Changer de caméra"
                onClick={() => camera.start((camera.facing === 'user' ? 'environment' : 'user') as Facing)}>
                <Icon name="switch" />
              </button>
            )}
            <span className="hint">Conseil : visage bien éclairé, de face, sans lunettes de soleil ni casquette.</span>
          </div>
        </section>

        <section className="card enroll-panel" aria-label="Informations et photos">
          <ol className="steps" aria-label="Étapes">
            {['Identité', 'Photos', 'Validation'].map((label, i) => (
              <li key={label} className={`step ${i === stepIndex ? 'active' : ''} ${i < stepIndex ? 'done' : ''}`}>
                <span>{i + 1}</span>{label}
              </li>
            ))}
          </ol>

          {phase !== 'done' && (
            <form className="enroll-body" noValidate onSubmit={startCapture}>
              <div className={`field ${showNameError ? 'invalid' : ''}`}>
                <div className="label-row"><label className="label" htmlFor="name">Nom de la personne</label>
                  <span className="hint">{name.length}/50</span></div>
                <input className="input" type="text" id="name" placeholder="ex : Jean Kouadio" autoComplete="off" maxLength={50}
                  required value={name} disabled={['capturing', 'importing', 'sending'].includes(phase)}
                  onChange={e => setName(e.target.value)} onBlur={() => name && setNameTouched(true)} />
                <span className="field-error" aria-live="polite">{showNameError ? nameErr : ''}</span>
                {existing && <span className="hint">« {existing} » est déjà enregistré(e) : ces photos compléteront son profil.</span>}
              </div>

              <label className="checkbox">
                <input type="checkbox" checked={consent} disabled={['capturing', 'importing', 'sending'].includes(phase)}
                  onChange={e => setConsent(e.target.checked)} />
                <span>Cette personne a donné son accord pour l'enregistrement de son visage dans le cadre de ce projet pédagogique.</span>
              </label>

              {alert && (
                <div className={`alert ${alert.kind === 'warn' ? 'warn' : ''}`} role="alert">
                  <Icon name="alert" /><div>{alert.content}</div>
                </div>
              )}

              <div>
                <div className="label-row"><span className="label">Photos</span>
                  <span className="hint">{count}/{limits.max} · minimum {limits.min}</span></div>
                <ul className="thumbs">
                  {poses.map((pose, i) => {
                    const photo = photos[i];
                    const optional = i >= limits.min;
                    const label = photo?.source === 'import' ? 'Importée' : optional ? `${pose.short} (facult.)` : pose.short;
                    return (
                      <li key={i} className={`thumb ${photo ? 'filled' : ''} ${optional ? 'optional' : ''} ${i === current ? 'current' : ''}`}>
                        <div className="thumb-frame">
                          {photo ? <img src={photo.url} alt={`Photo ${i + 1} : ${label}`} className={photo.mirror ? 'mirror' : ''} /> : i + 1}
                          {photo && phase === 'idle' && (
                            <button type="button" className="thumb-remove" title="Retirer" aria-label={`Retirer la photo ${i + 1}`}
                              onClick={() => setPhoto(i, null)}>
                              <Icon name="x" />
                            </button>
                          )}
                        </div>
                        <span className="thumb-label">{label}</span>
                      </li>
                    );
                  })}
                </ul>
              </div>

              {phase === 'capturing' ? (
                <div className="enroll-actions">
                  <button type="button" className="btn btn-secondary btn-block" onClick={cancelCapture}>Arrêter les photos</button>
                </div>
              ) : (
                <div className="enroll-actions">
                  <div className="source-buttons">
                    <button type="submit" className={`btn ${enough ? 'btn-secondary' : 'btn-primary'} btn-lg`}
                      disabled={busy || !formReady || !camera.ready || free === 0}>
                      <Icon name="camera" /><span>{startLabel}</span>
                    </button>
                    <button type="button" className="btn btn-secondary btn-lg" disabled={busy || !formReady || free === 0}
                      onClick={openImport}>
                      <Icon name="upload" />
                      <span>{importLabel || (count > 0 && free > 0 ? `Importer des photos (${free} max)` : 'Importer des photos')}</span>
                    </button>
                    <input ref={importRef} type="file" accept="image/jpeg,image/png,image/webp" multiple hidden
                      onChange={e => onImport(Array.from(e.target.files ?? []))} />
                  </div>
                  <p className="hint center">{hint}</p>
                  {count > 0 && (
                    <div className="enroll-actions">
                      <button type="button" className="btn btn-primary btn-lg btn-block" disabled={!enough || !formReady || busy}
                        onClick={save}>
                        <Icon name="check" />
                        <span>{phase === 'sending' ? 'Analyse des photos…'
                          : enough ? `Enregistrer ${name.trim()} · ${plural(count, 'photo')}` : `Enregistrer (${count}/${limits.min} minimum)`}</span>
                      </button>
                      <button type="button" className="btn btn-ghost btn-block" disabled={busy} onClick={resetAll}>
                        <Icon name="refresh" />Tout recommencer
                      </button>
                    </div>
                  )}
                </div>
              )}
            </form>
          )}

          {phase === 'done' && success && (
            <div className="enroll-success">
              <div className="success-mark"><Icon name="check" className="icon-lg" /></div>
              <h2>{success.title}</h2>
              <p className="muted">{success.text}</p>
              <div className="success-actions">
                <Link to="/scanner" className="btn btn-primary btn-lg btn-block"><Icon name="scan" />Tester dans le scanner</Link>
                <button type="button" className="btn btn-secondary btn-block" onClick={another}>
                  <Icon name="user-plus" />Enrôler une autre personne
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
