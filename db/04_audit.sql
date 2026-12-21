CREATE TRIGGER IF NOT EXISTS trg_audit_pemeriksaan_update
AFTER UPDATE ON pemeriksaan
FOR EACH ROW
BEGIN
  INSERT INTO audit_log
    (pengguna, aksi, tabel_tujuan, nilai_lama, nilai_baru, waktu)
  VALUES
    ('aplikasi', 'UPDATE', 'pemeriksaan',
     OLD.subjektif || '|' || OLD.assessment || '|' || OLD.plan,
     NEW.subjektif || '|' || NEW.assessment || '|' || NEW.plan,
     datetime('now'));
END;
