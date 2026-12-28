-- Add patient birthplace and contact fields without changing existing records or relations.
alter table latihan.pasien
  add column if not exists tempat_lahir text not null default '',
  add column if not exists no_telepon text not null default '';
