import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import type { PersonSummary } from '../api/types';
import { Avatar } from '../components/Avatar';
import { Icon } from '../components/Icon';
import { PageHeader } from '../components/Layout';
import { useToast } from '../components/Toast';
import { useAuth } from '../hooks/useAuth';
import { fmtRelative } from '../lib/format';

/** Boîte de dialogue native (<dialog>) pilotée par React : ouverte tant que `open`. */
function Modal({ open, onClose, labelledBy, children }: {
  open: boolean; onClose: () => void; labelledBy: string; children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog className="modal" ref={ref} aria-labelledby={labelledBy} onClose={onClose}>
      {children}
    </dialog>
  );
}

export default function PeoplePage() {
  const toast = useToast();
  const { isAdmin } = useAuth();
  const [people, setPeople] = useState<PersonSummary[] | null>(null);
  const [query, setQuery] = useState('');
  const [toDelete, setToDelete] = useState<PersonSummary | null>(null);
  const [toRename, setToRename] = useState<PersonSummary | null>(null);
  const [newName, setNewName] = useState('');
  const [renameError, setRenameError] = useState('');
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);

  const load = useCallback(() => api.people().then(setPeople).catch(() => setPeople([])), []);
  useEffect(() => { load(); }, [load]);

  const q = query.trim().toLowerCase();
  const visible = (people ?? []).filter(p => !q || p.name.toLowerCase().includes(q));

  async function confirmDelete() {
    if (!toDelete) return;
    const person = toDelete;
    setToDelete(null);
    try {
      const r = await api.deletePerson(person.id);
      setRemoving(person.id);
      window.setTimeout(() => {
        setPeople(list => (list ?? []).filter(p => p.id !== person.id));
        setRemoving(null);
      }, 300);
      toast(r.message, 'success');
    } catch (err) {
      toast(`Impossible de retirer ${person.name} : ${err instanceof ApiError ? err.message : 'serveur injoignable'}`, 'error');
    }
  }

  function openRename(person: PersonSummary) {
    setToRename(person);
    setNewName(person.name);
    setRenameError('');
  }

  async function submitRename(e: FormEvent) {
    e.preventDefault();
    if (!toRename) return;
    const value = newName.trim();
    if (!value || value === toRename.name) { setToRename(null); return; }
    setBusy(true);
    try {
      const r = await api.renamePerson(toRename.id, value);
      setPeople(list => (list ?? []).map(p => (p.id === toRename.id ? { ...p, name: r.name } : p)));
      toast(r.message, 'success');
      setToRename(null);
    } catch (err) {
      setRenameError(err instanceof ApiError ? err.message : 'Serveur injoignable.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Personnes enregistrées"
        sub={<>{people?.length ?? '…'} personne(s) reconnaissable(s) par le système.</>}>
        {!!people?.length && (
          <div className="input-icon" style={{ width: 240, maxWidth: '100%' }}>
            <Icon name="search" />
            <input type="search" className="input" placeholder="Rechercher" aria-label="Rechercher une personne"
              style={{ minHeight: 40 }} value={query} onChange={e => setQuery(e.target.value)} />
          </div>
        )}
        {isAdmin && <Link to="/register" className="btn btn-primary"><Icon name="user-plus" />Enrôler une personne</Link>}
      </PageHeader>

      {!!visible.length && (
        <div className="people-grid">
          {visible.map(person => (
            <article key={person.id} className={`card person-card ${removing === person.id ? 'removing' : ''}`}>
              <div className="person-top">
                <Avatar name={person.name} id={person.has_photo ? person.id : null} size="avatar-lg" />
                <div className="person-info">
                  <span className="person-name">{person.name}</span>
                  <span className="person-meta">
                    {person.last_seen ? `Dernier passage ${fmtRelative(person.last_seen)}` : 'Jamais pointé(e)'}
                  </span>
                </div>
              </div>
              <div className="person-foot">
                {person.count < 8 ? (
                  <span className="badge badge-warn"
                    title="Moins de 8 photos : la reconnaissance sera moins fiable. Complétez son profil depuis la page Enrôler, avec le même nom.">
                    <Icon name="alert" />{person.count} photo{person.count > 1 ? 's' : ''} seulement
                  </span>
                ) : (
                  <span className="badge badge-ok" title="Nombre d'embeddings (photos exploitables) dans la base">
                    <Icon name="check" />{person.count} photos
                  </span>
                )}
                {isAdmin && <span className="person-actions">
                  <button type="button" className="btn btn-ghost btn-icon" title="Renommer" aria-label={`Renommer ${person.name}`}
                    onClick={() => openRename(person)}>
                    <Icon name="edit" />
                  </button>
                  <button type="button" className="btn btn-danger-ghost" style={{ minHeight: 34, padding: '6px 12px' }}
                    onClick={() => setToDelete(person)}>
                    <Icon name="trash" />Retirer
                  </button>
                </span>}
              </div>
            </article>
          ))}
        </div>
      )}

      {!!people?.length && !visible.length && (
        <div className="card empty"><Icon name="search" /><strong>Aucune personne ne correspond</strong></div>
      )}

      {people?.length === 0 && (
        <div className="card empty">
          <Icon name="users" />
          <strong>Aucune personne enregistrée</strong>
          <span>Enrôlez une première personne pour que le scanner puisse la reconnaître.</span>
          {isAdmin && <Link to="/register" className="btn btn-primary"><Icon name="user-plus" />Enrôler une personne</Link>}
        </div>
      )}

      <Modal open={!!toDelete} onClose={() => setToDelete(null)} labelledBy="delete-title">
        <div className="modal-body">
          <h2 id="delete-title">Retirer {toDelete?.name} ?</h2>
          <p className="muted">Cette personne ne sera plus reconnue par le scanner. Ses photos et ses empreintes de
            visage sont <strong>effacées définitivement</strong> ; son historique de pointages reste visible jusqu'à
            la fin de leur durée de conservation.</p>
        </div>
        <div className="modal-actions">
          <button type="button" className="btn btn-secondary" onClick={() => setToDelete(null)}>Annuler</button>
          <button type="button" className="btn btn-danger" onClick={confirmDelete}><Icon name="trash" />Retirer</button>
        </div>
      </Modal>

      <Modal open={!!toRename} onClose={() => setToRename(null)} labelledBy="rename-title">
        <form onSubmit={submitRename}>
          <div className="modal-body">
            <h2 id="rename-title">Renommer {toRename?.name}</h2>
            <p className="muted">Ses photos, sa reconnaissance et son historique de pointages sont conservés.</p>
            <div className={`field ${renameError ? 'invalid' : ''}`} style={{ marginTop: 14 }}>
              <label className="label" htmlFor="new-name">Nouveau nom</label>
              <input className="input" id="new-name" maxLength={50} autoComplete="off" required autoFocus
                value={newName} onChange={e => { setNewName(e.target.value); setRenameError(''); }} />
              <span className="field-error" aria-live="polite">{renameError}</span>
            </div>
          </div>
          <div className="modal-actions">
            <button type="button" className="btn btn-secondary" onClick={() => setToRename(null)}>Annuler</button>
            <button type="submit" className="btn btn-primary" disabled={busy}><Icon name="edit" />Renommer</button>
          </div>
        </form>
      </Modal>
    </>
  );
}
