-- OpenFlight shot history (src/openflight/cloud_shots.py and the history pages).
-- Applies to the golf_devices / golf_sessions / golf_shots tables already in the
-- "Personal (Golf Sim, FNS)" project. Touches golf_* only: the project's fns_*
-- and klause_* tables belong to other apps.
--
-- Writers: one device per launch monitor, identified by the x-openflight-device-token
--   header (golf_request_device(): only the token's SHA-256 is stored).
-- Readers: viewer tokens (x-openflight-viewer-token), read-only, one per page or
--   person, also stored as SHA-256 only. Nobody else reads or writes anything.

alter table public.golf_shots
  add column if not exists source text,
  add column if not exists launch_source text;

do $$ begin
  alter table public.golf_shots
    add constraint golf_shots_source check (source is null or source in ('measured', 'simulated'));
exception when duplicate_object then null; end $$;

comment on column public.golf_shots.source is 'measured (a real swing) or simulated (the kiosk test button); uploads skip simulated.';
comment on column public.golf_shots.launch_source is 'Where the launch angles came from: radar, estimated, camera...';

-- The history pages list a device's shots newest first.
create index if not exists golf_shots_device_shot_at on public.golf_shots (device_id, shot_at desc);

create table if not exists public.golf_viewers (
  id uuid primary key default gen_random_uuid(),
  device_id uuid not null references public.golf_devices (id) on delete cascade,
  name text not null check (char_length(name) between 1 and 80),
  token_sha256 text not null unique check (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now()
);
comment on table public.golf_viewers is 'Read-only access to one device''s shots (history artifact, web app). Token SHA-256 only.';
create index if not exists golf_viewers_device on public.golf_viewers (device_id);
alter table public.golf_viewers enable row level security;
revoke all on public.golf_viewers from anon, authenticated;

create or replace function public.golf_request_viewer_devices()
returns setof uuid
language sql
stable
security definer
set search_path = ''
as $$
  with req as (
    select nullif(current_setting('request.headers', true), '')::json
             ->> 'x-openflight-viewer-token' as token
  )
  select v.device_id
  from req
  join public.golf_viewers v
    on v.token_sha256 = encode(sha256(convert_to(req.token, 'UTF8')), 'hex')
  where length(req.token) >= 32
$$;

-- Policies: the request's device (or viewer devices) is worked out once per
-- statement ("(select ...)"), not once per row.
drop policy if exists golf_sessions_device_select on public.golf_sessions;
drop policy if exists golf_sessions_device_insert on public.golf_sessions;
drop policy if exists golf_sessions_device_update on public.golf_sessions;
drop policy if exists golf_shots_device_select on public.golf_shots;
drop policy if exists golf_shots_device_insert on public.golf_shots;
drop policy if exists golf_shots_device_update on public.golf_shots;

create policy golf_sessions_read on public.golf_sessions for select to anon
  using (device_id = (select public.golf_request_device())
         or device_id in (select public.golf_request_viewer_devices()));
create policy golf_sessions_device_insert on public.golf_sessions for insert to anon
  with check (device_id = (select public.golf_request_device()));
create policy golf_sessions_device_update on public.golf_sessions for update to anon
  using (device_id = (select public.golf_request_device()))
  with check (device_id = (select public.golf_request_device()));

create policy golf_shots_read on public.golf_shots for select to anon
  using (device_id = (select public.golf_request_device())
         or device_id in (select public.golf_request_viewer_devices()));
create policy golf_shots_device_insert on public.golf_shots for insert to anon
  with check (
    device_id = (select public.golf_request_device())
    and exists (select 1 from public.golf_sessions s where s.id = session_id and s.device_id = golf_shots.device_id)
  );
create policy golf_shots_device_update on public.golf_shots for update to anon
  using (device_id = (select public.golf_request_device()))
  with check (device_id = (select public.golf_request_device()));

-- Only what the policies allow: no delete, truncate (which skips row security),
-- references or triggers for the API roles; signed-in users of other apps get nothing.
revoke delete, truncate, references, trigger on public.golf_sessions, public.golf_shots from anon;
revoke all on public.golf_sessions, public.golf_shots from authenticated;

-- Applied as a second migration (golf_private_functions): the token lookups the
-- policies use are not an API, so they live outside the exposed public schema
-- (no /rest/v1/rpc/...), callable only by the anon role the policies run as.
-- Policies refer to functions by id, so they keep working.
create schema if not exists golf_private;
revoke all on schema golf_private from public;
grant usage on schema golf_private to anon;
alter function public.golf_request_device() set schema golf_private;
alter function public.golf_request_viewer_devices() set schema golf_private;
revoke execute on function golf_private.golf_request_device() from public, authenticated;
revoke execute on function golf_private.golf_request_viewer_devices() from public, authenticated;
grant execute on function golf_private.golf_request_device() to anon;
grant execute on function golf_private.golf_request_viewer_devices() to anon;
