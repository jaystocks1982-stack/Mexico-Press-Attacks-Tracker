-- ============================================================================
-- Mexico Press Attacks Tracker — Supabase (PostgreSQL) mirror schema
-- Phase 1: read-only mirror of the desktop SQLite DB + two-way sync metadata.
-- Desktop IDs are TEXT (e.g. "J-<uuid>", incident ids) and are kept as TEXT
-- primary keys here so desktop/mobile IDs never collide.
-- NO personal data is included in this file — structure only.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Extensions
-- ----------------------------------------------------------------------------
create extension if not exists "pgcrypto";   -- gen_random_uuid()

-- ----------------------------------------------------------------------------
-- Sync metadata helper: auto-update updated_at on every row change
-- ----------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  -- Respect an explicitly provided updated_at (the desktop LWW sync pushes the
  -- original edit time inside merge-duplicates upserts); only auto-stamp when the
  -- writer left updated_at unchanged (normal UPDATE) or null (INSERT).
  if tg_op = 'UPDATE' and new.updated_at is not distinct from old.updated_at then
    new.updated_at := now();
  elsif new.updated_at is null then
    new.updated_at := now();
  end if;
  return new;
end;
$$;

-- ----------------------------------------------------------------------------
-- journalists  (mirrors SQLite "journalists")
-- ----------------------------------------------------------------------------
create table if not exists public.journalists (
  id               text primary key,                 -- desktop "J-<uuid>"
  "name"           text,
  age              text,
  city             text,
  state            text,
  outlet           text,
  role_title       text,
  beat             text,
  bio              text,
  photo_filename   text,                             -- object name in journalist-photos bucket
  cpj_documented   text,
  carta_entry      text,
  carta_id         text,
  gender           text,
  vulnerable_group text,
  bio_en           text,                             -- offline translation cache (never overwrites bio)
  bio_es           text,
  -- sync metadata
  updated_at       timestamptz not null default now(),
  deleted_at       timestamptz null                  -- soft delete for two-way sync
);

-- ----------------------------------------------------------------------------
-- incidents  (mirrors SQLite "incidents")
-- NOTE: SQLite declares no formal FK on journalist_id (soft link); we keep it
-- as a plain nullable text column + index, matching desktop behavior exactly.
-- ----------------------------------------------------------------------------
create table if not exists public.incidents (
  id                   text primary key,
  "date"               text not null,                 -- ISO YYYY-MM-DD (kept TEXT to mirror SQLite)
  state                text not null,
  municipality         text,
  victim               text not null,
  outlet               text,
  role                 text,
  "type"               text not null,
  perpetrator          text,
  "perpetratorDetail"  text,
  status               text,
  source               text,
  notes                text,
  "createdAt"          text,
  "updatedAt"          text,
  cpj_documented       text default 'Pending',
  carta_id             text default '',
  target_type          text default 'Journalist',
  gender               text default 'Unspecified',
  gender_violence      text default 'No',
  vulnerable_group     text default 'None / Unspecified',
  notes_en             text,
  notes_es             text,
  perp_details_en      text,
  perp_details_es      text,
  journalist_id        text default '',                -- soft link -> journalists.id
  -- sync metadata
  updated_at           timestamptz not null default now(),
  deleted_at           timestamptz null
);

-- ----------------------------------------------------------------------------
-- journalist_articles  (mirrors SQLite "journalist_articles")
-- ----------------------------------------------------------------------------
create table if not exists public.journalist_articles (
  id             text primary key,
  journalist_id  text,                                -- soft link -> journalists.id
  url            text,
  outlet_name    text,
  article_title  text,
  date_added     text,
  title_en       text,
  title_es       text,
  -- sync metadata
  updated_at     timestamptz not null default now(),
  deleted_at     timestamptz null
);

-- ----------------------------------------------------------------------------
-- translation_cache  (mirrors SQLite "translation_cache"; composite PK)
-- ----------------------------------------------------------------------------
create table if not exists public.translation_cache (
  source_hash     text not null,
  target_lang     text not null,
  translated_text text not null,
  updated_at      timestamptz not null default now(),
  deleted_at      timestamptz null,
  primary key (source_hash, target_lang)
);

-- ----------------------------------------------------------------------------
-- Indexes (mirror query patterns: dossier lookup, chronological log, sync)
-- ----------------------------------------------------------------------------
create index if not exists idx_incidents_journalist_id on public.incidents (journalist_id);
create index if not exists idx_incidents_date        on public.incidents ("date" desc);
create index if not exists idx_incidents_updated_at  on public.incidents (updated_at);
create index if not exists idx_incidents_deleted_at  on public.incidents (deleted_at);
create index if not exists idx_articles_journalist_id on public.journalist_articles (journalist_id);
create index if not exists idx_articles_updated_at   on public.journalist_articles (updated_at);
create index if not exists idx_journalists_name      on public.journalists (lower("name"));
create index if not exists idx_journalists_updated_at on public.journalists (updated_at);

-- ----------------------------------------------------------------------------
-- Auto-update updated_at triggers
-- ----------------------------------------------------------------------------
drop trigger if exists trg_journalists_updated_at on public.journalists;
create trigger trg_journalists_updated_at before update on public.journalists
  for each row execute function public.set_updated_at();

drop trigger if exists trg_incidents_updated_at on public.incidents;
create trigger trg_incidents_updated_at before update on public.incidents
  for each row execute function public.set_updated_at();

drop trigger if exists trg_articles_updated_at on public.journalist_articles;
create trigger trg_articles_updated_at before update on public.journalist_articles
  for each row execute function public.set_updated_at();

drop trigger if exists trg_translation_cache_updated_at on public.translation_cache;
create trigger trg_translation_cache_updated_at before update on public.translation_cache
  for each row execute function public.set_updated_at();

-- ----------------------------------------------------------------------------
-- Row-Level Security: STRICT. Only authenticated users may access anything;
-- no anon/public access at all. Restrict further to a single owner UUID by
-- setting app.owner_uuid (see below) — policies use coalesce for flexibility.
-- ----------------------------------------------------------------------------
alter table public.journalists          enable row level security;
alter table public.incidents            enable row level security;
alter table public.journalist_articles  enable row level security;
alter table public.translation_cache    enable row level security;

-- Optional single-owner hardening: set this once to your user UUID, e.g.
--   alter database postgres set app.owner_uuid = '<your-auth-user-uuid>';
-- Policies below allow any authenticated user; to lock to one owner, replace
-- (auth.uid() is not null) with (auth.uid()::text = current_setting('app.owner_uuid', true)).

create policy "authenticated full access journalists"
  on public.journalists for all
  to authenticated
  using (auth.uid() is not null)
  with check (auth.uid() is not null);

create policy "authenticated full access incidents"
  on public.incidents for all
  to authenticated
  using (auth.uid() is not null)
  with check (auth.uid() is not null);

create policy "authenticated full access articles"
  on public.journalist_articles for all
  to authenticated
  using (auth.uid() is not null)
  with check (auth.uid() is not null);

create policy "authenticated full access translation_cache"
  on public.translation_cache for all
  to authenticated
  using (auth.uid() is not null)
  with check (auth.uid() is not null);

-- ----------------------------------------------------------------------------
-- Storage: private bucket for journalist portraits (mirrors desktop Images/)
-- ----------------------------------------------------------------------------
insert into storage.buckets (id, name, public)
values ('journalist-photos', 'journalist-photos', false)
on conflict (id) do nothing;

-- Storage RLS: only authenticated users can touch objects; no public access.
create policy "authenticated read journalist photos"
  on storage.objects for select to authenticated
  using (bucket_id = 'journalist-photos' and auth.uid() is not null);

create policy "authenticated upload journalist photos"
  on storage.objects for insert to authenticated
  with check (bucket_id = 'journalist-photos' and auth.uid() is not null);

create policy "authenticated update journalist photos"
  on storage.objects for update to authenticated
  using (bucket_id = 'journalist-photos' and auth.uid() is not null)
  with check (bucket_id = 'journalist-photos' and auth.uid() is not null);

create policy "authenticated delete journalist photos"
  on storage.objects for delete to authenticated
  using (bucket_id = 'journalist-photos' and auth.uid() is not null);

-- ----------------------------------------------------------------------------
-- Realtime (optional, for live two-way sync): publish the synced tables
-- ----------------------------------------------------------------------------
alter publication supabase_realtime add table public.journalists;
alter publication supabase_realtime add table public.incidents;
alter publication supabase_realtime add table public.journalist_articles;

-- ============================================================================
-- Phase 4 (v3.0.0): case management, directory & action queue.
-- Same sync conventions: TEXT pk, updated_at (auto-stamped), deleted_at
-- soft-delete tombstone. Strict RLS: authenticated users only.
-- ============================================================================

create table if not exists public.support_cases (
  id                  text primary key,
  journalist_name     text default '',
  outlet              text default '',
  role                text default '',
  state_city          text default '',
  risk_level          text default 'Monitoring',   -- Critical/High/Moderate/Monitoring/Closed
  situation_summary   text default '',
  check_in_days       integer default 14,
  last_contacted_at   text default '',
  support_needs_json  text default '{}',            -- JSON dict category -> {status, note}
  partner_ids_json    text default '[]',            -- JSON list of contacts_partners.id
  notes               text default '',
  updated_at          timestamptz not null default now(),
  deleted_at          timestamptz null
);

create table if not exists public.case_logs (
  id          text primary key,
  case_id     text default '',                      -- soft link -> support_cases.id
  logged_at   text default '',
  channel     text default 'Signal',                -- Signal/WhatsApp/Email/Proton/Phone/In person/Other
  summary     text default '',
  updated_at  timestamptz not null default now(),
  deleted_at  timestamptz null
);

create table if not exists public.contacts_journalists (
  id                text primary key,
  name              text default '',
  outlet            text default '',
  role              text default '',
  state_city        text default '',
  preferred_channel text default 'Signal',
  phone_handle      text default '',
  email             text default '',
  emergency_contact text default '',
  languages         text default '',
  notes             text default '',
  updated_at        timestamptz not null default now(),
  deleted_at        timestamptz null
);

create table if not exists public.contacts_partners (
  id            text primary key,
  org_name      text default '',
  category      text default 'Other',
  contact_person text default '',
  email         text default '',
  phone_signal  text default '',
  focus_area    text default '',
  notes         text default '',
  updated_at    timestamptz not null default now(),
  deleted_at    timestamptz null
);

create table if not exists public.tasks (
  id         text primary key,
  title      text default '',
  case_id    text default '',                        -- optional link -> support_cases.id
  partner_id text default '',                        -- optional link -> contacts_partners.id
  priority   text default 'Normal',                  -- Urgent/Normal/Low
  due_date   text default '',                        -- YYYY-MM-DD, nullable
  status     text default 'Open',                    -- Open/Done
  notes      text default '',
  updated_at timestamptz not null default now(),
  deleted_at timestamptz null
);

create index if not exists idx_case_logs_case        on public.case_logs (case_id);
create index if not exists idx_case_logs_updated_at  on public.case_logs (updated_at);
create index if not exists idx_support_cases_risk    on public.support_cases (risk_level);
create index if not exists idx_support_cases_updated on public.support_cases (updated_at);
create index if not exists idx_contacts_j_updated    on public.contacts_journalists (updated_at);
create index if not exists idx_contacts_p_updated    on public.contacts_partners (updated_at);
create index if not exists idx_tasks_status          on public.tasks (status);
create index if not exists idx_tasks_due             on public.tasks (due_date);
create index if not exists idx_tasks_updated         on public.tasks (updated_at);

-- auto-update triggers (same set_updated_at function as Phase 1-3)
-- NOTE: DDL in a loop must run inside a PL/pgSQL DO block with FOREACH.
do $$
declare
  t text;
begin
  foreach t in array array['support_cases', 'case_logs', 'contacts_journalists', 'contacts_partners', 'tasks'] loop
    execute format('drop trigger if exists trg_%I_updated_at on public.%I', t, t);
    execute format('create trigger trg_%I_updated_at before update on public.%I for each row execute function public.set_updated_at()', t, t);
  end loop;
end $$;

-- RLS: strict, authenticated only
alter table public.support_cases        enable row level security;
alter table public.case_logs            enable row level security;
alter table public.contacts_journalists enable row level security;
alter table public.contacts_partners    enable row level security;
alter table public.tasks                enable row level security;

create policy "authenticated full access support_cases"
  on public.support_cases for all to authenticated
  using (auth.uid() is not null) with check (auth.uid() is not null);
create policy "authenticated full access case_logs"
  on public.case_logs for all to authenticated
  using (auth.uid() is not null) with check (auth.uid() is not null);
create policy "authenticated full access contacts_journalists"
  on public.contacts_journalists for all to authenticated
  using (auth.uid() is not null) with check (auth.uid() is not null);
create policy "authenticated full access contacts_partners"
  on public.contacts_partners for all to authenticated
  using (auth.uid() is not null) with check (auth.uid() is not null);
create policy "authenticated full access tasks"
  on public.tasks for all to authenticated
  using (auth.uid() is not null) with check (auth.uid() is not null);

-- realtime for the new tables
alter publication supabase_realtime add table public.support_cases;
alter publication supabase_realtime add table public.case_logs;
alter publication supabase_realtime add table public.contacts_journalists;
alter publication supabase_realtime add table public.contacts_partners;
alter publication supabase_realtime add table public.tasks;

-- explicit grants for the Phase 4 tables (RLS policies already restrict to
-- authenticated; these grants allow the authenticated role to use the tables)
grant select, insert, update, delete on table public.support_cases        to authenticated;
grant select, insert, update, delete on table public.case_logs            to authenticated;
grant select, insert, update, delete on table public.contacts_journalists to authenticated;
grant select, insert, update, delete on table public.contacts_partners    to authenticated;
grant select, insert, update, delete on table public.tasks                to authenticated;
