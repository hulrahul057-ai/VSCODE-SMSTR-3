-- SiRaJa-RME - skema relasional SQLite gabungan RPL/SBD/IMK
-- Data sintetis untuk praktikum

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS poli (
  kode_poli TEXT PRIMARY KEY,
  nama_poli TEXT NOT NULL UNIQUE,
  kuota_harian INTEGER NOT NULL DEFAULT 30 CHECK (kuota_harian > 0)
);

CREATE TABLE IF NOT EXISTS pasien (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  no_rm TEXT NOT NULL UNIQUE,
  nik TEXT NOT NULL UNIQUE,
  nama TEXT NOT NULL,
  tempat_lahir TEXT NOT NULL DEFAULT '',
  tanggal_lahir TEXT NOT NULL,
  jenis_kelamin TEXT NOT NULL,
  cara_bayar TEXT NOT NULL CHECK (cara_bayar IN ('UMUM','BPJS')),
  no_bpjs TEXT,
  alamat TEXT NOT NULL,
  no_telepon TEXT NOT NULL DEFAULT '',
  allergy_type TEXT NOT NULL DEFAULT 'unknown'
    CHECK (allergy_type IN ('drug', 'food', 'other', 'none', 'unknown')),
  allergy_details TEXT NOT NULL DEFAULT '',
  disease_history_status TEXT NOT NULL DEFAULT 'unknown'
    CHECK (disease_history_status IN ('yes', 'no', 'unknown')),
  disease_history_name TEXT NOT NULL DEFAULT '',
  disease_history_details TEXT NOT NULL DEFAULT '',
  CHECK (
    (allergy_type IN ('drug', 'food', 'other') AND length(trim(allergy_details)) > 0)
    OR (allergy_type IN ('none', 'unknown') AND length(trim(allergy_details)) = 0)
  ),
  CHECK (
    (disease_history_status = 'yes'
      AND length(trim(disease_history_name)) > 0
      AND length(trim(disease_history_details)) > 0)
    OR (disease_history_status IN ('no', 'unknown')
      AND length(trim(disease_history_name)) = 0
      AND length(trim(disease_history_details)) = 0)
  ),
  CHECK (cara_bayar <> 'BPJS' OR no_bpjs IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS kunjungan (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pasien_id INTEGER NOT NULL REFERENCES pasien(id),
  kode_poli TEXT NOT NULL REFERENCES poli(kode_poli),
  tanggal TEXT NOT NULL,
  keluhan TEXT,
  status TEXT NOT NULL DEFAULT 'planned'
);

CREATE TABLE IF NOT EXISTS pemeriksaan (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kunjungan_id INTEGER NOT NULL UNIQUE REFERENCES kunjungan(id),
  subjektif TEXT,
  objektif TEXT,
  assessment TEXT,
  plan TEXT,
  tanggal TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  pengguna TEXT NOT NULL,
  aksi TEXT NOT NULL,
  tabel_tujuan TEXT NOT NULL,
  nilai_lama TEXT,
  nilai_baru TEXT,
  waktu TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS obat (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kode_obat TEXT NOT NULL UNIQUE,
  nama_obat TEXT NOT NULL,
  kekuatan TEXT NOT NULL,
  satuan TEXT NOT NULL,
  stok INTEGER NOT NULL DEFAULT 0 CHECK (stok >= 0)
);

CREATE TABLE IF NOT EXISTS resep (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  nomor_resep TEXT NOT NULL UNIQUE,
  kunjungan_id INTEGER NOT NULL REFERENCES kunjungan(id),
  tanggal TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'dikirim'
);

CREATE TABLE IF NOT EXISTS detail_resep (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  resep_id INTEGER NOT NULL REFERENCES resep(id),
  kode_obat TEXT NOT NULL REFERENCES obat(kode_obat),
  jumlah INTEGER NOT NULL CHECK (jumlah > 0),
  aturan_pakai TEXT NOT NULL
);
