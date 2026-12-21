# Modul 7 - Rilis, Demo, dan Pemeliharaan

## Rencana rilis
- Versi awal: `v1.0.0`
- Kenaikan patch: perbaikan validasi atau bug tanpa perubahan API
- Kenaikan minor: fitur kunjungan/pemeriksaan baru
- Kenaikan mayor: perubahan data atau API tidak kompatibel

## Risk register
| Risiko | Probabilitas | Dampak | Mitigasi |
|---|---:|---:|---|
| Data nyata masuk | 2 | 5 | Validasi data sintetis, `.gitignore`, review |
| Profil FHIR berubah | 3 | 4 | Adapter FHIR terpisah |
| Laptop demo gagal | 2 | 4 | Cadangan dan tangkapan layar |

## Retrospektif
- Liked: implementasi dan uji terintegrasi.
- Learned: validasi klinis membutuhkan nilai batas dan konversi NaN/Inf.
- Lacked: data real user belum tersedia sehingga role-play digunakan.
- Longed for: CI otomatis pada pull request.
