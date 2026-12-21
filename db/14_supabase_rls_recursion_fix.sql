-- Break RLS policy cycles between visits and lab/billing records.
create or replace function latihan.visit_has_lab_order(p_visit_id bigint)
returns boolean
language sql
stable
security definer
set search_path = latihan, pg_temp
as $$
  select coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'lab_technician'
    and exists (
      select 1
      from latihan.lab_orders lo
      where lo.kunjungan_id = p_visit_id
    );
$$;

create or replace function latihan.visit_has_pending_lab_order(p_visit_id bigint)
returns boolean
language sql
stable
security definer
set search_path = latihan, pg_temp
as $$
  select coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'lab_technician'
    and exists (
      select 1
      from latihan.lab_orders lo
      where lo.kunjungan_id = p_visit_id
        and lo.status <> 'selesai'
    );
$$;

create or replace function latihan.visit_has_billing_invoice(p_visit_id bigint)
returns boolean
language sql
stable
security definer
set search_path = latihan, pg_temp
as $$
  select coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') = 'billing'
    and exists (
      select 1
      from latihan.billing_invoices bi
      where bi.kunjungan_id = p_visit_id
    );
$$;

revoke all on function latihan.visit_has_lab_order(bigint) from public;
revoke all on function latihan.visit_has_pending_lab_order(bigint) from public;
revoke all on function latihan.visit_has_billing_invoice(bigint) from public;
grant execute on function latihan.visit_has_lab_order(bigint) to authenticated;
grant execute on function latihan.visit_has_pending_lab_order(bigint) to authenticated;
grant execute on function latihan.visit_has_billing_invoice(bigint) to authenticated;

drop policy if exists kunjungan_demo_lab_technician_read
  on latihan.kunjungan_demo;
create policy kunjungan_demo_lab_technician_read
  on latihan.kunjungan_demo
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'lab_technician'
    and latihan.visit_has_lab_order(id_kunjungan)
  );

drop policy if exists kunjungan_demo_lab_technician_update
  on latihan.kunjungan_demo;
create policy kunjungan_demo_lab_technician_update
  on latihan.kunjungan_demo
  for update to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'lab_technician'
    and latihan.visit_has_lab_order(id_kunjungan)
  )
  with check (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'lab_technician'
    and status = 'waiting_doctor'
    and not latihan.visit_has_pending_lab_order(id_kunjungan)
  );

drop policy if exists kunjungan_demo_billing_invoice_read
  on latihan.kunjungan_demo;
create policy kunjungan_demo_billing_invoice_read
  on latihan.kunjungan_demo
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'billing'
    and latihan.visit_has_billing_invoice(id_kunjungan)
  );
