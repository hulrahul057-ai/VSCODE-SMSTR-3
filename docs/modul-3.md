# Modul 3 - User Story dan Use Case

## US-01 Pendaftaran pasien
Sebagai petugas pendaftaran, saya ingin menyimpan identitas pasien dengan data sintetis agar kunjungan dapat dibuat.

### Acceptance criteria
- **Given** No RM belum terdaftar
- **When** petugas memasukkan RM, NIK sintetis, nama, dan tanggal lahir
- **Then** pasien tersimpan
- NIK harus 16 digit dan diawali `9999`.
- No RM harus `RM` diikuti 7 digit.

## US-02 Kunjungan
Sebagai petugas, saya ingin membuat kunjungan pada poli agar dapat dicatat pada jadwal rawat jalan.

## US-03 Pemeriksaan SOAP
Sebagai perawat/dokter, saya ingin menyimpan SOAP dan tekanan sistolik agar pemeriksaan tercatat.

- Tekanan sistolik 70-250 mmHg.
- `nan`, `inf`, teks, dan angka di luar rentang ditolak.

## Use case utama
`UC-01 Mendaftarkan pasien`
- Aktor: Petugas
- Prakondisi: petugas masuk aplikasi
- Alur utama: pilih pendaftaran -> isi data -> validasi -> simpan -> tampilkan daftar
- Alur alternatif: format data salah -> tampilkan pesan validasi
