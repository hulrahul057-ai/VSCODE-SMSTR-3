-- Master LOINC awal yang dapat dipilih Admin dan Dokter.
-- Nama dan atribut disiapkan sebagai pilihan siap pakai; kode resmi tetap ditampilkan.

insert into latihan.lab_test_catalog
  (loinc_code, loinc_source, nama_pemeriksaan, kategori, loinc_verified_at,
   spesimen, metode, satuan, nilai_rujukan, tarif, aktif)
values
  ('718-7', 'https://loinc.org/718-7', 'Hemoglobin [Mass/volume] in Blood', 'Hematologi', now(), 'Darah utuh', 'Hematology analyzer', 'g/dL', '12.0-16.0 g/dL', 25000, true),
  ('789-8', 'https://loinc.org/789-8', 'Erythrocytes [#/volume] in Blood', 'Hematologi', now(), 'Darah utuh', 'Hematology analyzer', '10^6/uL', '4.0-5.5 10^6/uL', 25000, true),
  ('787-2', 'https://loinc.org/787-2', 'Leukocytes [#/volume] in Blood', 'Hematologi', now(), 'Darah utuh', 'Hematology analyzer', '10^3/uL', '4.0-11.0 10^3/uL', 25000, true),
  ('4544-3', 'https://loinc.org/4544-3', 'Hematocrit [Volume Fraction] of Blood', 'Hematologi', now(), 'Darah utuh', 'Hematology analyzer', '%', '36-46%', 25000, true),
  ('785-6', 'https://loinc.org/785-6', 'MCH [Entitic mass] by Automated count', 'Hematologi', now(), 'Darah utuh', 'Hematology analyzer', 'pg', '27-33 pg', 25000, true),
  ('2160-0', 'https://loinc.org/2160-0', 'Creatinine [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '0.7-1.3 mg/dL', 25000, true),
  ('2345-7', 'https://loinc.org/2345-7', 'Glucose [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '70-99 mg/dL', 25000, true),
  ('2093-3', 'https://loinc.org/2093-3', 'Cholesterol [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '<200 mg/dL', 25000, true),
  ('2571-8', 'https://loinc.org/2571-8', 'Triglyceride [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '<150 mg/dL', 25000, true),
  ('1920-8', 'https://loinc.org/1920-8', 'Aspartate aminotransferase [Enzymatic activity/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'U/L', '10-40 U/L', 25000, true),
  ('1742-6', 'https://loinc.org/1742-6', 'Alanine aminotransferase [Enzymatic activity/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'U/L', '7-56 U/L', 25000, true),
  ('1975-2', 'https://loinc.org/1975-2', 'Bilirubin.total [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '0.1-1.2 mg/dL', 25000, true),
  ('2951-2', 'https://loinc.org/2951-2', 'Sodium [Moles/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Ion-selective electrode', 'mmol/L', '135-145 mmol/L', 25000, true),
  ('2823-3', 'https://loinc.org/2823-3', 'Potassium [Moles/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Ion-selective electrode', 'mmol/L', '3.5-5.1 mmol/L', 25000, true),
  ('6298-0', 'https://loinc.org/6298-0', 'Calcium [Mass/volume] in Blood', 'Kimia Klinik', now(), 'Darah utuh', 'Ion-selective electrode', 'mg/dL', '8.5-10.5 mg/dL', 25000, true),
  ('94500-6', 'https://loinc.org/94500-6', 'SARS-CoV-2 RNA [Presence] in Respiratory specimen by NAA with probe detection', 'Mikrobiologi', now(), 'Respiratory specimen', 'NAA with probe detection', 'Qualitative', 'Negative', 25000, true),
  ('5778-6', 'https://loinc.org/5778-6', 'Color of Urine', 'Urinalisis', now(), 'Urine', 'Dipstick and microscopy', 'Qualitative', 'Negative', 25000, true),
  ('3094-0', 'https://loinc.org/3094-0', 'Urea nitrogen [Mass/volume] in Serum or Plasma', 'Kimia Klinik', now(), 'Serum', 'Spectrophotometry', 'mg/dL', '7-20 mg/dL', 25000, true)
on conflict (loinc_code) do update
set loinc_source=excluded.loinc_source,
    nama_pemeriksaan=excluded.nama_pemeriksaan,
    kategori=excluded.kategori,
    loinc_verified_at=coalesce(latihan.lab_test_catalog.loinc_verified_at, excluded.loinc_verified_at),
    spesimen=excluded.spesimen,
    metode=excluded.metode,
    satuan=excluded.satuan,
    nilai_rujukan=excluded.nilai_rujukan,
    tarif=coalesce(latihan.lab_test_catalog.tarif, excluded.tarif),
    aktif=excluded.aktif;
