-- Pastikan invoice belum lunas yang masih memiliki item bertarif NULL
-- tetap diperbarui saat Admin melengkapi tarif, meskipun sudah ada pembayaran
-- parsial atau migrasi tagihan sebelumnya (total_bayar > 0).

create or replace function latihan.refresh_visit_billing(p_visit_id bigint)
returns void
language plpgsql
security definer
set search_path = latihan, public, pg_temp
as $$
declare
  invoice_row record;
  v_invoice_id bigint;
  line_total numeric;
  unpriced_count integer;
  paid_total numeric;
  last_payment record;
  next_status text;
  next_method text;
  paid_at timestamptz;
begin
  if coalesce(auth.jwt() -> 'app_metadata' ->> 'role', '') <> 'billing' then
    raise exception 'Hanya Kasir yang dapat memperbarui tagihan'
      using errcode = '42501';
  end if;

  select k.id_kunjungan, k.status, p.cara_bayar
    into invoice_row
  from latihan.kunjungan_demo k
  join latihan.pasien p on p.id = k.pasien_id
  where k.id_kunjungan = p_visit_id;

  if not found or invoice_row.status <> 'finished'
     or invoice_row.cara_bayar = 'BPJS' then
    return;
  end if;

  select bi.id, bi.status, bi.total_bayar
    into invoice_row
  from latihan.billing_invoices bi
  where bi.kunjungan_id = p_visit_id
  for update;
  if found then
    if invoice_row.status = 'lunas' or (
      invoice_row.total_bayar > 0
      and not exists (
        select 1 from latihan.billing_invoice_items ii
        where ii.invoice_id = invoice_row.id and ii.subtotal is null
      )
    ) then
      return;
    end if;
  end if;

  if not exists (
    select 1 from latihan.resep r
    join latihan.detail_resep d on d.resep_id = r.id
    where r.kunjungan_id = p_visit_id
  ) and not exists (
    select 1 from latihan.lab_orders lo
    where lo.kunjungan_id = p_visit_id and lo.status = 'selesai'
  ) and not exists (
    select 1 from latihan.pemeriksaan pm
    where pm.kunjungan_id = p_visit_id and btrim(coalesce(pm.tindakan, '')) <> ''
  ) then
    return;
  end if;

  insert into latihan.billing_invoices (kunjungan_id)
  values (p_visit_id)
  on conflict (kunjungan_id) do nothing;
  select id into v_invoice_id
  from latihan.billing_invoices
  where kunjungan_id = p_visit_id;

  insert into latihan.billing_payments
    (invoice_id, jumlah, metode, diterima_oleh, diterima_pada, legacy_tagihan_id)
  select v_invoice_id, t.jumlah_bayar,
         coalesce(t.metode_pembayaran, 'Tagihan lama'),
         'Migrasi tagihan resep',
         coalesce(t.waktu_bayar::timestamptz, now()),
         t.id
  from latihan.tagihan t
  join latihan.resep r on r.id = t.resep_id
  where r.kunjungan_id = p_visit_id
    and t.status = 'lunas'
    and t.jumlah_bayar > 0
  on conflict (legacy_tagihan_id) do nothing;

  delete from latihan.billing_invoice_items
  where billing_invoice_items.invoice_id = v_invoice_id;

  insert into latihan.billing_invoice_items
    (invoice_id, jenis, sumber_id, deskripsi, jumlah, harga_satuan, subtotal)
  select v_invoice_id, 'obat', d.id::text,
         concat_ws(' ', o.nama_obat, o.kekuatan),
         d.jumlah, o.harga_satuan, d.jumlah * o.harga_satuan
  from latihan.resep r
  join latihan.detail_resep d on d.resep_id = r.id
  join latihan.obat o on o.kode_obat = d.kode_obat
  where r.kunjungan_id = p_visit_id;

  insert into latihan.billing_invoice_items
    (invoice_id, jenis, sumber_id, deskripsi, jumlah, harga_satuan, subtotal)
  select v_invoice_id, 'laboratorium', lo.id::text,
         c.nama_pemeriksaan, 1, c.tarif, c.tarif
  from latihan.lab_orders lo
  join latihan.lab_test_catalog c on c.id = lo.test_id
  where lo.kunjungan_id = p_visit_id and lo.status = 'selesai';

  insert into latihan.billing_invoice_items
    (invoice_id, jenis, sumber_id, deskripsi, jumlah, harga_satuan, subtotal)
  select v_invoice_id, 'tindakan', pm.id::text,
         btrim(pm.tindakan), 1, tt.tarif, tt.tarif
  from latihan.pemeriksaan pm
  left join latihan.tarif_tindakan tt
    on tt.aktif and lower(btrim(tt.nama_tindakan)) = lower(btrim(pm.tindakan))
  where pm.kunjungan_id = p_visit_id and btrim(coalesce(pm.tindakan, '')) <> '';

  select coalesce(sum(subtotal), 0),
         count(*) filter (where subtotal is null)
    into line_total, unpriced_count
  from latihan.billing_invoice_items
  where billing_invoice_items.invoice_id = v_invoice_id;
  select coalesce(sum(jumlah), 0)
    into paid_total
  from latihan.billing_payments
  where billing_payments.invoice_id = v_invoice_id;
  select metode, diterima_pada
    into last_payment
  from latihan.billing_payments
  where billing_payments.invoice_id = v_invoice_id
  order by id desc
  limit 1;

  if unpriced_count > 0 then
    next_status := 'belum_bayar';
    next_method := null;
    paid_at := null;
  elsif line_total = 0 then
    next_status := 'lunas';
    next_method := 'Tanpa biaya';
    paid_at := now();
  elsif paid_total >= line_total then
    next_status := 'lunas';
    next_method := last_payment.metode;
    paid_at := last_payment.diterima_pada;
  else
    next_status := 'belum_bayar';
    next_method := null;
    paid_at := null;
  end if;

  update latihan.billing_invoices
  set total_tagihan = line_total,
      total_bayar = paid_total,
      status = next_status,
      metode_pembayaran = next_method,
      waktu_bayar = paid_at
  where id = v_invoice_id;
end;
$$;
revoke all on function latihan.refresh_visit_billing(bigint) from public;
grant execute on function latihan.refresh_visit_billing(bigint) to authenticated;
