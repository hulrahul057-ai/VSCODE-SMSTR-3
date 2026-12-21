-- Terapkan melalui Supabase SQL Editor sebagai pemilik proyek.
-- Menghapus batasan satu slot per hari dan memberi Admin akses mengelola jadwal.

alter table latihan.jadwal_praktik
  drop constraint if exists uq_jadwal_nakes_hari;

grant usage on schema latihan to authenticated;
grant select on latihan.poli, latihan.tenaga_kesehatan, latihan.jadwal_praktik
  to authenticated;
grant insert, update, delete on latihan.jadwal_praktik to authenticated;
grant usage, select on all sequences in schema latihan to authenticated;

alter table latihan.jadwal_praktik enable row level security;

drop policy if exists jadwal_read_authenticated on latihan.jadwal_praktik;
create policy jadwal_read_authenticated on latihan.jadwal_praktik
  for select to authenticated using (true);

drop policy if exists jadwal_admin_manage on latihan.jadwal_praktik;
create policy jadwal_admin_manage on latihan.jadwal_praktik
  for all to authenticated
  using ((auth.jwt() -> 'app_metadata' ->> 'role') = 'admin')
  with check ((auth.jwt() -> 'app_metadata' ->> 'role') = 'admin');
