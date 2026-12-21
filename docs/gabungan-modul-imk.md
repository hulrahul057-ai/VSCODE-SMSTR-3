# Integrasi Modul Interaksi Manusia dan Komputer

Dokumen ini menggabungkan Modul 1-7 IMK dengan prototipe SiRaJa-RME.

## Luaran lintas fase

1. **Fase 1:** persona dan catatan riset berbasis peran pendaftaran, pemeriksaan, dan pelaporan.
2. **Fase 2:** sitemap, user flow, wireframe pendaftaran, kunjungan, dan SOAP.
3. **Fase 3:** prototipe interaktif, dashboard laporan, audit aksesibilitas, dan rencana SUS.
4. **Fase 4:** daftar iterasi sebelum-sesudah dan rencana perbaikan pascademo.

## Persona singkat

### Rina - petugas pendaftaran
- Tujuan: mendaftarkan pasien lama dan baru secara cepat tanpa salah pasien.
- Kesulitan: pencarian lambat, identitas mirip, dan alur pasien lama/baru berbeda.
- Kebutuhan: pencarian No RM/NIK, identitas aktif, konfirmasi BPJS/UMUM.

### dr. Sinta - dokter
- Tujuan: menyelesaikan SOAP dan diagnosis dengan cepat.
- Kesulitan: banyak layar, satuan tidak konsisten, dan diagnosis memerlukan kode baku.
- Kebutuhan: SOAP berkelompok, satuan jelas, data kunjungan selalu terlihat.

### Kepala klinik
- Tujuan: memantau kunjungan dan diagnosis secara ringkas.
- Kesulitan: terlalu banyak tabel dan tidak ada tren per poli.
- Kebutuhan: KPI, batang/garis ringkas, tabel rinci, dan label `DATA SINTETIS`.

## Keputusan desain terkini

- Referensi visual: [prototipe IMK SiRaJa-RME di Figma](https://www.figma.com/design/sKIXIs3pJVFsfwkMAUvBEx/IMK-Kelompok-1?node-id=0-1).
- Navigasi menggunakan label tugas, bukan istilah teknis.
- Identitas pasien ditampilkan pada alur pemeriksaan.
- Satuan tekanan ditulis `mmHg`.
- Fokus papan ketik terlihat, kontrol sentuh pada ponsel memiliki tinggi minimal 44 px, dan pesan galat ditulis sebagai teks.
- Status kunjungan tidak hanya dibedakan warna.
- Tata letak mengikuti ekspor Figma: sidebar dan bilah atas pada laptop, navigasi ringkas pada ponsel, kartu dan tabel dalam panel, serta tabel lebar yang dapat digeser tanpa membuat seluruh halaman meluber.

## Audit aksesibilitas minimum

Tingkatkan setiap perbaikan terhadap WCAG 2.2 level AA:

- Kontras teks normal minimal 4,5:1.
- Kontras batas isian dan target nonteks minimal 3:1.
- Semua fungsi dapat dipakai dengan papan ketik.
- Urutan fokus mengikuti alur formulir.
- Label isian tidak hanya berupa placeholder.
- Pesan galat menjelaskan cara memperbaiki.
- Tidak meminta data yang sudah diisi pada langkah berikutnya.
