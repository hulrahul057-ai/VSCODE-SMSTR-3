# Modul 6 - Pengujian dan Mutu

## Strategi pengujian
- Unit: validasi RM, NIK, tekanan sistolik, dan tanggal lahir.
- Integration: Flask test client dan database SQLite terisolasi.
- Sistem: alur pendaftaran -> kunjungan -> pemeriksaan.
- NFR: data sintetis, validasi rentang, HTTP 400/401.

## Jalankan
```bash
python -m pytest -v
```

## Model mutu ISO/IEC 25010
| Karakteristik | Ukuran |
|---|---|
| Kesesuaian fungsional | Acceptance criteria lulus |
| Keamanan | Input divalidasi; kredensial tidak di repo |
| Keandalan | Database uji terisolasi dan dipulihkan |
| Interoperabilitas | Payload `Patient` mengikuti bentuk FHIR |
| Keselamatan | Tekanan sistolik di luar 70-250 ditolak |
