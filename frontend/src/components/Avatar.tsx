import { useState } from 'react';
import { photoUrl } from '../api/client';
import { SPOOF, UNKNOWN } from '../api/types';

/** Initiale de la personne, remplacée par sa miniature si son identifiant est connu. */
export function Avatar({ name, id, size = '' }: { name: string; id?: string | null; size?: string }) {
  const [broken, setBroken] = useState(false);
  const special = name === UNKNOWN ? 'avatar-unknown' : name === SPOOF ? 'avatar-danger' : '';
  const letter = name === UNKNOWN ? '?' : name === SPOOF ? '!' : (name || '?').trim().charAt(0).toUpperCase();
  const showPhoto = !!id && !special && !broken;
  return (
    <span className={`avatar ${size} ${special}`.replace(/\s+/g, ' ').trim()} aria-hidden="true">
      {letter}
      {showPhoto && <img src={photoUrl(id)} alt="" loading="lazy" onError={() => setBroken(true)} />}
    </span>
  );
}
