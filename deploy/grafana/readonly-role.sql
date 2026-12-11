-- A login for Grafana that can read who is running what, and nothing else.
-- Run once in Supabase -> SQL Editor, after replacing the password. Safe to run
-- again: it updates the password and re-applies the grants.
--
-- Every table here has row-level security switched on (the API does that on
-- boot so the Data API cannot reach them), so each one also needs a policy
-- that lets this login read its rows. Column grants keep it to the columns the
-- dashboard shows: no connector settings, no credentials, no forecast output.

do $$
begin
  if not exists (select from pg_roles where rolname = 'grafana_reader') then
    create role grafana_reader login;
  end if;
end
$$;

alter role grafana_reader with login password 'REPLACE-WITH-A-LONG-RANDOM-PASSWORD' connection limit 3;
alter role grafana_reader set default_transaction_read_only = on;
alter role grafana_reader set statement_timeout = '15s';

grant usage on schema public to grafana_reader;

grant select (id, name, status, stage, progress, dataset_id, workspace_id, created_by_user_id,
              plan_trigger, attempt, created_at, started_at, heartbeat_at, completed_at,
              error_message)
  on public.forecast_runs to grafana_reader;
grant select (id, name) on public.datasets to grafana_reader;
grant select (id, name) on public.workspaces to grafana_reader;
grant select (id, email, name, role, status, last_seen_at) on public.app_users to grafana_reader;
grant select (id, connector_id, dataset_id, workspace_id, created_by_user_id, running_since,
              last_success_at, consecutive_failures)
  on public.connector_syncs to grafana_reader;
grant select (id, name) on public.connectors to grafana_reader;

drop policy if exists grafana_reader_read on public.forecast_runs;
create policy grafana_reader_read on public.forecast_runs for select to grafana_reader using (true);
drop policy if exists grafana_reader_read on public.datasets;
create policy grafana_reader_read on public.datasets for select to grafana_reader using (true);
drop policy if exists grafana_reader_read on public.workspaces;
create policy grafana_reader_read on public.workspaces for select to grafana_reader using (true);
drop policy if exists grafana_reader_read on public.app_users;
create policy grafana_reader_read on public.app_users for select to grafana_reader using (true);
drop policy if exists grafana_reader_read on public.connector_syncs;
create policy grafana_reader_read on public.connector_syncs for select to grafana_reader using (true);
drop policy if exists grafana_reader_read on public.connectors;
create policy grafana_reader_read on public.connectors for select to grafana_reader using (true);
