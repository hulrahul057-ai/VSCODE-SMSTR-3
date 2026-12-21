-- Data sintetis lintas RPL, SBD, dan IMK
INSERT OR IGNORE INTO poli VALUES
  ('UMU','Poli Umum',40),
  ('GIG','Poli Gigi',15),
  ('KIA','Poli KIA',20),
  ('LAN','Poli Lansia',20),
  ('GZI','Poli Gizi',10);

INSERT OR IGNORE INTO pasien
  (no_rm, nik, nama, tanggal_lahir, jenis_kelamin, cara_bayar, no_bpjs, alamat)
VALUES
  ('RM0000001','9999010101800001','Ahmad Fauzi (fiktif)','1980-01-01','LAKI-LAKI','BPJS','9999000000001','Alamat sintetis'),
  ('RM0000002','9999010101850002','Siti Aminah (fiktif)','1985-03-12','PEREMPUAN','BPJS','9999000000002','Alamat sintetis'),
  ('RM0000003','9999010101900003','Budi Santoso (fiktif)','1990-07-21','LAKI-LAKI','UMUM',NULL,'Alamat sintetis');

INSERT OR IGNORE INTO obat
  (kode_obat, nama_obat, kekuatan, satuan, stok)
VALUES
  ('OB001','Parasetamol','500 mg','tablet',500),
  ('OB002','Amoksisilin','500 mg','kapsul',300),
  ('OB003','Amlodipin','5 mg','tablet',200),
  ('OB004','Metformin','500 mg','tablet',250),
  ('OB005','Oralit','200 ml','sachet',100),
  ('OB006','Antasida','10 ml','tablet',150);
