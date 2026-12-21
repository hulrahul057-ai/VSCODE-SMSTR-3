# Modul 5 - API RESTful dan FHIR

## Endpoint aplikasi
| Metode | URI | Tujuan | Respons |
|---|---|---|---|
| GET | `/` | Dashboard | 200 |
| GET/POST | `/pasien` | Pendaftaran pasien | 200/302 |
| GET/POST | `/kunjungan` | Membuat kunjungan | 200/302 |
| GET/POST | `/pemeriksaan` | SOAP | 200/302 |
| POST | `/api/patients` | Membuat resource Patient dengan data sintetis | 201/400 |

## Contoh payload Patient
```json
{
  "resourceType": "Patient",
  "identifier": {
    "system": "https://example.test/rm",
    "value": "RM0000001"
  }
}
```

Server mock dijalankan dengan:

```bash
python mock_fhir.py
```
