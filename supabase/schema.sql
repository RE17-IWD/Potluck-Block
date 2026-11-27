-- Potluck Block: Supabase / Postgres schema
-- ------------------------------------------------------------------
-- Security model:
--   * All three tables have Row Level Security ON with NO policies, and
--     table privileges are revoked from the public API roles. Nobody can
--     read or write tables directly through the Supabase REST API.
--   * The app server calls ONLY the bp_* functions below (SECURITY DEFINER).
--     Each function checks the caller's random token itself, so secret
--     tokens are never returned and dietary needs are never paired with names.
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

alter table public.potlucks  enable row level security;
alter table public.attendees enable row level security;
alter table public.dishes    enable row level security;
revoke all on table public.potlucks, public.attendees, public.dishes from anon, authenticated;


-- Create a potluck and its host (as the first attendee) in one transaction.
create or replace function public.bp_create_potluck(p jsonb, host jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
begin
  insert into potlucks (id, title, date, time, location, description, host_name, admin_token, slots)
  values (p->>'id', p->>'title', p->>'date', p->>'time', p->>'location', p->>'description',
          p->>'host_name', p->>'admin_token', p->'slots');
  insert into attendees (potluck_id, name, unit, party_size, needs, token)
  values (p->>'id', host->>'name', host->>'unit', coalesce((host->>'party_size')::int, 1),
          coalesce(host->'needs', '[]'::jsonb), host->>'token');
  return jsonb_build_object('ok', true);
end $$;


-- Everything the page needs, minus secrets. Returns null if the potluck doesn't exist.
create or replace function public.bp_view(pid text, tok text, adm text)
returns jsonb language plpgsql stable security definer set search_path = public as $$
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
        'host_name', pl.host_name, 'slots', pl.slots,
        'created_at', extract(epoch from pl.created_at)),
    'is_admin', (coalesce(adm, '') <> '' and adm = pl.admin_token),
    'me', case when me.id is null then null else jsonb_build_object(
        'id', me.id, 'name', me.name, 'unit', me.unit,
        'party_size', me.party_size, 'needs', me.needs) end,
    'attendees', coalesce((
        select jsonb_agg(jsonb_build_object('id', a.id, 'name', a.name, 'unit', a.unit,
                                            'party_size', a.party_size) order by a.id)
        from attendees a where a.potluck_id = pid), '[]'::jsonb),
    -- anonymous: sorted by needs, no names or ids
    'needs', coalesce((
        select jsonb_agg(jsonb_build_object('party_size', a.party_size, 'needs', a.needs)
                         order by a.needs::text, a.party_size)
        from attendees a where a.potluck_id = pid and a.needs <> '[]'::jsonb), '[]'::jsonb),
    'dishes', coalesce((
        select jsonb_agg(jsonb_build_object('id', d.id, 'attendee_id', d.attendee_id,
                                            'name', d.name, 'category', d.category,
                                            'diet', d.diet, 'contains', d.contains,
                                            'serves', d.serves) order by d.id)
        from dishes d where d.potluck_id = pid), '[]'::jsonb)
  );
end $$;


create or replace function public.bp_join(pid text, att jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare new_id bigint;
begin
  perform 1 from potlucks where id = pid;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  insert into attendees (potluck_id, name, unit, party_size, needs, token)
  values (pid, att->>'name', att->>'unit', coalesce((att->>'party_size')::int, 1),
          coalesce(att->'needs', '[]'::jsonb), att->>'token')
  returning id into new_id;
  return jsonb_build_object('id', new_id);
end $$;


create or replace function public.bp_update_me(pid text, tok text, f jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
begin
  if coalesce(tok, '') = '' then return jsonb_build_object('error', 'forbidden'); end if;
  update attendees set name = f->>'name', unit = f->>'unit',
         party_size = (f->>'party_size')::int, needs = f->'needs'
  where potluck_id = pid and token = tok;
  if not found then return jsonb_build_object('error', 'forbidden'); end if;
  return jsonb_build_object('ok', true);
end $$;


create or replace function public.bp_leave(pid text, tok text)
returns jsonb language plpgsql security definer set search_path = public as $$
begin
  if coalesce(tok, '') = '' then return jsonb_build_object('error', 'forbidden'); end if;
  delete from attendees where potluck_id = pid and token = tok;
  if not found then return jsonb_build_object('error', 'forbidden'); end if;
  return jsonb_build_object('ok', true);
end $$;


-- Locks the potluck row so two neighbors can't both take the last spot.
create or replace function public.bp_add_dish(pid text, tok text, d jsonb)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  me_id  bigint;
  lim    int;
  taken  int;
  new_id bigint;
begin
  select coalesce((slots->>(d->>'category'))::int, 0) into lim
  from potlucks where id = pid for update;
  if not found then return jsonb_build_object('error', 'not_found'); end if;
  if coalesce(tok, '') <> '' then
    select id into me_id from attendees where potluck_id = pid and token = tok;
  end if;
  if me_id is null then return jsonb_build_object('error', 'forbidden'); end if;
  select count(*) into taken from dishes where potluck_id = pid and category = d->>'category';
  if taken >= lim then return jsonb_build_object('error', 'full', 'limit', lim); end if;
  insert into dishes (potluck_id, attendee_id, name, category, diet, contains, serves)
  values (pid, me_id, d->>'name', d->>'category', coalesce(d->'diet', '[]'::jsonb),
          d->>'contains', (d->>'serves')::int)
  returning id into new_id;
  return jsonb_build_object('id', new_id);
end $$;


create or replace function public.bp_delete_dish(pid text, did bigint, tok text, adm text)
returns jsonb language plpgsql security definer set search_path = public as $$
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
returns jsonb language plpgsql security definer set search_path = public as $$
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
    slots       = case when f ? 'slots'       then f->'slots'        else slots end
  where id = pid;
  return jsonb_build_object('ok', true);
end $$;


-- Only the app's API roles may call these functions.
revoke all on function
  public.bp_create_potluck(jsonb, jsonb), public.bp_view(text, text, text),
  public.bp_join(text, jsonb), public.bp_update_me(text, text, jsonb),
  public.bp_leave(text, text), public.bp_add_dish(text, text, jsonb),
  public.bp_delete_dish(text, bigint, text, text), public.bp_update_potluck(text, text, jsonb)
from public;
grant execute on function
  public.bp_create_potluck(jsonb, jsonb), public.bp_view(text, text, text),
  public.bp_join(text, jsonb), public.bp_update_me(text, text, jsonb),
  public.bp_leave(text, text), public.bp_add_dish(text, text, jsonb),
  public.bp_delete_dish(text, bigint, text, text), public.bp_update_potluck(text, text, jsonb)
to anon, authenticated, service_role;
