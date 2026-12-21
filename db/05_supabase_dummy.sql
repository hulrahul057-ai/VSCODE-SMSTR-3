-- Data dummy untuk skema latihan pada Supabase
-- Jalankan setelah db/supabase_schema.sql sebagai pemilik proyek.

insert into latihan.poli (kode_poli, nama_poli, kuota_harian)
values
  ('UMU', 'Poli Umum', 40),
  ('GIG', 'Poli Gigi & Mulut', 15),
  ('KIA', 'Poli Kesehatan Ibu & Anak', 20),
  ('LAN', 'Poli Lansia', 20),
  ('GZI', 'Poli Gizi', 10)
on conflict (kode_poli) do update
set nama_poli = excluded.nama_poli,
    kuota_harian = excluded.kuota_harian;

insert into latihan.tenaga_kesehatan
  (id_nakes, nama, profesi, kode_poli, no_str, kode_dokter)
values
  (1, 'dr. Budi Santoso (DATA DUMMY)', 'Dokter', 'UMU', 'STR-DUMMY-001', 'DR-UMU-001'),
  (2, 'drg. Siti Aminah (DATA DUMMY)', 'Dokter Gigi', 'GIG', 'STR-DUMMY-002', 'DR-GIG-001'),
  (3, 'dr. Rina Wijaya (DATA DUMMY)', 'Dokter', 'KIA', 'STR-DUMMY-003', 'DR-KIA-001'),
  (4, 'Ns. Ahmad Fauzi, S.Kep. (DATA DUMMY)', 'Perawat', 'LAN', 'STR-DUMMY-004', null),
  (5, 'Dewi Lestari, S.Gz. (DATA DUMMY)', 'Nutrisionis', 'GZI', 'STR-DUMMY-005', null)
on conflict (id_nakes) do update
set nama = excluded.nama,
    profesi = excluded.profesi,
    kode_poli = excluded.kode_poli,
    no_str = excluded.no_str,
    kode_dokter = excluded.kode_dokter;

insert into latihan.pasien
  (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, no_bpjs, alamat)
values
  ('RM0000001', '9999010101850001', 'Ahmad Hidayat (DATA DUMMY)', '1985-01-01', 'LAKI-LAKI', 'BPJS', '9999000100001', 'Jl. Melati Dummy No. 1, Gresik'),
  ('RM0000002', '9999021505920002', 'Siti Nurhaliza (DATA DUMMY)', '1992-05-15', 'PEREMPUAN', 'BPJS', '9999000100002', 'Jl. Mawar Dummy No. 12, Gresik'),
  ('RM0000003', '9999032008600003', 'Slamet Riyadi (DATA DUMMY)', '1960-08-20', 'LAKI-LAKI', 'BPJS', '9999000100003', 'Jl. Kenanga Dummy No. 5, Gresik'),
  ('RM0000004', '9999041011180004', 'Aisyah Putri (DATA DUMMY)', '2018-11-10', 'PEREMPUAN', 'BPJS', '9999000100004', 'Jl. Anggrek Dummy No. 8, Gresik'),
  ('RM0000005', '9999061209950006', 'Nadia Safitri (DATA DUMMY)', '1995-09-12', 'PEREMPUAN', 'UMUM', null, 'Jl. Flamboyan Dummy No. 22, Gresik')
on conflict (no_rm) do update
set nik = excluded.nik,
    nama = excluded.nama,
    tanggal_lahir = excluded.tanggal_lahir,
    jenis_kelamin = excluded.jenis_kelamin,
    cara_bayar = excluded.cara_bayar,
    no_bpjs = excluded.no_bpjs,
    alamat = excluded.alamat;

insert into latihan.obat
  (kode_obat, nama_obat, kekuatan, satuan, stok, harga_satuan)
values
  ('OBT-001', 'Paracetamol 500 mg (DATA DUMMY)', '500 mg', 'Tablet', 500, 500),
  ('OBT-002', 'Amoxicillin 500 mg (DATA DUMMY)', '500 mg', 'Kapsul', 300, 1200),
  ('OBT-003', 'Amlodipine 5 mg (DATA DUMMY)', '5 mg', 'Tablet', 400, 1000),
  ('OBT-004', 'Metformin 500 mg (DATA DUMMY)', '500 mg', 'Tablet', 450, 800),
  ('OBT-005', 'Antasida Doen (DATA DUMMY)', '10 ml', 'Tablet Kunyah', 350, 600)
on conflict (kode_obat) do update
set nama_obat = excluded.nama_obat,
    kekuatan = excluded.kekuatan,
    satuan = excluded.satuan,
    stok = excluded.stok,
    harga_satuan = excluded.harga_satuan;

insert into latihan.kunjungan_demo
  (no_rm, nama_pasien, poli, tgl_kunjungan, nomor_antrean, status, pasien_id,
   kode_poli, keluhan, doctor_name, id_nakes)
select
  p.no_rm,
  p.nama,
  pol.nama_poli,
  '2026-10-05'::date,
  coalesce((
    select max(existing.nomor_antrean) + 1
    from latihan.kunjungan_demo existing
    where existing.tgl_kunjungan = '2026-10-05'::date
      and existing.kode_poli = pol.kode_poli
  ), 1),
  'finished',
  p.id,
  pol.kode_poli,
  'Demam, batuk, dan nyeri tenggorokan (DATA DUMMY)',
  n.nama,
  n.id_nakes
from latihan.pasien p
cross join (select * from latihan.poli where kode_poli = 'UMU') pol
cross join (select * from latihan.tenaga_kesehatan where id_nakes = 1) n
where p.no_rm = 'RM0000001'
  and not exists (
    select 1
    from latihan.kunjungan_demo existing
    where existing.no_rm = p.no_rm
      and existing.tgl_kunjungan = '2026-10-05'::date
  );

insert into latihan.resep (nomor_resep, kunjungan_id, tanggal, status)
select 'RSP-DUMMY-00001', k.id_kunjungan, '2026-10-05'::date, 'dikirim'
from latihan.kunjungan_demo k
where k.no_rm = 'RM0000001'
  and k.tgl_kunjungan = '2026-10-05'::date
order by k.id_kunjungan
limit 1
on conflict (nomor_resep) do update
set kunjungan_id = excluded.kunjungan_id,
    tanggal = excluded.tanggal,
    status = excluded.status;

insert into latihan.detail_resep (resep_id, kode_obat, jumlah, aturan_pakai)
select r.id, 'OBT-001', 10, '3 x 1 tablet sesudah makan'
from latihan.resep r
where r.nomor_resep = 'RSP-DUMMY-00001'
  and not exists (
    select 1
    from latihan.detail_resep existing
    where existing.resep_id = r.id
      and existing.kode_obat = 'OBT-001'
  );

insert into latihan.tagihan
  (resep_id, jumlah_tagihan, jumlah_bayar, status)
select r.id, d.jumlah * o.harga_satuan, 0, 'belum_bayar'
from latihan.resep r
join latihan.detail_resep d on d.resep_id = r.id
join latihan.obat o on o.kode_obat = d.kode_obat
where r.nomor_resep = 'RSP-DUMMY-00001'
on conflict (resep_id) do update
set jumlah_tagihan = excluded.jumlah_tagihan,
    status = case when latihan.tagihan.status = 'lunas' then 'lunas' else 'belum_bayar' end;
