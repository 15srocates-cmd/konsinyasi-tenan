# Web Admin Konsinyasi Tenan (versi uji coba)

Aplikasi web Flask + SQLite untuk mencoba alur konsinyasi sebelum dipindah ke PostgreSQL.

## Menjalankan

```powershell
cd web
python app.py --init
python app.py
```

Buka `http://127.0.0.1:5000`.

Data contoh otomatis dibuat saat database kosong: 4 Tenan (termasuk **Sukabakmi**), 18 produk SUKABAKMI + 4 barang uji lama (disembunyikan dari menu), stok awal, dan 1 penjualan contoh.

Reset data:

```powershell
python app.py --init --reset
```

Uji alur otomatis (akan menambah data contoh, jalankan setelah reset):

```powershell
python smoke_test.py
```

## Akses dari HP / perangkat lain

Secara default Flask hanya mendengar di `127.0.0.1`. Di `app.py` sudah diubah ke `0.0.0.0`, jadi perangkat lain dalam satu jaringan bisa mengakses.

1. Pastikan HP dan komputer terhubung ke **Wi-Fi yang sama**
2. Cari IP lokal komputer:

   ```powershell
   ipconfig
   ```

   Lihat baris **IPv4 Address** di adapter Wi-Fi/Ethernet, misalnya `192.168.1.10`

3. Jalankan aplikasi seperti biasa:

   ```powershell
   python app.py
   ```

4. Di browser HP, buka:

   ```
   http://192.168.1.10:5000
   ```

   (ganti dengan IP komputer Anda)

Jika tidak bisa diakses, izinkan Python lewat Windows Firewall saat popup muncul, atau jalankan PowerShell sebagai Administrator:

```powershell
New-NetFirewallRule -DisplayName "Konsinyasi Flask 5000" -Direction Inbound -Protocol TCP -LocalPort 5000 -Action Allow
```

> `debug=True` hanya untuk pengembangan. Jangan ekspos ke internet publik. Untuk akses dari luar jaringan, gunakan server produksi (Waitress) + HTTPS + login.

## Yang bisa dicoba

1. **Tenan** — alur lengkap: **Tambah Tenan** → **Input Barang** → daftar **Barang Milik Tenan**. Kode barang otomatis `PREFIX-001`, `PREFIX-002`, … per Tenan; model B/A dan komisi persen/tetap diisi langsung saat input barang. Untuk mengubah aturan, klik **Edit / Aturan** pada barang yang bersangkutan. Juga tersedia **Atur Periode Pembayaran** dan popup **Edit** Tenan. Tenan tidak memiliki kesepakatan model/komisi.
2. **Kesepakatan Barang** — bukan lagi sub-tab; aturan berada langsung pada barang dan diubah lewat tombol **Edit / Aturan** di menu Tenan. URL lama `/kesepakatan-barang` masih diterima. Aturan lama diarsipkan saat diubah.
3. **Barang Titipan** — hanya menampilkan daftar barang yang sudah ada. Untuk menambah atau mengedit barang, gunakan menu **Tenan**.
4. **Penerimaan** — role `tenan` mengajukan titipan masuk berstatus `PENDING`; wajib memilih barang yang sudah ada (tidak ada input barang baru); stok bertambah setelah admin menyetujui di Dashboard (mutasi `TERIMA`)
5. **Penjualan** — halaman laporan/analitik saja; kartu input **Catat Penjualan** tidak ditampilkan. Input transaksi dilakukan di menu **Kasir**. Tersedia filter waktu (hari ini / 7 hari / 30 hari / rentang sendiri), ringkasan subtotal penjualan, daftar **Barang Paling Banyak Terjual** (diurutkan dari qty), grafik penjualan **per jam** (agregat lintas hari) dan **per hari**, serta riwayat penjualan. Semua grafik memakai subtotal `qty × harga jual`, bukan total akhir nota.
6. **Retur** — hanya menampilkan form dan riwayat **Retur ke Tenan** (barang tak laku/expired). Form dan riwayat retur konsumen tidak ditampilkan di menu ini; data retur konsumen lama tetap dipakai laporan harian Tenan.
7. **Settlement** — rekap per periode, ringkasan + drill-down per barang, status `DRAFT → DISETUJUI → DIBAYAR`
8. **Dashboard** — kartu **Menunggu Validasi** untuk admin (approve/reject pengajuan Tenan), grafik pendapatan 7 hari terakhir (pendapatan toko vs penjualan), hutang per Tenan, settlement jatuh tempo; stok titipan tidak ditampilkan di dashboard
9. **Laporan Harian Tenan** — `/portal/laporan-harian`: daftar barang habis, reject/rusak/ditolak, dan expired menurut tanggal; hanya data Tenan yang sedang login

## Login & Kewenangan

Semua halaman memerlukan login. Akun contoh (dibuat otomatis saat reset):

| Username | Password | Role | Kewenangan |
|---|---|---|---|
| `admin` | `admin123` | admin | Semua menu, termasuk Tenan (input barang + Edit / Aturan), Penerimaan, Settlement, User |
| `kasir` | `kasir123` | kasir | Dashboard, Barang (lihat), Penjualan, Kasir, Retur ke Tenan |
| `manajer` | `manajer123` | manajer | Dashboard, Barang/Penjualan/Retur (lihat), Settlement |
| `tenan1` | `tenan123` | tenan | Pengisi + pemilik data **Sukabakmi**: Input Titipan, Portal, Laporan Harian |
| `tenan2` | `tenan123` | tenan | Pengisi + pemilik data Sari Dagang |

Tambah user: menu **User** (hanya admin). User tenan wajib dihubungkan ke salah satu Tenan. Password bisa diubah sendiri lewat menu **Profil**.

### Hak akses bisa diatur admin

Menu **Hak Akses** (khusus admin) berisi matriks fitur × role. Admin bisa mencentang/menghapus centang setiap fitur untuk role admin, kasir, manajer, dan tenan. Perubahan langsung dipakai oleh navigasi dan pengecekan route.

- Hak `User` dan `Hak Akses` untuk **admin selalu aktif** agar admin tidak mengunci diri sendiri
- Role `tenan` tetap diarahkan ke `/portal` saat login, tetapi bisa membuka **Input Titipan** dan **Laporan Harian**; datanya dibatasi otomatis berdasarkan `tenan_id`
- Hak `validasi.view` dan `validasi.edit` untuk admin selalu aktif; Waiting Room tidak dibuat halaman terpisah, melainkan kartu **Menunggu Validasi** di Dashboard admin
- Contoh: cabut centang `kasir.use` pada role kasir → kasir langsung tidak bisa membuka menu Kasir
- Jika `dashboard.view` dicabut, membuka `/` tidak menyebabkan redirect berulang; aplikasi otomatis mengarahkan ke menu pertama yang masih aktif (misalnya `/kasir`). Jika tidak ada menu aktif, muncul halaman **Akses Ditolak** berisi tautan logout/profil.

> `app.secret_key` bisa di-set lewat environment variable `KONSINYASI_SECRET_KEY`. Nilai bawaan hanya untuk uji coba; wajib diganti sebelum dipakai produksi.

## Alur Pengisi Tenan & Validasi Admin

1. Login sebagai `tenan1`, buka **Input Titipan**.
2. Tenan tidak bisa memilih Tenan lain; form hanya menampilkan barang milik Tenan yang bersangkutan. Isi nomor nota, barang, qty, expired (opsional), dan catatan. Barang baru dibuat terlebih dahulu lewat menu **Tenan → Input Barang**, bukan lewat Penerimaan.
3. Pengajuan tersimpan berstatus `PENDING`. **Stok belum berubah.**
4. Login sebagai `admin`, buka **Dashboard**. Kartu **Menunggu Validasi** berisi semua pengajuan.
5. Klik **Setujui** → status `DISETUJUI`, stok bertambah lewat mutasi `TERIMA`; barang yang diusulkan ikut aktif. Atau isi alasan lalu **Tolak** → status `DITOLAK`, stok tidak berubah dan barang usulan tetap nonaktif (bisa diajukan ulang).
6. Riwayat di halaman Penerimaan menampilkan status dan alasan penolakan.

Data lama yang sudah ada otomatis dianggap `DISETUJUI` saat migrasi, supaya stok lama tidak berubah.

## Laporan Harian Tenan

Buka **Laporan Harian** dari Portal Tenan atau nav atas. Pilih tanggal, lalu lihat:

- **Barang habis**: dihitung dari `mutasi_titipan` sampai tanggal tersebut
- **Barang reject/rusak/ditolak**: pengajuan `DITOLAK` + retur konsumen `tidak_bisa_dijual` + retur ke Tenan
- **Barang expired**: `expired` pada batch penerimaan atau master barang yang ≤ tanggal laporan

## Fitur Kasir (alur bergaya Youtap POS)

Buka menu **Kasir**. Layar dibagi tiga bagian:

1. **Daftar Produk / Input Manual** (kiri)
   - Tab **Daftar Produk**: grid produk + filter kategori (Semua, Suka, Makanan, Minuman) + kolom cari
   - Tab **Input Manual**: cari barang lewat kode/nama dalam bentuk tabel — karena aplikasi ini tanpa barcode, semua input memang dilakukan manual
   - Klik produk (atau tombol `+`) untuk menambah ke pesanan
2. **Detail Pesanan** (tengah)
   - Qty bisa diubah dengan tombol `−` / `+`, harga default bisa diubah
   - Tombol **Add Charge or Discount** untuk diskon atau biaya tambahan
   - Ringkasan: Subtotal → Diskon → Biaya tambahan → **Total**
   - Tombol besar **BAYAR** membuka layar konfirmasi pembayaran
3. **Kode QRIS** (kanan)
   - Panel QRIS manual: pelanggan scan, kasir konfirmasi pembayaran secara manual

Alur lengkap:

- Pilih produk → periksa Detail Pesanan → tekan **BAYAR** → pilih **Tunai / Transfer / QRIS manual** → **Simpan Transaksi** → halaman struk
- **Nama kasir diambil otomatis dari akun yang login** (tidak bisa diubah; input manual diabaikan server)
- Kembalian dihitung otomatis untuk tunai; untuk transfer/QRIS uang diterima = total
- Struk **tidak langsung dicetak** — ada tombol **Cetak Struk** (bisa disimpan sebagai PDF lewat browser)
- Diskon/biaya tambahan tersimpan di `penjualan` (`diskon`, `charge`, `total_akhir`) dan tampil di struk. Komisi/settlement tetap dihitung dari harga barang sebelum diskon, sesuai aturan barang saat transaksi.

> Catatan: ini meniru **alur** kasir Youtap POS (pilih produk → keranjang → charge/discount → bayar → struk), bukan tampilan persis aplikasi mobile-nya. QRIS tetap manual, tanpa payment gateway.

## Mengedit nama barang

1. Login sebagai **admin** (atau role lain yang diberi hak `barang.edit` oleh admin)
2. Buka menu **Barang Titipan**
3. Klik tombol **Edit** di baris barang yang ingin diubah
4. Ubah kolom **Nama barang** (bisa juga kode, harga acuan, harga jual, expired, dan centangan aktif)
5. Klik **Simpan Perubahan**

Tenan sengaja tidak bisa diubah di form edit supaya riwayat penjualan lama tidak berpindah ke Tenan lain. Kode barang bisa diubah asalkan tetap unik dalam Tenan yang sama.

Perubahan nama/harga langsung dipakai kasir untuk transaksi berikutnya. Transaksi yang sudah lalu tetap menyimpan data barang saat transaksi terjadi (`penjualan_item`), jadi laporan lama tidak berubah.

> Barang yang dinonaktifkan hilang dari daftar kasir tetapi datanya tetap tersimpan.

Endpoint `/kasir` menerima JSON, jadi nanti bisa dipakai ulang oleh aplikasi mobile.

## Daftar Menu SUKABAKMI (Tenan Sukabakmi)

| Kode | Produk | Harga jual |
|---|---|---:|
| SBK-001 | Suka Chili Oil | 22.000 |
| SBK-002 | Suka Laksa | 25.000 |
| SBK-003 | Suka Maka | 25.000 |
| SBK-004 | Suka Original Jamur/Rebus | 19.000 |
| SBK-005 | Bakso Rebus | 19.000 |
| SBK-006 | Pangsit Rebus (2 pcs) | 5.000 |
| SBK-007 | Bakso Goreng | 7.000 |
| SBK-008 | Lumpia Kulit Tahu Ayam | 20.000 |
| SBK-009 | Lumpia Kulit Tahu Udang | 20.000 |
| SBK-010 | Siomay Ayam | 20.000 |
| SBK-011 | Siomay Noki | 20.000 |
| SBK-012 | Siomay Udang | 20.000 |
| SBK-013 | Siomay Cumi | 20.000 |
| SBK-014 | Siomay Kepiting | 20.000 |
| SBK-015 | Hakau | 20.000 |
| SBK-016 | Hlaitkau | 20.000 |
| SBK-017 | Ajk Minekar | 5.000 |
| SBK-018 | Liang Tea | 10.000 |

Harga acuan Tenan diisi otomatis ≈60% dari harga jual. Komisi Sukabakmi: **Model B, 20% dari harga jual** per barang, settlement mingguan. Seed baru menyetel `SBK-018` = 15% sebagai contoh aturan yang berbeda dalam satu Tenan; database lama hasil migrasi tetap memakai 20%.

## Batasan versi uji coba

- Satu nota penerimaan = satu jenis barang
- Tanpa barcode (cari barang lewat kode/nama)
- Satu lokasi
- Mobile belum dibuat
- Expired baru disimpan, belum ada notifikasi otomatis

## Pindah ke PostgreSQL

Skema produksi ada di `../schema.sql`. Logika bisnis di `app.py` sudah mengikuti skema tersebut.

Yang perlu diubah saat migrasi:

| Bagian | SQLite (dev) | PostgreSQL (produksi) |
|---|---|---|
| Koneksi | `sqlite3.connect(DB_PATH)` | `psycopg.connect(...)` |
| Placeholder | `?` | `%s` |
| UUID | `uuid.uuid4()` dari Python | `gen_random_uuid()` atau tetap dari Python |
| Waktu | `CURRENT_TIMESTAMP` (TEXT) | `TIMESTAMPTZ` |
| Enum | `CHECK (...)` | `CREATE TYPE ... AS ENUM` |
| `updated_at` | trigger SQLite | trigger PL/pgSQL |

Query, formula komisi, dan hampir seluruh struktur tabel sudah identik.

## Catatan penting

- `hutang per unit = harga_jual - komisi_per_unit`
  - Model B → `komisi_per_unit` = komisi sesuai aturan barang
  - Model A → `komisi_per_unit` = margin (`harga_jual - harga_acuan`)
- Periode settlement & jatuh tempo tetap per Tenan; model/komisi per barang
- `stok_titipan` bukan sumber kebenaran; `mutasi_titipan` adalah ledger-nya
- Retur setelah settlement tidak mengubah settlement lama

## Sinkronisasi GitHub

Repo Git sudah disiapkan di folder induk (`D:\OneDrive\Documents\Default Project`) dengan branch `main`.

```powershell
cd "D:\OneDrive\Documents\Default Project"
powershell -ExecutionPolicy Bypass -File .\sync-github.ps1 -Pesan "Ringkasan perubahan"
```

Script itu otomatis menjalankan `git add`, `git commit`, lalu `git push origin main` (jika remote `origin` sudah terhubung). File `web/konsinyasi.db` sengaja dikecualikan oleh `.gitignore` karena berisi data nyata dan hak akses user.

## Deploy ke Render (akses internet dari GitHub)

File `render.yaml` sudah disiapkan di folder induk. Caranya:

1. Login/daftar di https://dashboard.render.com memakai akun GitHub
2. Pilih **New + → Blueprint**
3. Hubungkan repository `konsinyasi-tenan`
4. Render akan membaca `render.yaml` dan membuat web service otomatis
5. Setelah deploy selesai, buka URL yang muncul, misalnya `https://konsinyasi-tenan.onrender.com`
6. Login memakai akun contoh `admin` / `admin123`

Setiap kali kode di-push ke `main`, Render otomatis deploy ulang.

Catatan:

- `KONSINYASI_SECRET_KEY` dibuat otomatis oleh Render (nilai acak).
- Database `konsinyasi.db` tidak ikut repo; saat deploy pertama Render membuat data contoh otomatis. Karena filesystem free plan tidak permanen, data akan kembali ke seed setelah deploy ulang — ini disengaja untuk kebutuhan demo/feedback.
- Free plan Render tidak aktif setelah beberapa menit tidak dipakai; request pertama setelah itu bisa memakan waktu ±30 detik.
- Untuk penyimpanan data permanen, nanti perlu persistent disk atau migrasi ke PostgreSQL.

## Alternatif tanpa kartu kredit: PythonAnywhere

Kalau tidak ingin memasukkan kartu di Render, gunakan PythonAnywhere. Panduan lengkap ada di `../PYTHONANYWHERE.md`. File `web/wsgi.py` dan `update-pythonanywhere.sh` sudah disiapkan agar aplikasi bisa langsung dijalankan dan di-update dari GitHub.

## Cara paling cepat: akses internet sementara

Dari folder induk jalankan:

```powershell
powershell -ExecutionPolicy Bypass -File .\jalankan-internet.ps1
```

Script menyalakan Flask lalu membuka Cloudflare Tunnel. Salin URL `https://xxxx.trycloudflare.com` yang muncul di jendela `cloudflared`, lalu kirim ke klien. URL ini sementara dan berubah setiap tunnel dijalankan ulang; laptop harus tetap menyala.
