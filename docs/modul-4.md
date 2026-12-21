# Modul 4 - Class, Sequence, dan Arsitektur

## Entitas utama
- `Pasien`: id, no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, alamat
- `Kunjungan`: id, pasien_id, kode_poli, tanggal, keluhan, status
- `Pemeriksaan`: id, kunjungan_id, subjektif, objektif, assessment, plan, tanggal
- `AuditLog`: pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu

## Relasi
- Pasien 1 -- 0..* Kunjungan
- Kunjungan 1 -- 0..1 Pemeriksaan

## Arsitektur
`View (Jinja) -> Route/Controller -> Service -> SQLite/PostgreSQL`

Komponen integrasi FHIR berada di lapisan adapter `app/fhir.py`; kredensial dibaca dari environment atau `.env`.
