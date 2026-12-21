-- ============================================================================
-- PROYEK TERPADU SEMESTER 3: SiRaJa-RME (INTEROPERABEL SATUSEHAT)
-- Berkas : db/02_data_dummy.sql
-- Deskripsi: Dataset dummy terpadu lintas mata kuliah (SBD - RPL - IMK).
-- Catatan: Seluruh data bersifat sintetis (DATA DUMMY) sesuai konvensi panduan.
-- ============================================================================

BEGIN;

INSERT INTO poliklinik (kode_poli, nama_poli, id_fhir_location) VALUES
('UMU', 'Poli Umum', 'LOC-DUMMY-01'),
('GIG', 'Poli Gigi & Mulut', 'LOC-DUMMY-02'),
('KIA', 'Poli Kesehatan Ibu & Anak', 'LOC-DUMMY-03'),
('LAN', 'Poli Lansia', 'LOC-DUMMY-04'),
('GZI', 'Poli Gizi', 'LOC-DUMMY-05');

INSERT INTO tenaga_kesehatan (kode_nakes, nama_lengkap, peran, spesialisasi, kode_poli_utama, id_fhir_practitioner) VALUES
('DOK-001', 'dr. Budi Santoso (DATA DUMMY)', 'DOKTER', 'Dokter Umum', 'UMU', 'PRAC-DUMMY-01'),
('DOK-002', 'drg. Siti Aminah (DATA DUMMY)', 'DOKTER', 'Dokter Gigi', 'GIG', 'PRAC-DUMMY-02'),
('DOK-003', 'dr. Rina Wijaya (DATA DUMMY)', 'DOKTER', 'Dokter Umum (KIA)', 'KIA', 'PRAC-DUMMY-03'),
('PRW-001', 'Ns. Ahmad Fauzi, S.Kep. (DATA DUMMY)', 'PERAWAT', 'Perawat Asesmen Awal', 'LAN', 'PRAC-DUMMY-04'),
('GZI-001', 'Dewi Lestari, S.Gz. (DATA DUMMY)', 'NUTRISIONIS', 'Gizi Klinik', 'GZI', 'PRAC-DUMMY-05');

INSERT INTO pasien (no_rm, nik, no_bpjs, nama_lengkap, jenis_kelamin, tgl_lahir, no_telepon, alamat, id_fhir_patient) VALUES
('RM0000001', '9999010101850001', '9999000100001', 'Ahmad Hidayat (DATA DUMMY)', 'L', '1985-01-01', '081200000001', 'Jl. Melati Dummy No. 1, Gresik', 'P-DUMMY-01'),
('RM0000002', '9999021505920002', '9999000100002', 'Siti Nurhaliza (DATA DUMMY)', 'P', '1992-05-15', '081200000002', 'Jl. Mawar Dummy No. 12, Gresik', 'P-DUMMY-02'),
('RM0000003', '9999032008600003', '9999000100003', 'Slamet Riyadi (DATA DUMMY)', 'L', '1960-08-20', '081200000003', 'Jl. Kenanga Dummy No. 5, Gresik', 'P-DUMMY-03'),
('RM0000004', '9999041011180004', '9999000100004', 'Aisyah Putri (DATA DUMMY)', 'P', '2018-11-10', '081200000004', 'Jl. Anggrek Dummy No. 8, Gresik', 'P-DUMMY-04'),
('RD0000001', '9999052503780005', '9999000100005', 'Hendra Kusuma (DATA DUMMY)', 'L', '1978-03-25', '081200000005', 'Jl. Dahlia Dummy No. 19, Gresik', 'P-DUMMY-05'),
('RM0000005', '9999061209950006', NULL, 'Nadia Safitri (DATA DUMMY)', 'P', '1995-09-12', '081200000006', 'Jl. Flamboyan Dummy No. 22, Gresik', 'P-DUMMY-06');

INSERT INTO referensi_icd10 (kode_icd10, deskripsi_id, deskripsi_en, kategori) VALUES
('J06.9', 'Infeksi Saluran Pernapasan Akut (ISPA) tidak spesifik', 'Acute upper respiratory infection, unspecified', 'Respirasi'),
('I10', 'Hipertensi esensial (primer)', 'Essential (primary) hypertension', 'Kardiovaskular'),
('E11.9', 'Diabetes melitus tipe 2 tanpa komplikasi', 'Type 2 diabetes mellitus without complications', 'Endokrin & Metabolik'),
('K30', 'Dispepsia fungsional', 'Functional dyspepsia', 'Digestif'),
('K02.9', 'Karies gigi tidak spesifik', 'Dental caries, unspecified', 'Gigi & Mulut'),
('Z00.0', 'Pemeriksaan kesehatan umum rutin', 'General medical examination', 'Preventif');

INSERT INTO referensi_loinc (kode_loinc, nama_observasi, satuan_ucum, nilai_rujukan) VALUES
('8480-6', 'Tekanan darah sistolik (Systolic blood pressure)', 'mmHg', '90 - 120 mmHg'),
('8462-4', 'Tekanan darah diastolik (Diastolic blood pressure)', 'mmHg', '60 - 80 mmHg'),
('8867-4', 'Denyut nadi (Heart rate)', '/min', '60 - 100 x/menit'),
('8310-5', 'Suhu tubuh (Body temperature)', 'Cel', '36.1 - 37.2 °C'),
('29463-7', 'Berat badan (Body weight)', 'kg', 'Sesuai IMT');

INSERT INTO obat (kode_obat, nama_obat, bentuk_sediaan, satuan, stok, harga_satuan) VALUES
('OBT-001', 'Paracetamol 500 mg (DATA DUMMY)', 'Tablet', 'Tablet', 500, 500.00),
('OBT-002', 'Amoxicillin 500 mg (DATA DUMMY)', 'Kapsul', 'Kapsul', 300, 1200.00),
('OBT-003', 'Amlodipine 5 mg (DATA DUMMY)', 'Tablet', 'Tablet', 400, 1000.00),
('OBT-004', 'Metformin 500 mg (DATA DUMMY)', 'Tablet', 'Tablet', 450, 800.00),
('OBT-005', 'Antasida Doen (DATA DUMMY)', 'Tablet Kunyah', 'Tablet', 350, 600.00);

INSERT INTO kunjungan (id_kunjungan, no_rm, kode_poli, kode_nakes, tgl_kunjungan, nomor_antrean, cara_bayar, status_kunjungan, id_fhir_encounter, status_sync_fhir) VALUES
('KNJ-2026-0001', 'RM0000001', 'UMU', 'DOK-001', '2026-10-05 08:15:00', 'UMU-001', 'BPJS', 'SELESAI', 'ENC-DUMMY-01', 'TERKIRIM'),
('KNJ-2026-0002', 'RM0000003', 'LAN', 'DOK-001', '2026-10-05 09:00:00', 'LAN-001', 'BPJS', 'SELESAI', 'ENC-DUMMY-02', 'TERKIRIM'),
('KNJ-2026-0003', 'RM0000002', 'GIG', 'DOK-002', '2026-10-05 09:40:00', 'GIG-001', 'UMUM', 'SELESAI', 'ENC-DUMMY-03', 'TERKIRIM'),
('KNJ-2026-0004', 'RD0000001', 'UMU', 'DOK-001', '2026-10-05 10:20:00', 'UMU-002', 'BPJS', 'FARMASI', 'ENC-DUMMY-04', 'PENDING'),
('KNJ-2026-0005', 'RM0000004', 'KIA', 'DOK-003', '2026-10-05 11:00:00', 'KIA-001', 'BPJS', 'DIPERIKSA', NULL, 'PENDING'),
('KNJ-2026-0006', 'RM0000005', 'GZI', 'GZI-001', '2026-10-05 11:15:00', 'GZI-001', 'UMUM', 'MENUNGGU', NULL, 'PENDING');

INSERT INTO pemeriksaan (id_kunjungan, kode_nakes, td_sistolik, td_diastolik, denyut_nadi, suhu_tubuh, berat_badan, subjektif, objektif, kode_icd10_utama, plan_terapi, waktu_pemeriksaan) VALUES
('KNJ-2026-0001', 'DOK-001', 120, 80, 82, 38.2, 68.00,
 'Pasien mengeluh demam, batuk berdahak, dan nyeri tenggorokan sejak 2 hari lalu (DATA DUMMY).',
 'Keadaan umum sedang, compos mentis, faring tampak hiperemis, tidak ada ronki.',
 'J06.9', 'Pemberian antipiretik, antibiotik sesuai indikasi, istirahat cukup, dan banyak minum air putih.',
 '2026-10-05 08:25:00'),
('KNJ-2026-0002', 'DOK-001', 150, 95, 88, 36.6, 64.50,
 'Pasien lansia kontrol rutin tekanan darah, mengeluh pusing ringan di tengkuk (DATA DUMMY).',
 'Tekanan darah meningkat (150/95 mmHg), bunyi jantung S1-S2 reguler, edema tungkai (-).',
 'I10', 'Terapi antihipertensi oral Amlodipine 5 mg 1x1, edukasi diet rendah garam, kontrol ulang 1 bulan.',
 '2026-10-05 09:12:00'),
('KNJ-2026-0003', 'DOK-002', 115, 75, 78, 36.8, 54.00,
 'Nyeri berdenyut pada gigi geraham kanan bawah terutama saat mengunyah makanan manis (DATA DUMMY).',
 'Pemeriksaan intraoral: karies profunda pada gigi 46, tes perkusi (+), sondasi (+).',
 'K02.9', 'Pemberian analgesik sementara dan penjadwalan perawatan tumpatan/konservasi gigi.',
 '2026-10-05 09:55:00'),
('KNJ-2026-0004', 'DOK-001', 130, 85, 90, 36.9, 72.00,
 'Nyeri perih pada ulu hati disertai mual sejak tadi malam setelah terlambat makan (DATA DUMMY).',
 'Nyeri tekan ringan pada regio epigastrium, bising usus normal, turgor kulit baik.',
 'K30', 'Terapi antasida sebelum makan dan edukasi pola makan teratur porsi kecil tapi sering.',
 '2026-10-05 10:32:00');

INSERT INTO resep (no_resep, id_kunjungan, kode_dokter, tgl_resep, status_resep) VALUES
('RSP-2026-00001', 'KNJ-2026-0001', 'DOK-001', '2026-10-05 08:28:00', 'DISERAHKAN'),
('RSP-2026-00002', 'KNJ-2026-0002', 'DOK-001', '2026-10-05 09:15:00', 'DISERAHKAN'),
('RSP-2026-00003', 'KNJ-2026-0003', 'DOK-002', '2026-10-05 09:58:00', 'DISERAHKAN'),
('RSP-2026-00004', 'KNJ-2026-0004', 'DOK-001', '2026-10-05 10:35:00', 'MENUNGGU_OBAT');

INSERT INTO detail_resep (no_resep, kode_obat, jumlah, aturan_pakai, catatan_farmasi) VALUES
('RSP-2026-00001', 'OBT-001', 10, '3 x 1 tablet sesudah makan', 'Diminum bila demam atau nyeri'),
('RSP-2026-00001', 'OBT-002', 15, '3 x 1 kapsul sesudah makan', 'Wajib dihabiskan'),
('RSP-2026-00002', 'OBT-003', 30, '1 x 1 tablet pagi hari', 'Kontrol tekanan darah rutin'),
('RSP-2026-00003', 'OBT-001', 10, '3 x 1 tablet bila nyeri', 'Hentikan bila nyeri mereda'),
('RSP-2026-00004', 'OBT-005', 15, '3 x 1 tablet dikunyah 30 menit sebelum makan', 'Kunyah hingga halus sebelum ditelan');

COMMIT;
