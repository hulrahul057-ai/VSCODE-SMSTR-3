-- Jalankan sebagai pemilik proyek setelah migrasi 08.
-- Perawat hanya dapat mencatat riwayat kesehatan melalui kunjungan tahap triase.

create or replace function latihan.record_patient_health_history(
  p_visit_id bigint,
  p_allergy_type text,
  p_allergy_details text,
  p_disease_history_status text,
  p_disease_history_name text,
  p_disease_history_details text
)
returns void
language plpgsql
security definer
set search_path = latihan, pg_temp
as $$
declare
  patient_id bigint;
begin
  if coalesce(
    nullif(current_setting('request.jwt.claims', true), '')::jsonb
      -> 'app_metadata' ->> 'role',
    ''
  ) <> 'nurse' then
    raise exception 'Hanya perawat yang dapat mencatat riwayat kesehatan pasien'
      using errcode = '42501';
  end if;

  if p_allergy_type is null
    or p_allergy_type not in ('drug', 'food', 'other', 'none', 'unknown') then
    raise exception 'Status alergi tidak valid' using errcode = '22023';
  end if;
  if p_allergy_type in ('drug', 'food', 'other')
    and btrim(coalesce(p_allergy_details, '')) = '' then
    raise exception 'Keterangan alergi wajib diisi' using errcode = '22023';
  end if;
  if p_allergy_type in ('none', 'unknown') then
    p_allergy_details := '';
  end if;

  if p_disease_history_status is null
    or p_disease_history_status not in ('yes', 'no', 'unknown') then
    raise exception 'Status riwayat penyakit tidak valid' using errcode = '22023';
  end if;
  if p_disease_history_status = 'yes' then
    if btrim(coalesce(p_disease_history_name, '')) = '' then
      raise exception 'Nama penyakit wajib diisi' using errcode = '22023';
    end if;
    if btrim(coalesce(p_disease_history_details, '')) = '' then
      raise exception 'Keterangan riwayat penyakit wajib diisi' using errcode = '22023';
    end if;
  else
    p_disease_history_name := '';
    p_disease_history_details := '';
  end if;

  select k.pasien_id into patient_id
  from latihan.kunjungan_demo k
  where k.id_kunjungan = p_visit_id
    and k.status = 'initial_exam'
  for update;
  if not found or patient_id is null then
    raise exception 'Kunjungan tidak sedang dalam tahap triase perawat'
      using errcode = '42501';
  end if;

  update latihan.pasien
  set allergy_type = p_allergy_type,
      allergy_details = p_allergy_details,
      disease_history_status = p_disease_history_status,
      disease_history_name = p_disease_history_name,
      disease_history_details = p_disease_history_details
  where id = patient_id;
  if not found then
    raise exception 'Pasien untuk kunjungan tidak ditemukan';
  end if;
end;
$$;

revoke all on function latihan.record_patient_health_history(
  bigint, text, text, text, text, text
) from public;
grant execute on function latihan.record_patient_health_history(
  bigint, text, text, text, text, text
) to authenticated;
