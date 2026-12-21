-- Terapkan melalui Supabase SQL Editor sebagai pemilik proyek.
-- Menambahkan status alergi dan riwayat penyakit pasien secara aditif.

alter table latihan.pasien
  add column if not exists allergy_type text not null default 'unknown',
  add column if not exists allergy_details text not null default '',
  add column if not exists disease_history_status text not null default 'unknown',
  add column if not exists disease_history_name text not null default '',
  add column if not exists disease_history_details text not null default '';

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'latihan.pasien'::regclass
      and conname = 'pasien_allergy_type_check'
  ) then
    alter table latihan.pasien
      add constraint pasien_allergy_type_check
      check (allergy_type in ('drug', 'food', 'other', 'none', 'unknown'));
  end if;
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'latihan.pasien'::regclass
      and conname = 'pasien_allergy_details_check'
  ) then
    alter table latihan.pasien
      add constraint pasien_allergy_details_check
      check (
        (allergy_type in ('drug', 'food', 'other') and btrim(allergy_details) <> '')
        or (allergy_type in ('none', 'unknown') and btrim(allergy_details) = '')
      );
  end if;
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'latihan.pasien'::regclass
      and conname = 'pasien_disease_history_status_check'
  ) then
    alter table latihan.pasien
      add constraint pasien_disease_history_status_check
      check (disease_history_status in ('yes', 'no', 'unknown'));
  end if;
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'latihan.pasien'::regclass
      and conname = 'pasien_disease_history_details_check'
  ) then
    alter table latihan.pasien
      add constraint pasien_disease_history_details_check
      check (
        (disease_history_status = 'yes'
          and btrim(disease_history_name) <> ''
          and btrim(disease_history_details) <> '')
        or (disease_history_status in ('no', 'unknown')
          and btrim(disease_history_name) = ''
          and btrim(disease_history_details) = '')
      );
  end if;
end;
$$;
