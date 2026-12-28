# SiRaJa-RME

Prototipe Sistem Informasi Rawat Jalan berbasis Rekam Medis Elektronik untuk klinik pratama. Seluruh data di aplikasi ini berupa data sintetis.

## Jalankan aplikasi

```bash
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Salin `.env.example` menjadi `.env` bila ingin mengubah konfigurasi. Tanpa kredensial Supabase, aplikasi memakai SQLite lokal untuk demo dan pengujian. Buka `http://127.0.0.1:5000`.

Untuk login dan fitur aplikasi, jalankan `python run.py` lalu gunakan URL tersebut. `index.html` di folder proyek hanya pratinjau visual; membukanya langsung sebagai file tidak mengautentikasi akun.

Untuk menyiapkan beberapa baris data sintetis lokal sebelum demo, jalankan `python seed_demo.py` satu kali. Perintah ini aman dijalankan ulang dan tidak mengisi data otomatis pada proyek Supabase.

## Fitur web

- Dashboard lokal, pendaftaran, dokter, perawat, farmasi, dan rekam medis berbasis peran.
- Pencarian, pendaftaran, dan koreksi data pasien. Petugas Pendaftaran dapat menghapus pasien secara permanen termasuk kunjungan, pemeriksaan, diagnosis, skrining, resep, dan tagihan terkait; stok obat tidak dikembalikan dan jejak audit penghapusan tetap disimpan.
- Riwayat alergi (obat, makanan, lainnya, tidak ada, atau belum diketahui) dan riwayat penyakit diinput Perawat saat triase; keterangan wajib diisi sesuai pilihan dan ditampilkan pada detail pasien serta pemeriksaan Dokter.
- Riwayat dan laporan cetak per pasien mencakup kunjungan, pemeriksaan, diagnosis, observasi, obat/resep, tagihan, serta skrining sesuai cakupan peran. Petugas Pendaftaran dapat mengoreksi metadata kunjungan tanpa mengubah SOAP/resep dan menghapus satu kunjungan beserta data klinis serta tagihan yang terkait. Skrining pasien tetap disimpan karena tidak ditautkan langsung ke ID kunjungan.
- Pengelolaan jadwal praktik dokter oleh Admin; Pendaftaran menampilkan dokter yang tersedia sesuai poli dan hari praktik.
- Nomor antrean otomatis yang berurutan dan direset per tanggal untuk setiap poli. Pemanggilan antrean hanya tersedia di dashboard Perawat.
- Alur kunjungan: Perawat memanggil pasien, mencatat riwayat kesehatan dan triase/tanda vital; Dokter melihat riwayat tersebut sebelum melanjutkan dengan diagnosis, hasil pemeriksaan, dan rencana terapi.
- Petugas dapat mengoreksi tanggal, poli, dokter, dan keluhan pada kunjungan kapan pun; poli tidak dapat diganti setelah catatan klinis atau resep dibuat. SOAP, diagnosis, resep, dan tagihan tidak diubah saat metadata kunjungan dikoreksi. Perubahan dicatat di audit trail.
- Catatan triase menyimpan tanda vital dan keluhan; catatan Dokter menyimpan diagnosis ICD-10 dari master terpisah untuk Poli KIA, Umum, dan Gigi, hasil, tindakan, dan rencana terapi.
- Dokter dapat membuat permintaan laboratorium per kunjungan; Petugas Laboratorium mencatat spesimen dan hasil numerik atau kualitatif. Hasil dikaitkan kembali ke kunjungan, mengembalikan antrean ke Dokter setelah semua order selesai, dan dapat dicetak. Katalog tidak diisi dengan kode LOINC buatan aplikasi; Admin memasukkan kode beserta sumbernya secara manual.
- Resep hanya dapat dibuat untuk kunjungan dengan triase, diagnosis, dan hasil Dokter yang lengkap; satu resep dapat memuat beberapa obat, dosis, frekuensi, jumlah, dan aturan pakai.
- Farmasi memproses resep bertahap dari menunggu diproses, sedang disiapkan, hingga selesai; stok dapat diperiksa dan ditambah, serta nama pasien dapat dipanggil melalui suara oleh Farmasi.
- Farmasi dapat mencetak resep per nomor resep dengan seluruh obat, dosis, jumlah, aturan pakai, identitas pasien, dan kop klinik.
- Endpoint `/api/medication-requests` memetakan resep secara eksplisit ke FHIR `MedicationRequest`, termasuk status, obat, dosis/frekuensi, jumlah, pasien, kunjungan, dan dokter peminta.
- Tagihan baru dikelola Kasir per kunjungan dan merangkum obat, laboratorium selesai, serta tindakan. Farmasi dapat menyiapkan obat, tetapi penyerahan menunggu pembayaran lunas; pasien BPJS tidak perlu ke Kasir.
- Admin mengatur tarif tindakan/laboratorium dan identitas kop klinik. Kasir mencatat pembayaran bertahap, mencetak kuitansi, dan melihat laporan total transaksi, penerimaan, serta tunggakan per periode.
- Master lokal dan migrasi Supabase menyediakan tarif perkiraan demo untuk laboratorium dan tindakan. Nilai tersebut wajib ditinjau/diganti Admin; bukan tarif resmi klinik atau BPJS.
- SatuSehat dipetakan melalui resource HL7 FHIR R4 lokal: `ServiceRequest`, `Specimen`, `Observation`, dan `DiagnosticReport` menggunakan kode LOINC resmi pada pemeriksaan laboratorium. Endpoint Bundle pemetaan tersedia di `/api/satu-sehat/laboratorium/<kunjungan_id>`; pengiriman live belum diaktifkan.
- Halaman `/satusehat` menyediakan pratinjau pemetaan dan simulasi status untuk Admin, Pendaftaran, Perawat, Dokter, dan Nutrisionis. Hasil dan riwayat simulasi hanya berada di memori proses aplikasi; tombolnya tidak mengirim data dan tidak mengubah skema/database.
- Laporan kunjungan dan keuangan menggunakan kop klinik serta mendukung ekspor yang tersedia.
- Login Supabase menggunakan satu form email atau username/kata sandi dan mengarahkan akun berdasarkan `app_metadata.role`; pengguna dapat meminta tautan pemulihan kata sandi melalui email dari halaman login.
- Admin dapat mencari berdasarkan nama, username, email, atau role; melihat ringkasan akun; membuat, mengubah, menonaktifkan, menghapus akun; mengubah email login; mengatur password baru; dan mengirim tautan reset password dari Manajemen Pengguna.
- Profil pengguna menyimpan username, nomor telepon, unit, status, role, dan tanggal pembuatan; password hanya dikelola Supabase Auth.
- Dashboard Billing menampilkan tagihan dan riwayat pembayaran serta dapat mencatat pembayaran tanpa akses ke modul klinis.
- Perubahan akun penting dicatat terpisah di `latihan.user_management_audit` dan hanya dapat dibaca Admin.
- Role Rekam Medis memiliki dashboard dan akses baca-saja ke daftar pasien serta riwayat klinis.
- Untuk proyek Supabase, migrasi billing dan policy RLS harus dijalankan berurutan sebelum memakai Kasir/Farmasi; koneksi database remote belum diuji dari workspace ini.
- Laporan dapat diekspor sebagai CSV, JPG, PNG, SVG, Word, atau PDF.
- Portal Pasien Supabase untuk melihat kunjungan, diagnosis, dan resep setelah akun dipasangkan oleh klinik.
- Audit trail untuk perubahan yang tercatat oleh basis data.
- Tata letak responsif untuk laptop dan ponsel, dengan bottom navigation liquid-glass serta aksen tetesan air.
- Aset statis browser di-cache selama tujuh hari; URL gambar login memakai versi agar perubahan aset tidak tertahan cache lama.

## Menggunakan Supabase

## Deploy ke Vercel

Aplikasi Flask ini dapat dijalankan sebagai Python Function di Vercel. Database Supabase wajib disiapkan terlebih dahulu; jangan deploy dengan `SUPABASE_*` kosong karena SQLite lokal Vercel tidak persisten. Entry point Vercel ada di [`main.py`](main.py) dan pengaturannya di [`vercel.json`](vercel.json).

1. Buat proyek Supabase, lalu siapkan skema dan migrasi sesuai bagian **Menggunakan Supabase** di bawah. Pastikan koneksi PostgreSQL dari lingkungan Vercel diizinkan dan gunakan SSL.
2. Push repositori ke GitHub/GitLab, impor repositori di Vercel, dan pilih root folder proyek ini. Vercel mendeteksi Python dari `requirements.txt`; tidak perlu build command atau output directory khusus.
3. Tambahkan Environment Variables di Vercel untuk **Production**, **Preview**, dan **Development** sesuai kebutuhan:
   - `SUPABASE_URL`: URL dasar proyek Supabase (contoh `https://<project-ref>.supabase.co`). Backend juga membuang akhiran `/rest/v1` atau `/auth/v1` jika URL API lengkap tertempel.
   - `SUPABASE_ANON_KEY`: publishable/anon key proyek.
   - `SUPABASE_DB_URL`: connection string PostgreSQL mode session (port 5432) dengan SSL. Simpan hanya sebagai secret server.
   - `SECRET_KEY`: nilai acak rahasia minimal 32 karakter.
   - `SUPABASE_SERVICE_ROLE_KEY`: service role key rahasia, diperlukan untuk manajemen akun Admin.
   - `SUPABASE_PASSWORD_RESET_REDIRECT_URL`: URL HTTPS deployment Vercel untuk kembali setelah reset password; daftarkan URL tersebut juga pada Supabase Auth URL Configuration.
4. Deploy dari Vercel, lalu buka URL deployment dan verifikasi halaman login serta koneksi database. Terapkan environment variable baru dengan membuat deployment ulang.

Jangan set `DATABASE_URL` SQLite di Vercel. Jangan pernah menaruh `SUPABASE_DB_URL`, `SUPABASE_SERVICE_ROLE_KEY`, atau `SECRET_KEY` di kode frontend, variabel berawalan `NEXT_PUBLIC_`, atau repositori. Aplikasi tidak otomatis menjalankan migrasi saat boot; terapkan migrasi Supabase secara manual sebagai pemilik proyek sebelum deployment.

Pada proyek yang sudah memakai migrasi 08, jalankan [`db/09_nurse_patient_health_history.sql`](db/09_nurse_patient_health_history.sql) setelahnya. Migrasi ini memberi Perawat jalur aman untuk menyimpan riwayat pasien saat triase.

1. Buat proyek Supabase yang memiliki schema `latihan` dari basis data yang diberikan, lalu jalankan [`db/supabase_schema.sql`](db/supabase_schema.sql) melalui **SQL Editor** sebagai pemilik proyek. Untuk proyek yang sudah berjalan, jalankan migrasi tambahan berurutan: [`db/10_patient_external_identifier.sql`](db/10_patient_external_identifier.sql), [`db/11_laboratory_workflow.sql`](db/11_laboratory_workflow.sql), [`db/12_visit_billing_and_clinic_settings.sql`](db/12_visit_billing_and_clinic_settings.sql), [`db/18_estimated_tariffs.sql`](db/18_estimated_tariffs.sql), [`db/19_billing_unpriced_refresh_fix.sql`](db/19_billing_unpriced_refresh_fix.sql), lalu [`db/20_patient_birthplace_contact.sql`](db/20_patient_birthplace_contact.sql). Migrasi 11 menambahkan role `lab_technician`, katalog/order/spesimen laboratorium, serta policy RLS terkait tanpa mengarang kode LOINC; migrasi 17 dapat mengisi master LOINC resmi beserta sumber. Migrasi 12 menambahkan invoice per kunjungan, pembayaran, tarif tindakan, pengaturan kop klinik, dan fungsi Farmasi yang menahan penyerahan obat sampai lunas (kecuali BPJS). Migrasi 18 mengisi tarif perkiraan untuk simulasi/demo dan tidak boleh dianggap tarif resmi. Migrasi 20 menambahkan tempat lahir dan nomor telepon ke tabel pasien yang sudah ada secara aditif. Admin dapat mengganti tarif perkiraan. Migrasi remote ini belum divalidasi pada proyek Supabase aktif. Jika Admin belum bisa menyimpan jadwal, jalankan [`db/06_supabase_schedule_access.sql`](db/06_supabase_schedule_access.sql); jika kunjungan baru tidak terlihat pada antrean Perawat atau Dokter, jalankan [`db/07_supabase_visit_workflow_access.sql`](db/07_supabase_visit_workflow_access.sql). Untuk kolom alergi dan riwayat penyakit, jalankan [`db/08_supabase_patient_health_history.sql`](db/08_supabase_patient_health_history.sql); pasien lama akan ditandai “Belum diketahui”. Jalankan migrasi sebagai pemilik proyek. Akses kunjungan mengikuti tahap layanan dan RLS. Skrip utama bersifat aditif dan mempertahankan tabel yang ada. Tabel `user_profiles` yang sudah ada tetap digunakan—tidak dibuat tabel profil duplikat. `kode_poli` memakai `varchar(10)` agar kode tiga huruf seperti `UMU`, `GIG`, dan `KIA` tidak terpotong.
2. Salin `.env.example` menjadi `.env`, lalu isi `SUPABASE_URL` dan `SUPABASE_ANON_KEY` dari pengaturan proyek.
3. Isi `SUPABASE_DB_URL` dengan connection string PostgreSQL proyek dan `SECRET_KEY` dengan nilai acak panjang. Keduanya hanya untuk server Flask; jangan masukkan ke kode/browser atau commit `.env`.
4. Isi `SUPABASE_SERVICE_ROLE_KEY` dengan secret/service-role key proyek untuk mengaktifkan manajemen akun dan pencarian akun berdasarkan username saat login. Tanpa key ini, tombol mutasi akun di Manajemen Pengguna dinonaktifkan dan login hanya dapat memakai email. Username dicari di backend lalu kata sandi tetap diverifikasi oleh Supabase Auth. Key ini hanya boleh dibaca backend Flask; jangan pernah mengirimnya ke browser, endpoint client, log, atau repositori. Jika key pernah terekspos, rotasi segera dari Supabase Dashboard.
5. Untuk tautan reset password dari halaman **Lupa kata sandi** maupun Manajemen Pengguna, aktifkan email provider Supabase dan atur template email pemulihan. Isi `SUPABASE_PASSWORD_RESET_REDIRECT_URL` jika tautan email harus kembali ke URL aplikasi tertentu; daftarkan URL tersebut di **Authentication → URL Configuration → Redirect URLs**. Jika kosong, Supabase memakai Site URL proyek.
6. Pastikan tabel `poli`, `obat`, dan `tenaga_kesehatan` telah memiliki data master yang valid. Admin dapat mengatur jadwal praktik melalui menu **Jadwal Dokter**. Pilihan dokter pada Pendaftaran dibatasi menurut poli dan hari praktik.
7. Buat akun bootstrap pertama melalui **Supabase Authentication → Users**, lalu atur `app_metadata.role` ke `admin`; `user_metadata.username` dapat diisi jika ingin login menggunakan username. Masuk memakai akun ini; Admin dapat membuat akun petugas melalui **Manajemen Pengguna**. Akun Dokter harus memiliki `app_metadata.doctor_name` yang sama persis dengan `tenaga_kesehatan.nama`. Tetapkan role di `app_metadata`, bukan `user_metadata`.
8. Akun pasien tetap dapat dibuat dan dipasangkan melalui Admin API/halaman manajemen pengguna; untuk memasangkan pasien ke rekam medis, sebagai pemilik proyek masukkan pasangan ID akun dan ID pasien ke `latihan.pasien_auth` melalui SQL Editor, misalnya `INSERT INTO latihan.pasien_auth (user_id, pasien_id) VALUES ('<UUID_AKUN_SUPABASE>', <ID_PASIEN>);`. Akun pasien diarahkan otomatis ke Portal Pasien setelah login.
9. Jalankan `python run.py` dan masuk melalui `/login`. RLS membatasi daftar profil ke Admin (serta profil diri sendiri untuk pengguna lain), memisahkan data tagihan Billing, dan membatasi akses klinis berdasarkan role. Penambahan, perubahan role, reset password, penonaktifan, dan penghapusan akun dilakukan server-side. Supabase Auth divalidasi kembali pada setiap request; akun yang di-ban ditolak oleh layanan autentikasi tanpa membuat halaman login bergantung pada tabel profil. Koneksi database server mengasumsikan peran `postgres` dapat beralih ke `authenticated` (default Supabase).

Tidak ada Supabase Edge Function terpisah yang diperlukan untuk konfigurasi ini: rute Flask server-side menggunakan Supabase Auth Admin API. Deploy aplikasi Flask pada server tepercaya, lalu atur seluruh variabel Supabase sebagai secret/environment variable di platform deployment. Jangan deploy `SUPABASE_SERVICE_ROLE_KEY` ke JavaScript, template, berkas statis, atau konfigurasi publik.

Untuk mengisi data dummy Supabase beserta billing, jalankan `db/05_supabase_dummy.sql` di Supabase SQL Editor setelah `db/supabase_schema.sql`. Skrip menambah obat, pasien, kunjungan selesai, resep, dan tagihan dummy. Ini hanya untuk demo sintetis.

### Login dan fungsi tiap peran

Peran ditentukan otomatis dari `app_metadata.role`; halaman login tidak menerima pilihan role:

- **Admin (`admin`)**: Dashboard Admin, akses seluruh modul, audit, pengelolaan akun/profil/role melalui Manajemen Pengguna, serta pengelolaan jadwal dokter.
- **Pendaftaran (`clinic_staff`)**: pendaftaran, koreksi, dan penghapusan permanen pasien atau kunjungan beserta riwayat klinis, resep, dan tagihan terkait; penghapusan tidak mengembalikan stok dan tetap meninggalkan jejak audit. Tidak melakukan pemanggilan pasien atau pembayaran tagihan.
- **Perawat (`nurse`)**: dashboard antrean dan pemanggilan pasien, melihat data/riwayat pasien, serta mengisi riwayat kesehatan saat triase, tanda vital, dan skrining. Tidak dapat mengelola pendaftaran pasien/kunjungan atau mengubah diagnosis.
- **Dokter (`doctor`)**: dashboard dan kunjungan yang sudah ditriase serta ditugaskan, diagnosis dari master ICD-10, hasil pemeriksaan, tindakan, rencana terapi, dan resep.
- **Farmasi (`pharmacist`)**: dashboard resep, melihat resep, menambah stok, memulai penyiapan, memanggil nama pasien melalui suara, dan mengonfirmasi penyerahan obat. Tidak dapat membuat resep atau mencatat pembayaran.
- **Kasir (`billing`)**: dashboard tagihan, riwayat transaksi, dan pencatatan pembayaran. Tidak dapat mengakses pemeriksaan, diagnosis, resep untuk perubahan, atau modul manajemen pengguna.
- **Petugas Laboratorium (`lab_technician`)**: melihat permintaan laboratorium, memulai proses, mencatat spesimen dan hasil, serta mencetak hasil. Hasil disimpan lokal dan dipetakan ke resource FHIR R4; pengiriman live ke SATUSEHAT belum diaktifkan atau diverifikasi.
- **Rekam Medis (`medical_records`)**: dashboard dan akses baca-saja ke daftar pasien serta riwayat klinis; tidak dapat mengubah data.
- **Ahli gizi (`nutritionist`)**: dashboard poli gizi dan pemeriksaan/skrining kunjungan poli `GZI`.
- **Pasien (`patient`)**: diarahkan ke portal yang hanya menampilkan rekam medis yang ditautkan oleh klinik.

Pengelolaan akun petugas hanya tersedia bagi Admin dan memakai Supabase Auth Admin API dari server Flask. Form Manajemen Pengguna menyediakan username dan password awal serta informasi hak akses tiap role, tetapi tidak menyediakan role Pasien. `latihan.user_profiles` merupakan mirror profil yang disinkronkan dari `auth.users`, memakai UUID yang sama; RLS mengizinkan Admin membaca semua profil dan pengguna lain hanya membaca profilnya sendiri. Mutasi role tidak bisa dilakukan pengguna lewat frontend/PostgREST, tetapi lewat endpoint server yang memvalidasi Admin. Admin dapat mengatur password baru dari form edit; kedua kolom password harus cocok dan password tidak disimpan atau ditampilkan kembali. Aksi reset melalui email tetap tersedia. Aksi manajemen akun dicatat pada `latihan.user_management_audit`, tanpa mencatat password. Akses halaman dan API diperiksa di server, bukan hanya disembunyikan dari menu.

Saat menguji Supabase di komputer lokal melalui HTTP, isi `SESSION_COOKIE_SECURE=false` di `.env`; pada deployment HTTPS, biarkan kosong atau isi `true`. `SUPABASE_DB_URL` adalah rahasia server yang sangat sensitif meskipun tiap koneksi aplikasi diturunkan ke peran `authenticated`. Batasi akses host/SSL, rotasi kredensial bila bocor, dan jangan gunakan data pasien nyata. Mode lokal SQLite tetap tidak meminta login dan hanya untuk demo.

Pada mode Supabase, server memakai pool koneksi database lazy berukuran maksimum lima untuk endpoint PostgreSQL mode sesi (port 5432); klaim JWT selalu ditetapkan ulang sebelum koneksi dipakai setiap request. Alamat IPv4 database diprioritaskan sambil tetap mempertahankan hostname koneksi TLS, untuk menghindari timeout saat jalur IPv6 tidak merespons. Pool aplikasi tidak dipakai pada port 6543 (mode transaksi). Autentikasi tetap meminta verifikasi pengguna Supabase pada setiap halaman terlindungi; adapter HTTP bersama memakai ulang koneksi TLS dengan aman lintas-thread, tanpa menyimpan token, cookie, respons autentikasi, atau data klinis.

Dashboard menggabungkan statistik yang sebelumnya dikirim sebagai query terpisah; jumlah query berurutan turun dari 2 ke 1 (Admin), 3 ke 2 (Perawat), 4 ke 1 (Rekam Medis), 6 ke 5 (Dokter), 5 ke 4 (Pendaftaran), dan 7 ke 4 (dashboard lokal umum). Daftar pasien dan pendaftaran hanya mengambil kolom yang ditampilkan; tanggal kunjungan terakhir tetap dihitung melalui agregasi. Riwayat pemeriksaan tidak lagi menggabungkan tabel diagnosis yang tidak ditampilkan, sehingga satu kunjungan dengan beberapa diagnosis tidak menggandakan baris riwayat.

Respons HTML, CSS, JavaScript, JSON, XML, SVG, dan teks berukuran minimal 32 KiB dikompresi dengan gzip level cepat jika browser mendukungnya. Konten tetap identik setelah dekompresi; respons kecil, error, dan permintaan range dilewati.

Tabel `kunjungan_demo` menjadi sumber data kunjungan melalui view `latihan.kunjungan`. Nomor antrean dibuat otomatis dan unik per tanggal/poli; data kunjungan lama diberi nomor berdasarkan urutan pendaftaran. Data kunjungan lama yang memiliki No. RM akan ditautkan ke tabel pendamping `pasien`; karena skema awal tidak memiliki NIK atau data demografi lengkap, kolom tersebut dapat kosong untuk data lama, tetapi pendaftaran pasien baru tetap mewajibkan NIK 16 digit. Skrining baru dicatat ke `skrining_demo`; payload Patient, Encounter, Observation, dan MedicationRequest dipetakan secara eksplisit ke FHIR dan dicatat ke `fhir_mentah`.

`db/supabase_schema.sql` adalah sumber skema dan RLS Supabase. Jalankan ulang melalui SQL Editor setelah perubahan skema. Pemetaan lokal resep ke `MedicationRequest` merupakan pemetaan eksplisit; keberadaan tabel resep saja tidak otomatis menjadikan data itu FHIR.

## Batasan saat ini

- Mode SQLite lokal tidak meminta login dan tidak menerapkan pemisahan akses per peran; fitur login dan pembatasan peran berlaku pada mode Supabase. Mode lokal hanya untuk demo di komputer sendiri; jangan mengeksposnya ke jaringan publik atau menggunakannya dengan data pasien nyata.
- Portal Pasien tersedia pada mode Supabase setelah akun pasien dibuat dan dipasangkan secara manual melalui `latihan.pasien_auth`. Portal belum tersedia pada mode SQLite lokal dan integrasi Supabase aktif belum diuji tanpa kredensial proyek.
- Beberapa alur pada ekspor Figma belum seluruhnya memiliki fungsi backend; dashboard staf/dokter dan Portal Pasien tersedia dengan batasan peran.
- Supabase perlu konfigurasi dan migrasi proyek sendiri; koneksi langsung ke proyek belum dapat diverifikasi dari workspace ini.
- Prototipe belum diaudit untuk penggunaan klinis, keamanan produksi, pencadangan, atau pemulihan bencana.

## Jalankan pengujian

```bash
python -m pytest -q
```

## Struktur

- `app/models.py`: model domain dan penyimpanan SQLite
- `app/routes.py`: antarmuka web dan API REST
- `app/fhir.py`: klien FHIR R4 untuk endpoint resmi; halaman simulasi `/satusehat` tidak memanggil klien ini
- `tests/`: unit dan integration test
- `docs/`: artefak Modul 1-7
- `db/`: skrip DDL, data sintetis, view, dan audit lintas Modul SBD
- `db/supabase_schema.sql`: integrasi PostgreSQL Supabase untuk schema `latihan`, RLS, dan audit
- `docs/gabungan-modul-sbd.md`: integrasi seluruh Modul SBD
- `docs/gabungan-modul-imk.md`: persona, arsitektur, aksesibilitas, dan proses iterasi IMK
- `docs/portofolio-terpadu.md`: daftar artefak Demo/Fase 1-4

## Etika dan data

Gunakan hanya data sintetis. Jangan memuat NIK, nomor kartu, nama pasien nyata, token, atau kredensial ke repositori. Prototype ini belum menjalani audit keamanan/klinis dan tidak untuk pelayanan atau penyimpanan rekam medis nyata.
