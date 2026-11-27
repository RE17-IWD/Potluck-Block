-- Block Potluck: Supabase / Postgres schema
-- ------------------------------------------------------------------
-- Security model:
--   * All three tables have Row Level Security ON with NO policies, and
--     table privileges are revoked from the public API roles. Nobody can
--     read or write tables directly through the Supabase REST API.
--   * The app server calls ONLY the bp_* functions below (SECURITY DEFINER).
--     Each function checks the caller's random token itself, never returns
--     tokens, and cleans its own input (so even a leaked API key can't store
--     junk that breaks a potluck page).
-- Safe to re-run: everything uses IF NOT EXISTS / CREATE OR REPLACE.

create table if not exists public.potlucks (
  id           text primary key check (id ~ '^[A-Za-z0-9_-]{4,32}$'),
  title        text not null check (char_length(title) between 1 and 80),
  date         text check (char_length(date) <= 10),
  time         text check (char_length(time) <= 5),
  location     text check (char_length(location) <= 120),
  description  text check (char_length(description) <= 500),
  host_name    text check (char_length(host_name) <= 40),
  admin_token  text not null check (char_length(admin_token) >= 16),
  slots        jsonb not null,
  created_at   timestamptz not null default now()
);

create table if not exists public.attendees (
  id          bigint generated always as identity primary key,
  potluck_id  text not null references public.potlucks(id) on delete cascade,
  name        text not null check (char_length(name) between 1 and 40),
  unit        text check (char_length(unit) <= 30),
  party_size  int  not null default 1 check (party_size between 1 and 20),
  needs       jsonb not null default '[]'::jsonb,
  token       text not null unique check (char_length(token) >= 16),
  created_at  timestamptz not null default now()
);
alter table public.attendees add column if not exists is_host boolean not null default false;
alter table public.attendees add column if not exists needs_private boolean not null default false;
alter table public.potlucks add column if not exists tz text check (char_length(tz) <= 64);
create index if not exists attendees_potluck_idx on public.attendees(potluck_id);

create table if not exists public.dishes (
  id           bigint generated always as identity primary key,
  potluck_id   text not null references public.potlucks(id) on delete cascade,
  attendee_id  bigint not null references public.attendees(id) on delete cascade,
  name         text not null check (char_length(name) between 1 and 80),
  category     text not null check (category in ('main','side','dessert','drink','supplies')),
  diet         jsonb not null default '[]'::jsonb,
  contains     text check (char_length(contains) <= 120),
  serves       int check (serves between 1 and 200),
  created_at   timestamptz not null default now()
);
create index if not exists dishes_potluck_idx on public.dishes(potluck_id);
create index if not exists dishes_attendee_idx on public.dishes(attendee_id);

-- Per-connection rate limiting (keys are hashed by the app; no raw IPs stored).
create table if not exists public.rate_hits (
  key  text not null,
  at   timestamptz not null default now()
);
create index if not exists rate_hits_key_idx on public.rate_hits(key, at);
alter table public.rate_hits enable row level security;
revoke all on table public.rate_hits from anon, authenticated;

alter table public.potlucks  enable row level security;
alter table public.attendees enable row level security;
alter table public.dishes    enable row level security;
revoke all on table public.potlucks, public.attendees, public.dishes from anon, authenticated;


-- ---------- input-cleaning helpers (internal; not callable through the API) ----------

-- Keep only known diet tags, de-duplicated and sorted. Anything else becomes [].
create or replace function public.bp_diet(j jsonb)
returns jsonb language sql immutable set search_path = '' as $$
  select coalesce(jsonb_agg(x order by x), '[]'::jsonb)
  from (select distinct x from jsonb_array_elements_text(
          case when jsonb_typeof(j) = 'array' then j else '[]'::jsonb end) as t(x)
        where x in ('vegetarian','vegan','gluten-free','dairy-free','nut-free','halal')) s
$$;

-- Safe integer: non-numbers give dflt, numbers are clamped to [lo, hi].
create or replace function public.bp_int(v text, lo int, hi int, dflt int)
returns int language plpgsql immutable set search_path = '' as $$
begin
  if v is null or v !~ '^\s*-?\d{1,9}\s*$' then return dflt; end if;
  return least(greatest(v::int, lo), hi);
end $$;

-- Slots: always an object with exactly the five courses, each 0..30.
create or replace function public.bp_slots(j jsonb)
returns jsonb language sql immutable set search_path = '' as $$
  select jsonb_object_agg(c, public.bp_int(
           case when jsonb_typeof(j) = 'object' then j->>c end, 0, 30, 0))
  from unnest(array['main','side','dessert','drink','supplies']) as c
$$;


-- ---------- API functions ----------

-- Create a potluck and its host (as the first attendee) in one transaction.
create or replace function public.bp_create_potluck(p jsonb, host jsonb)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into potlucks (id, title, date, time, location, description, host_name, admin_token, slots, tz)
  values (p->>'id', p->>'title', p->>'date', p->>'time', p->>'location', p->>'description',
          p->>'host_name', p->>'admin_token', bp_slots(p->'slots'), left(p->>'tz', 64));
  insert into attendees (potluck_id, name, unit, party_size, needs, token, is_host, needs_private)
  values (p->>'id', host->>'name', host->>'unit', bp_int(host->>'party_size', 1, 12, 1),
          bp_diet(host->'needs'), host->>'token', true, coalesce((host->>'needs_private')::boolean, false));
  return jsonb_build_object('ok', true);
end $$;


-- Everything the page needs, minus secrets. Returns null if the potluck doesn't exist.
create or replace function public.bp_view(pid text, tok text, adm text)
returns jsonb language plpgsql stable security definer set search_path = public, pg_temp as $$
declare
  pl potlucks;
  me attendees;
begin
  select * into pl from potlucks where id = pid;
  if not found then return null; end if;
  if coalesce(tok, '') <> '' then
    select * into me from attendees where potluck_id = pid and token = tok;
  end if;
  return jsonb_build_object(
    'potluck', jsonb_build_object(
        'id', pl.id, 'title', pl.title, 'date', pl.date, 'time', pl.time,
        'location', pl.location, 'description', pl.description,
        'host_name', pl.host_name, 'slots', bp_slots(pl.slots), 'tz', pl.tz,
        'created_at', extract(epoch from pl.created_at)),
    'is_admin', (coalesce(adm, '') <> '' and adm = pl.admin_token),
    'me', case when me.id is null then null else jsonb_build_object(
        'id', me.id, 'name', me.name, 'unit', me.unit,
        'party_size', me.party_size, 'needs', bp_diet(me.needs),
        'needs_private', me.needs_private) end,
    'attendees', coalesce((
        select jsonb_agg(jsonb_build_object('id', a.id, 'name', a.name, 'unit', a.unit,
                                            'party_size', a.party_size, 'is_host', a.is_host)
                         order by a.id)
        from attendees a where a.potluck_id = pid), '[]'::jsonb),
    -- anonymous: sorted by needs, no names or ids
    'needs', coalesce((
        select jsonb_agg(jsonb_build_object('party_size', a.party_size, 'needs', bp_diet(a.needs),
                                            'private', a.needs_private)
                         order by bp_diet(a.needs)::text, a.party_size)
        from attendees a where a.potluck_id = pid and bp_diet(a.needs) <> '[]'::jsonb), '[]'::jsonb),
    'dishes', coalesce((
        select jsonb_agg(jsonb_build_object('id', d.id, 'attendee_id', d.attendee_id,
                                            'name', d.name, 'category', d.category,
                                            'diet', bp_diet(d.diet), 'contains', d.contains,
                                            'serves', d.serves) order by d.id)
        from dishes d where d.potluck_id = pid), '[]'::jsonb)
  );
end $$;


create or replace function public.bp_join(pid text, att jsonb)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
declare new_id bigint;
begin
  perform 1 from potlucks where id = pid for update;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if (select count(*) from attendees where potluck_id = pid) >= 150 then
    return jsonb_build_object('error', 'guest_limit');
  end if;
  if exists (select 1 from attendees where potluck_id = pid and lower(name) = lower(att->>'name')) then
    return jsonb_build_object('error', 'name_taken');
  end if;
  insert into attendees (potluck_id, name, unit, party_size, needs, token, needs_private)
  values (pid, att->>'name', att->>'unit', bp_int(att->>'party_size', 1, 12, 1),
          bp_diet(att->'needs'), att->>'token', coalesce((att->>'needs_private')::boolean, false))
  returning id into new_id;
  return jsonb_build_object('id', new_id);
end $$;


create or replace function public.bp_update_me(pid text, tok text, f jsonb)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if coalesce(tok, '') = '' then return jsonb_build_object('error', 'forbidden'); end if;
  if exists (select 1 from attendees where potluck_id = pid and lower(name) = lower(f->>'name')
             and token <> tok) then
    return jsonb_build_object('error', 'name_taken');
  end if;
  update attendees set name = f->>'name', unit = f->>'unit',
         party_size = bp_int(f->>'party_size', 1, 12, 1), needs = bp_diet(f->'needs'),
         needs_private = coalesce((f->>'needs_private')::boolean, false)
  where potluck_id = pid and token = tok;
  if not found then return jsonb_build_object('error', 'forbidden'); end if;
  return jsonb_build_object('ok', true);
end $$;


create or replace function public.bp_leave(pid text, tok text)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  if coalesce(tok, '') = '' then return jsonb_build_object('error', 'forbidden'); end if;
  delete from attendees where potluck_id = pid and token = tok;
  if not found then return jsonb_build_object('error', 'forbidden'); end if;
  return jsonb_build_object('ok', true);
end $$;


-- Host removes a guest (and their dishes). The host's own entry can't be removed this way.
create or replace function public.bp_remove_attendee(pid text, adm text, aid bigint)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform 1 from potlucks where id = pid;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if coalesce(adm, '') = '' or not exists (
       select 1 from potlucks where id = pid and admin_token = adm) then
    return jsonb_build_object('error', 'forbidden');
  end if;
  delete from attendees where id = aid and potluck_id = pid and not is_host;
  if not found then return jsonb_build_object('error', 'gone'); end if;
  return jsonb_build_object('ok', true);
end $$;


-- Locks the potluck row so two neighbors can't both take the last spot.
create or replace function public.bp_add_dish(pid text, tok text, d jsonb)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
declare
  me_id  bigint;
  lim    int;
  taken  int;
  new_id bigint;
  cat    text := d->>'category';
begin
  if cat is null or cat not in ('main','side','dessert','drink','supplies') then
    return jsonb_build_object('error', 'bad_category');
  end if;
  select bp_int(bp_slots(slots)->>cat, 0, 30, 0) into lim
  from potlucks where id = pid for update;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if coalesce(tok, '') <> '' then
    select id into me_id from attendees where potluck_id = pid and token = tok;
  end if;
  if me_id is null then return jsonb_build_object('error', 'forbidden'); end if;
  if (select count(*) from dishes where attendee_id = me_id) >= 3 then
    return jsonb_build_object('error', 'dish_limit', 'limit', 3);
  end if;
  select count(*) into taken from dishes where potluck_id = pid and category = cat;
  if taken >= lim then return jsonb_build_object('error', 'full', 'limit', lim); end if;
  insert into dishes (potluck_id, attendee_id, name, category, diet, contains, serves)
  values (pid, me_id, d->>'name', cat, bp_diet(d->'diet'), d->>'contains',
          bp_int(d->>'serves', 1, 200, null))
  returning id into new_id;
  return jsonb_build_object('id', new_id);
end $$;


create or replace function public.bp_delete_dish(pid text, did bigint, tok text, adm text)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
declare
  owner_id bigint;
  allowed  boolean;
begin
  select attendee_id into owner_id from dishes where id = did and potluck_id = pid;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  allowed := (coalesce(adm, '') <> '' and exists (
                 select 1 from potlucks where id = pid and admin_token = adm))
          or (coalesce(tok, '') <> '' and exists (
                 select 1 from attendees where id = owner_id and token = tok));
  if not allowed then return jsonb_build_object('error', 'forbidden'); end if;
  delete from dishes where id = did;
  return jsonb_build_object('ok', true);
end $$;


create or replace function public.bp_update_potluck(pid text, adm text, f jsonb)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform 1 from potlucks where id = pid;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if coalesce(adm, '') = '' or not exists (
       select 1 from potlucks where id = pid and admin_token = adm) then
    return jsonb_build_object('error', 'forbidden');
  end if;
  update potlucks set
    title       = case when f ? 'title'       then f->>'title'       else title end,
    date        = case when f ? 'date'        then f->>'date'        else date end,
    time        = case when f ? 'time'        then f->>'time'        else time end,
    location    = case when f ? 'location'    then f->>'location'    else location end,
    description = case when f ? 'description' then f->>'description' else description end,
    slots       = case when f ? 'slots'       then bp_slots(f->'slots') else slots end
  where id = pid;
  return jsonb_build_object('ok', true);
end $$;


-- Counts one hit for a key; false when the key already has `lim` hits in the last `secs` seconds.
create or replace function public.bp_rate(k text, lim int, secs int)
returns boolean language plpgsql security definer set search_path = public, pg_temp as $$
declare n int;
begin
  perform pg_advisory_xact_lock(hashtext(k));
  delete from rate_hits where key = k and at < now() - make_interval(secs => secs);
  select count(*) into n from rate_hits where key = k;
  if n >= lim then return false; end if;
  insert into rate_hits (key) values (k);
  -- keep the table small
  if random() < 0.01 then delete from rate_hits where at < now() - interval '1 day'; end if;
  return true;
end $$;


-- Host deletes the whole potluck (guests and dishes go with it).
create or replace function public.bp_delete_potluck(pid text, adm text)
returns jsonb language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform 1 from potlucks where id = pid;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if coalesce(adm, '') = '' or not exists (
       select 1 from potlucks where id = pid and admin_token = adm) then
    return jsonb_build_object('error', 'forbidden');
  end if;
  delete from potlucks where id = pid;
  return jsonb_build_object('ok', true);
end $$;


-- Helpers are internal only.
revoke all on function public.bp_diet(jsonb), public.bp_int(text, int, int, int),
  public.bp_slots(jsonb) from public, anon, authenticated;

-- Only the app's API roles may call the API functions.
revoke all on function
  public.bp_create_potluck(jsonb, jsonb), public.bp_view(text, text, text),
  public.bp_join(text, jsonb), public.bp_update_me(text, text, jsonb),
  public.bp_leave(text, text), public.bp_remove_attendee(text, text, bigint),
  public.bp_add_dish(text, text, jsonb), public.bp_delete_dish(text, bigint, text, text),
  public.bp_update_potluck(text, text, jsonb), public.bp_rate(text, int, int),
  public.bp_delete_potluck(text, text)
from public, authenticated;
grant execute on function
  public.bp_create_potluck(jsonb, jsonb), public.bp_view(text, text, text),
  public.bp_join(text, jsonb), public.bp_update_me(text, text, jsonb),
  public.bp_leave(text, text), public.bp_remove_attendee(text, text, bigint),
  public.bp_add_dish(text, text, jsonb), public.bp_delete_dish(text, bigint, text, text),
  public.bp_update_potluck(text, text, jsonb), public.bp_rate(text, int, int),
  public.bp_delete_potluck(text, text)
to anon, service_role;
