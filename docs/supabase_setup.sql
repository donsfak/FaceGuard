-- =====================================================================
-- FaceGuard — schéma Supabase (personnes + pointages)
-- À exécuter dans Supabase : SQL Editor -> New query -> coller -> Run
-- Idempotent : peut être relancé sans risque, y compris sur une base
-- créée par une version précédente de ce fichier.
--
-- AUCUNE donnée biométrique ici : les embeddings de visage restent dans la
-- base locale du serveur FaceGuard (models/faceguard.sqlite3).
-- =====================================================================

-- 1. Personnes : identifiant stable (le même que dans la base locale) + nom affiché
create table if not exists public.persons (
    id            uuid primary key,
    display_name  text        not null,
    created_at    timestamptz not null default now()
);

-- 2. Pointages
create table if not exists public.attendance_logs (
    id               bigint generated always as identity primary key,
    "timestamp"      timestamptz not null default now(),
    user_name        text        not null,
    liveness_status  text,
    confidence_score real
);

-- Si ta table existait déjà avec une colonne "created_at" au lieu de "timestamp",
-- décommente la ligne suivante (le code FaceGuard trie par "timestamp") :
-- alter table public.attendance_logs rename column created_at to "timestamp";

-- Lien vers la personne. "on delete set null" : quand une personne est retirée,
-- son historique de pointages reste, sans lien vers elle.
alter table public.attendance_logs
    add column if not exists person_id uuid references public.persons(id) on delete set null;

create index if not exists attendance_logs_timestamp_idx on public.attendance_logs ("timestamp" desc);
create index if not exists attendance_logs_person_idx    on public.attendance_logs (person_id);

-- 3. Row Level Security : corrige l'erreur "RLS Disabled in Public"
--    Sans RLS, n'importe qui possédant la clé publique "anon" (visible dans
--    n'importe quelle appli cliente) peut lire, modifier ou effacer les données.
alter table public.persons         enable row level security;
alter table public.attendance_logs enable row level security;

-- 4. Aucune policy pour les rôles "anon" et "authenticated" :
--    les tables ne sont pas accessibles depuis Internet avec la clé publique.
--    Le serveur FaceGuard (Python) utilise la clé "service_role", qui contourne
--    RLS. Elle doit rester SECRÈTE : uniquement dans web/.env, jamais dans le
--    navigateur ni sur GitHub.
--
--    Où la trouver : Project Settings -> API Keys -> "service_role"
--    (ou une "Secret key" sb_secret_... sur les projets récents),
--    puis dans web/.env :   SUPABASE_KEY=<clé service_role>

-- 5. Vérification : doit afficher "true" pour les deux tables
select relname, relrowsecurity from pg_class where relname in ('persons', 'attendance_logs');
