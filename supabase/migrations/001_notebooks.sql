begin;
create table public.lecture_notebooks (
 owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
 run_id uuid not null,
 snapshot jsonb not null check (jsonb_typeof(snapshot)='object'),
 version bigint not null default 1,
 primary key(owner_id,run_id)
);
alter table public.lecture_notebooks enable row level security;
revoke all on public.lecture_notebooks from anon, authenticated;
grant select,insert,update on public.lecture_notebooks to authenticated;
create policy own_notebooks on public.lecture_notebooks for all to authenticated
 using ((select auth.uid())=owner_id) with check ((select auth.uid())=owner_id);
commit;
