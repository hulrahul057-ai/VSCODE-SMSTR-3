# Modul 1 - Lingkungan Kerja Tim dan Etika

## Konfigurasi proyek
- Repositori: dibuat sebagai workspace kelompok (buat private di GitHub).
- Branch utama: `main`.
- Alur: feature branch -> pull request -> review -> merge.
- Kredensial: `.env.example` digunakan; `.env` dan database SQLite diabaikan Git.

## Analisis risiko contoh
| Penyebab | Dampak | Mitigasi |
|---|---|---|
| Data nyata dimasukkan | Pelanggaran privasi | Validasi pola data sintetis dan kode R1-Rn |
| Kredensial ter-commit | Penyalahgunaan akun | `.gitignore`, review PR |
| Merge conflict | Kehilangan perubahan | Feature branch dan PR |

## Casus kegagalan
Sistem dapat gagal bukan hanya karena bug, tetapi juga perbedaan alur klinis, lack of safety, dan kegagalan pelatihan. Rancangan SiRaJa-RME memakai validasi, audit log, validasi lintas lapisan, serta review kebutuhan dengan pengguna.
