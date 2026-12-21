alter table latihan.lab_test_catalog
  add column if not exists kategori text not null default 'Umum',
  add column if not exists loinc_verified_at timestamptz;
