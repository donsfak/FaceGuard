// Contrat de l'API FastAPI (web/app.py). Un changement côté serveur doit être
// reporté ici : c'est le seul endroit où le frontend décrit les réponses.

/** Libellés réservés renvoyés par le moteur (core/config.py). */
export const UNKNOWN = 'Inconnu';
export const SPOOF = 'FRAUDE DETECTEE';

/** admin : tout ; viewer (lecteur) : tableau de bord, personnes, scanner. */
export type Role = 'admin' | 'viewer';

export interface SessionState {
  authenticated: boolean;
  role: Role | null;
}

export interface LogEntry {
  id?: number;
  timestamp: string;
  user_name: string;
  liveness_status: string | null;
  confidence_score: number | string | null;
  person_id?: string | null;
}

export interface DayStats {
  today: number;
  present_today: string[];
  absent_today: string[];
  registered: number;
  alerts: number;
}

export interface Dashboard {
  source: string;
  supabase_status: string;
  logs: LogEntry[];
  stats: DayStats;
  /** nom affiché -> identifiant (miniatures des présents / absents) */
  person_ids: Record<string, string>;
}

export interface PersonSummary {
  id: string;
  name: string;
  count: number;
  last_seen: string | null;
  has_photo: boolean;
}

/** Entrée du journal d'audit (GET /api/audit, administrateur uniquement). */
export interface AuditEntry {
  id: number;
  timestamp: string;
  /** rôle de la session au moment de l'action, « ? » si aucune (échec de connexion) */
  actor: Role | '?';
  ip: string | null;
  action: 'login' | 'login_failed' | 'login_blocked' | 'logout' | 'enroll' | 'rename' | 'delete';
  target_id: string | null;
  detail: string;
}

export interface Health {
  status: string;
  people?: number;
  embeddings?: number;
  threshold?: number;
  knn_k?: number;
  supabase?: string;
}

export interface EnrollConfig {
  min_photos: number;
  max_photos: number;
  /** décalage minimal du nez (repère yeux/bouche) exigé pour les poses Gauche / Droite */
  enroll_turn: number;
  /** au-delà : visage déjà enregistré sous un autre nom (même seuil que le serveur) */
  duplicate_sim: number;
}

export type Box = [number, number, number, number];
export type Point = [number, number];

/** Un visage analysé par le scanner (core/tracking.py, FaceTracker.update). */
export interface FaceResult {
  box: Box;
  kps: Point[];
  identity: string;
  person_id: string | null;
  similarity: number;
  liveness: string;
  is_real: boolean;
  track_id: number;
  liveness_progress: number | null;
  /** consigne du défi anti-rejeu (« Tournez la tête vers votre gauche »...), null une fois décidé */
  liveness_hint: string | null;
  /** côté demandé en ce moment, du point de vue de la personne ; null hors consigne de rotation */
  challenge_direction?: 'gauche' | 'droite' | null;
  live_score: number | null;
  confirmed: boolean;
  /** un pointage vient d'être enregistré pour ce visage */
  logged?: boolean;
}

export interface DetectMessage {
  faces: FaceResult[];
  processing_ms?: number;
  frame_size?: [number, number];
  error?: string;
}

export type CheckStatus = 'none' | 'multiple' | 'too_small' | 'too_dark' | 'blurry' | 'spoof' | 'ok';

export interface CheckFaceResult {
  status: CheckStatus;
  message: string;
  faces: number;
  box: Box | null;
  frame_size: [number, number];
  known_as?: string | null;
  similarity?: number;
  background_faces?: number;
  live_score?: number;
  /** position du nez dans le repère (yeux, bouche) : varie quand la tête tourne */
  parallax?: number | null;
}

export interface Rejection {
  file: string;
  reason: string;
}

export interface EnrollResult {
  status: string;
  person_id: string;
  name: string;
  added: number;
  total: number;
  updated: boolean;
  rejected: Rejection[];
  message: string;
}
