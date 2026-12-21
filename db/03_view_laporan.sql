CREATE VIEW IF NOT EXISTS v_kunjungan_ringkas AS
SELECT k.id AS id_kunjungan,
       k.tanggal AS tgl_kunjungan,
       p.no_rm,
       p.nama,
       p.cara_bayar,
       pl.nama_poli,
       k.kode_poli,
       k.status
FROM kunjungan k
JOIN pasien p ON p.id = k.pasien_id
JOIN poli pl ON pl.kode_poli = k.kode_poli;
