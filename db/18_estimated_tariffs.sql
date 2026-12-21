-- Perkiraan tarif awal untuk demo. Nilai ini bukan tarif resmi klinik atau BPJS
-- dan dapat diganti oleh Admin.

update latihan.lab_test_catalog
set tarif = 25000
where tarif is null;

insert into latihan.tarif_tindakan
  (kode_tindakan, nama_tindakan, tarif, aktif)
values
  ('89.31', 'Pemeriksaan gigi', 50000, true),
  ('96.54', 'Scaling dan polishing', 150000, true),
  ('23.2', 'Penambalan gigi', 250000, true),
  ('23.70', 'Perawatan saluran akar', 600000, true),
  ('23.01', 'Pencabutan gigi sulung', 100000, true),
  ('23.09', 'Pencabutan gigi lainnya', 150000, true),
  ('23.19', 'Pencabutan gigi secara bedah', 400000, true),
  ('UMU-KONSUL', 'Konsultasi dokter umum', 75000, true),
  ('KIA-KONSUL', 'Konsultasi pelayanan KIA', 75000, true),
  ('GZI-KONSUL', 'Konsultasi pelayanan gizi', 75000, true)
on conflict (kode_tindakan) do update
set nama_tindakan = excluded.nama_tindakan,
    aktif = excluded.aktif,
    tarif = coalesce(latihan.tarif_tindakan.tarif, excluded.tarif);
