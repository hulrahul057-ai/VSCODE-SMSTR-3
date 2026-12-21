-- Terapkan melalui Supabase SQL Editor sebagai pemilik proyek.
-- Menampilkan kunjungan pada dashboard sesuai tahap dan role petugas.

grant usage on schema latihan to authenticated;
grant select on latihan.pasien, latihan.poli to authenticated;
grant select, insert, update on latihan.kunjungan to authenticated;
grant select, insert on latihan.kunjungan_demo to authenticated;
grant update (status) on latihan.kunjungan_demo to authenticated;
grant execute on function latihan.visit_has_prescription(bigint) to authenticated;
grant execute on function latihan.visit_has_invoice(bigint) to authenticated;
grant execute on function latihan.patient_has_prescription(bigint) to authenticated;
grant execute on function latihan.patient_has_invoice(bigint) to authenticated;

alter table latihan.pasien enable row level security;
alter table latihan.kunjungan_demo enable row level security;

drop policy if exists pasien_staff_read on latihan.pasien;
create policy pasien_staff_read on latihan.pasien
  for select to authenticated
  using ((auth.jwt() -> 'app_metadata' ->> 'role') in (
    'clinic_staff', 'nutritionist', 'nurse', 'medical_records'
  ));

drop policy if exists pasien_doctor_read_assigned on latihan.pasien;
create policy pasien_doctor_read_assigned on latihan.pasien
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'doctor'
    and exists (
      select 1
      from latihan.kunjungan_demo k
      where k.pasien_id = pasien.id
        and k.doctor_name = (auth.jwt() -> 'app_metadata' ->> 'doctor_name')
    )
  );

drop policy if exists pasien_pharmacist_read_prescribed on latihan.pasien;
create policy pasien_pharmacist_read_prescribed on latihan.pasien
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'pharmacist'
    and latihan.patient_has_prescription(pasien.id)
  );

drop policy if exists pasien_billing_read_invoiced on latihan.pasien;
create policy pasien_billing_read_invoiced on latihan.pasien
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'billing'
    and latihan.patient_has_invoice(pasien.id)
  );

drop policy if exists kunjungan_demo_staff_read on latihan.kunjungan_demo;
create policy kunjungan_demo_staff_read on latihan.kunjungan_demo
  for select to authenticated
  using ((auth.jwt() -> 'app_metadata' ->> 'role') in (
    'clinic_staff', 'nutritionist', 'nurse', 'medical_records'
  ));

drop policy if exists kunjungan_demo_staff_insert on latihan.kunjungan_demo;
create policy kunjungan_demo_staff_insert on latihan.kunjungan_demo
  for insert to authenticated
  with check ((auth.jwt() -> 'app_metadata' ->> 'role') in (
    'clinic_staff', 'nutritionist'
  ));

drop policy if exists kunjungan_demo_doctor_read on latihan.kunjungan_demo;
create policy kunjungan_demo_doctor_read on latihan.kunjungan_demo
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'doctor'
    and doctor_name = (auth.jwt() -> 'app_metadata' ->> 'doctor_name')
  );

drop policy if exists kunjungan_demo_pharmacist_read_prescribed on latihan.kunjungan_demo;
create policy kunjungan_demo_pharmacist_read_prescribed on latihan.kunjungan_demo
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'pharmacist'
    and latihan.visit_has_prescription(kunjungan_demo.id_kunjungan)
  );

drop policy if exists kunjungan_demo_billing_read_invoiced on latihan.kunjungan_demo;
create policy kunjungan_demo_billing_read_invoiced on latihan.kunjungan_demo
  for select to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') = 'billing'
    and latihan.visit_has_invoice(kunjungan_demo.id_kunjungan)
  );

drop policy if exists kunjungan_demo_assigned_update on latihan.kunjungan_demo;
create policy kunjungan_demo_assigned_update on latihan.kunjungan_demo
  for update to authenticated
  using (
    (auth.jwt() -> 'app_metadata' ->> 'role') in ('clinic_staff', 'nutritionist', 'nurse')
    or (
      (auth.jwt() -> 'app_metadata' ->> 'role') = 'doctor'
      and doctor_name = (auth.jwt() -> 'app_metadata' ->> 'doctor_name')
    )
  )
  with check (
    (auth.jwt() -> 'app_metadata' ->> 'role') in ('clinic_staff', 'nutritionist', 'nurse')
    or (
      (auth.jwt() -> 'app_metadata' ->> 'role') = 'doctor'
      and doctor_name = (auth.jwt() -> 'app_metadata' ->> 'doctor_name')
    )
  );
