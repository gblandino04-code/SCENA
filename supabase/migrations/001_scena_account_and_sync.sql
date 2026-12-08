-- =============================================================================
-- SCENA — Fase 2 (Account + Sync Bookmarks/Preferenze) & Schema Base Fase 3 Manga
-- Backend: Supabase Free (Postgres + Auth + Row Level Security)
-- Sicurezza: SOLO anon/publishable key nel client + RLS rigorosa auth.uid() = user_id.
--            NESSUNA chiave service_role nell'app o nel repository.
-- =============================================================================

create extension if not exists pgcrypto;

-- Trigger universale per imporre updated_at dal clock del server Postgres (immune a clock skew dei client)
create or replace function public.scena_set_server_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- -----------------------------------------------------------------------------
-- 1. Preferenze Utente (SOLO Tipo B — mai token, cookie, credenziali o path locali)
-- -----------------------------------------------------------------------------
create table if not exists public.user_preferences (
  user_id uuid primary key references auth.users(id) on delete cascade,
  prefs jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

drop trigger if exists trg_user_preferences_updated_at on public.user_preferences;
create trigger trg_user_preferences_updated_at
before insert or update on public.user_preferences
for each row execute function public.scena_set_server_updated_at();

alter table public.user_preferences enable row level security;
alter table public.user_preferences force row level security;

drop policy if exists user_preferences_own_all on public.user_preferences;
create policy user_preferences_own_all on public.user_preferences
  for all
  to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- -----------------------------------------------------------------------------
-- 2. Bookmarks sincronizzati (ID canonico, tombstone deleted_at, LWW + max() progress)
-- -----------------------------------------------------------------------------
create table if not exists public.bookmarks (
  user_id uuid not null references auth.users(id) on delete cascade,
  canonical_id text not null,
  source text not null,
  media_id text not null,
  slug text not null default '',
  title text not null default '',
  category text not null default 'saved',
  aspect text not null default '16:9',
  cover_url text not null default '',
  pinned boolean not null default false,
  pin_order integer not null default 0,
  track_releases boolean not null default false,
  is_upcoming boolean not null default false,
  series_status text not null default 'unknown',
  watched_state text not null default 'in_progress',
  completed_at bigint,
  progress_label text not null default '',
  progress_sec integer not null default 0,
  duration_sec integer not null default 0,
  watched_episodes integer not null default 0,
  known_episodes integer not null default 0,
  tracked_season integer not null default 1,
  known_seasons integer not null default 0,
  seasons_info jsonb not null default '[]'::jsonb,
  watched_by_season jsonb not null default '{}'::jsonb,
  episode_progress jsonb not null default '{}'::jsonb,
  current_episode jsonb,
  extra jsonb not null default '{}'::jsonb,
  client_created_at bigint not null default 0,
  updated_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (user_id, canonical_id)
);

create index if not exists idx_bookmarks_user_updated
  on public.bookmarks (user_id, updated_at);

drop trigger if exists trg_bookmarks_updated_at on public.bookmarks;
create trigger trg_bookmarks_updated_at
before insert or update on public.bookmarks
for each row execute function public.scena_set_server_updated_at();

alter table public.bookmarks enable row level security;
alter table public.bookmarks force row level security;

drop policy if exists bookmarks_own_all on public.bookmarks;
create policy bookmarks_own_all on public.bookmarks
  for all
  to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- -----------------------------------------------------------------------------
-- 3. Cronologia "Continua a guardare" (opzionale, default off, retention limitata)
-- -----------------------------------------------------------------------------
create table if not exists public.watch_history_sync (
  user_id uuid not null references auth.users(id) on delete cascade,
  entry_id text not null,
  source text not null,
  media_id text not null,
  progress_sec integer not null default 0,
  duration_sec integer not null default 0,
  watched_at bigint not null default 0,
  payload jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (user_id, entry_id)
);

create index if not exists idx_watch_history_user_updated
  on public.watch_history_sync (user_id, updated_at);

drop trigger if exists trg_watch_history_updated_at on public.watch_history_sync;
create trigger trg_watch_history_updated_at
before insert or update on public.watch_history_sync
for each row execute function public.scena_set_server_updated_at();

alter table public.watch_history_sync enable row level security;
alter table public.watch_history_sync force row level security;

drop policy if exists watch_history_own_all on public.watch_history_sync;
create policy watch_history_own_all on public.watch_history_sync
  for all
  to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- -----------------------------------------------------------------------------
-- 4. Schema predisposto Fase 3 — App Manga (sites, series, site_series, library, progress)
-- -----------------------------------------------------------------------------
create table if not exists public.manga_series (
  id text primary key,
  title text not null,
  type text not null default 'manga',
  cover_url text not null default '',
  mu_id text,
  al_id text,
  md_id text,
  updated_at timestamptz not null default now()
);

alter table public.manga_series enable row level security;
drop policy if exists manga_series_read_auth on public.manga_series;
create policy manga_series_read_auth on public.manga_series
  for select to authenticated using (true);
drop policy if exists manga_series_write_auth on public.manga_series;
create policy manga_series_write_auth on public.manga_series
  for insert to authenticated with check (true);

create table if not exists public.manga_site_series (
  id text primary key,
  series_id text not null references public.manga_series(id) on delete cascade,
  site_id text not null,
  slug text not null,
  url text not null,
  updated_at timestamptz not null default now()
);

alter table public.manga_site_series enable row level security;
drop policy if exists manga_site_series_read_auth on public.manga_site_series;
create policy manga_site_series_read_auth on public.manga_site_series
  for select to authenticated using (true);
drop policy if exists manga_site_series_write_auth on public.manga_site_series;
create policy manga_site_series_write_auth on public.manga_site_series
  for insert to authenticated with check (true);

create table if not exists public.manga_library (
  user_id uuid not null references auth.users(id) on delete cascade,
  series_id text not null references public.manga_series(id) on delete cascade,
  status text not null default 'reading',
  updated_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (user_id, series_id)
);

drop trigger if exists trg_manga_library_updated_at on public.manga_library;
create trigger trg_manga_library_updated_at
before insert or update on public.manga_library
for each row execute function public.scena_set_server_updated_at();

alter table public.manga_library enable row level security;
alter table public.manga_library force row level security;
drop policy if exists manga_library_own_all on public.manga_library;
create policy manga_library_own_all on public.manga_library
  for all to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

create table if not exists public.manga_progress (
  user_id uuid not null references auth.users(id) on delete cascade,
  series_id text not null references public.manga_series(id) on delete cascade,
  site_series_id text not null default '',
  chapter_text text not null default '',
  chapter_num double precision not null default 0,
  img_index integer not null default 0,
  ratio double precision not null default 0,
  read_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  deleted_at timestamptz,
  primary key (user_id, series_id)
);

drop trigger if exists trg_manga_progress_updated_at on public.manga_progress;
create trigger trg_manga_progress_updated_at
before insert or update on public.manga_progress
for each row execute function public.scena_set_server_updated_at();

alter table public.manga_progress enable row level security;
alter table public.manga_progress force row level security;
drop policy if exists manga_progress_own_all on public.manga_progress;
create policy manga_progress_own_all on public.manga_progress
  for all to authenticated
  using (auth.uid() = user_id)
  with check (auth.uid() = user_id);

-- -----------------------------------------------------------------------------
-- 5. Eliminazione Account Self-Service (CASCADE su tutte le tabelle utente, senza service_role)
-- -----------------------------------------------------------------------------
create or replace function public.delete_my_account()
returns jsonb
language plpgsql
security definer
set search_path = public, auth
as $$
declare
  uid uuid := auth.uid();
begin
  if uid is null then
    raise exception 'NOT_AUTHENTICATED';
  end if;
  delete from auth.users where id = uid;
  return jsonb_build_object('ok', true, 'deleted_user_id', uid::text);
end;
$$;

revoke all on function public.delete_my_account() from public;
grant execute on function public.delete_my_account() to authenticated;
