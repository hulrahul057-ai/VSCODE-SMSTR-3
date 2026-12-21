# Integrasi Modul Sistem Basis Data

Dokumen ini menggabungkan Modul 1-7 SBD dengan implementasi SiRaJa-RME.

## Artefak yang terintegrasi

| Fase | Artefak | Lokasi |
|---|---|---|
| Fase 1 | ERD konseptual dan tiga skema ANSI/SPARC | `docs/modul-1.md`, `docs/modul-2.md` |
| Fase 2 | Skema logis, kamus data, pemetaan FHIR | `docs/modul-3.md`, `docs/modul-4.md` |
| Fase 3 | DDL/DML, view, trigger, indeks dan uji kinerja | `db/`, `docs/modul-5.md`, `docs/modul-6.md` |
| Fase 4 | RBAC, audit trail, enkripsi, perbaikan pascademo | `docs/modul-7.md` |

## Jalankan skrip basis data latihan

```powershell
sqlite3 instance/siraja.db < db/01_ddl.sql
sqlite3 instance/siraja.db < db/02_data_sintetis.sql
sqlite3 instance/siraja.db < db/03_view_laporan.sql
sqlite3 instance/siraja.db < db/04_audit.sql
```

## Konvensi lintas modul

- No RM: `RM` + 7 digit.
- NIK sintetis: 16 digit diawali `9999`.
- BPJS sintetis: 13 digit diawali `99990`.
- Poli: `UMU`, `GIG`, `KIA`, `LAN`, `GZI`.
- Seluruh rekam medis dan nama pada aplikasi adalah data sintetis.

## Database bersama Supabase

Aplikasi Flask dapat memakai PostgreSQL Supabase dengan login Auth dan kebijakan Row Level Security. Jalankan `db/supabase_schema.sql`, lalu isi variabel `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_DB_URL`, dan `SECRET_KEY` di `.env`. Aplikasi memakai schema bersama `latihan`; tabel yang sudah diberikan dipertahankan, data kunjungan lama ditautkan ke tabel pasien pendamping, dan view `kunjungan` menjaga kompatibilitas antarmuka Flask.

Koneksi PostgreSQL hanya dilakukan dari server Flask, memakai SSL, lalu menurunkan koneksi ke role `authenticated` dengan klaim akun yang telah diverifikasi melalui Supabase Auth. Pilihan poli, dokter, dan jadwal praktik berasal dari tabel `poli`, `tenaga_kesehatan`, dan `jadwal_praktik`. Kunjungan dicatat melalui `kunjungan_demo`, hasil ukur masuk ke `skrining_demo`, dan resource Patient/Encounter/Observation disimpan di `fhir_mentah`. Akun dokter dibatasi ke kunjungan dengan nama tenaga kesehatan yang sama dengan `app_metadata.doctor_name`; staf klinik mendapat akses operasional. Gunakan hanya data sintetis dan jangan gunakan prototype ini untuk rekam medis nyata.

Skrip mengasumsikan struktur tabel sumber mengikuti skema `latihan` yang diberikan. Tabel sumber yang sudah ada tidak dihapus atau diganti. Kolom demografi pada pasien lama dapat kosong karena skema awal tidak menyediakan NIK dan tanggal lahir; pendaftaran pasien baru tetap memvalidasi NIK 16 digit. Jalankan pengujian dengan `python -m pytest -q`; integrasi langsung tetap perlu diverifikasi setelah proyek Supabase dikonfigurasi.

## Pemetaan inti

| Tabel | Elemen FHIR |
|---|---|
| pasien | `Patient.identifier`, `Patient.name`, `Patient.birthDate`, `Patient.gender` |
| kunjungan | `Encounter.subject`, `Encounter.class`, `Encounter.period` |
| pemeriksaan | `Observation` / `Encounter` dan data SOAP lokal |
