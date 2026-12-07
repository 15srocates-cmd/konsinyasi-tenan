from datetime import date, timedelta

from app import (
    DEFAULT_ACCESS, PERMISSIONS, ROLES, app,
    catat_penerimaan, catat_penjualan, filter_waktu_penjualan,
    get_db, ringkasan_penjualan, today,
)

client = app.test_client()

# --- Login sebagai admin ---
res = client.post("/login", data={"username": "admin", "password": "admin123"})
print("POST login admin ->", res.status_code)
assert res.status_code == 302

pages = [
    "/", "/tenan", "/kesepakatan-barang", "/barang", "/penerimaan", "/penjualan",
    "/kasir", "/retur", "/settlement", "/users", "/hak-akses", "/profil",
]
for page in pages:
    res = client.get(page)
    print(f"GET {page:14} -> {res.status_code}")
    assert res.status_code == 200, page

res = client.get("/retur")
print("GET /retur hanya Retur ke Tenan ->", res.status_code)
assert b"Retur ke Tenan" in res.data
assert b"Retur Konsumen" not in res.data
assert b'name="penjualan_item_id"' not in res.data

res = client.get("/")
print("Dashboard: stok titipan hilang, grafik pendapatan tampil")
assert b"Stok titipan" not in res.data
assert b"Pendapatan per hari" in res.data
assert b"grafik-batang pendapatan" in res.data

with app.app_context():
    db = get_db()
    tenan = {r["kode_prefix"]: r for r in db.execute("SELECT * FROM tenan")}
    barang = {r["kode"]: r for r in db.execute("SELECT * FROM barang_titipan")}
    print("Tenan:", list(tenan))
    print("Barang:", list(barang))
    aturan_sbk_001 = db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1""",
        (barang["SBK-001"]["id"],),
    ).fetchone()
    aturan_sbk_018 = db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1""",
        (barang["SBK-018"]["id"],),
    ).fetchone()
    print("Aturan SBK-001:", dict(aturan_sbk_001))
    print("Aturan SBK-018:", dict(aturan_sbk_018))
    assert aturan_sbk_001["model"] == "B"
    assert aturan_sbk_001["tipe_komisi"] == "persen"
    assert aturan_sbk_001["nilai_komisi"] == 20
    # Dua barang dalam Tenan yang sama boleh punya komisi berbeda.
    assert aturan_sbk_018["nilai_komisi"] == 15

# --- Edit nama barang ---
bid_edit = barang["SBK-001"]["id"]
res = client.get(f"/barang/{bid_edit}/edit")
print("GET edit barang ->", res.status_code)
assert res.status_code == 200
res = client.post(
    f"/barang/{bid_edit}/edit",
    data={
        "kode": "SBK-001",
        "nama": "Suka Chili Oil Original",
        "harga_acuan": "13000",
        "harga_jual": "22000",
        "expired": "",
        "aktif": "1",
    },
    follow_redirects=True,
)
print("POST edit barang ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    diedit = db.execute("SELECT * FROM barang_titipan WHERE id = ?", (bid_edit,)).fetchone()
    assert diedit["nama"] == "Suka Chili Oil Original", diedit["nama"]
# Kembalikan nama semula
client.post(
    f"/barang/{bid_edit}/edit",
    data={
        "kode": "SBK-001", "nama": "Suka Chili Oil",
        "harga_acuan": "13000", "harga_jual": "22000",
        "expired": "", "aktif": "1",
    },
)

# --- Edit Tenan lewat popup pada daftar Tenan ---
tid_sd = tenan["SD"]["id"]
res = client.get("/tenan")
print("GET /tenan memuat popup edit ->", res.status_code)
assert res.status_code == 200
assert b"modal-edit-tenan" in res.data and b"bukaEditTenan" in res.data
assert b"Nama Bank" in res.data and b"edit-bank" in res.data
assert b"Atur Periode Pembayaran" in res.data
assert b"Input Barang Titipan" in res.data
assert b"Barang Milik Tenan" in res.data
assert b"Edit / Aturan" in res.data
assert b"tab-kesepakatan" not in res.data
assert b'name="barang_id"' not in res.data
assert b'name="dari"' in res.data
assert b'id="input-kode"' in res.data and b"readonly" in res.data
assert b'id="input-model"' in res.data
assert b'id="input-tipe"' in res.data
assert b'id="input-nilai"' in res.data
assert b"data-kode-berikutnya" in res.data

form_tambah = res.data.split(b"<h2>Tambah Tenan</h2>", 1)[1].split(b"</form>", 1)[0]
form_edit = res.data.split(b'id="modal-edit-tenan"', 1)[1].split(b"<script>", 1)[0]
assert b'name="model"' not in form_tambah, "Tambah Tenan tidak boleh mengatur model/komisi"
assert b'name="model"' not in form_edit, "Edit Tenan tidak boleh mengatur model/komisi"

res = client.get("/barang")
print("GET /barang hanya daftar ->", res.status_code)
assert res.status_code == 200
assert b"Daftar Barang Titipan" in res.data
assert b"Tambah Barang Titipan" not in res.data
assert b'name="tenan_id"' not in res.data

# Input barang dari tab Tenan: kode otomatis & kesepakatan ikut tersimpan.
res = client.post(
    "/barang",
    data={
        "dari": "tenan",
        "tenan_id": tenan["SBK"]["id"],
        "nama": "Barang Uji Alur Tenan",
        "harga_acuan": "3000",
        "harga_jual": "5000",
        "model": "B",
        "tipe_komisi": "tetap",
        "nilai_komisi": "1500",
    },
)
print("POST input barang dari Tenan ->", res.status_code, res.headers.get("Location"))
assert res.status_code == 302
assert res.headers["Location"].endswith("/tenan")

with app.app_context():
    db = get_db()
    otomatis = db.execute(
        "SELECT * FROM barang_titipan WHERE nama = ?", ("Barang Uji Alur Tenan",)
    ).fetchone()
    print("Kode barang otomatis:", otomatis["kode"])
    assert otomatis["kode"] == "SBK-019", otomatis["kode"]
    aturan_awal = db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1""",
        (otomatis["id"],),
    ).fetchone()
    assert aturan_awal["model"] == "B"
    assert aturan_awal["tipe_komisi"] == "tetap"
    assert aturan_awal["nilai_komisi"] == 1500
bid_atur = otomatis["id"]

# URL lama /kesepakatan-barang tetap diterima dan kembali ke Tenan.
res = client.post(
    "/kesepakatan-barang",
    data={
        "dari": "tenan",
        "barang_id": bid_atur,
        "model": "B",
        "tipe_komisi": "persen",
        "nilai_komisi": "25",
    },
)
print("POST kesepakatan URL lama ->", res.status_code, res.headers.get("Location"))
assert res.status_code == 302
assert res.headers["Location"].endswith("/tenan")

with app.app_context():
    db = get_db()
    tsd = db.execute("SELECT * FROM tenan WHERE id = ?", (tid_sd,)).fetchone()
    ksd = db.execute(
        """SELECT * FROM kesepakatan_tenan
           WHERE tenan_id = ? AND aktif = 1""",
        (tid_sd,),
    ).fetchone()
    edit_lama = {
        "kode_prefix": tsd["kode_prefix"],
        "nama": tsd["nama"],
        "kontak": tsd["kontak"] or "",
        "nama_bank": tsd["nama_bank"] or "",
        "rekening": tsd["rekening"] or "",
        "periode_settlement": ksd["periode_settlement"] if ksd else "mingguan",
        "cutoff": ksd["cutoff"] if ksd else "minggu",
        "jatuh_tempo": ksd["jatuh_tempo"] if ksd else "senin",
    }
edit_baru = {
    "kode_prefix": "SDX",
    "nama": "Sari Dagang (ubah)",
    "kontak": "0812-0000-0000",
    "nama_bank": "Mandiri",
    "rekening": "777888",
    "periode_settlement": "bulanan",
    "cutoff": "akhir_bulan",
    "jatuh_tempo": "tanggal 5",
}
res = client.post(
    f"/tenan/{tid_sd}/edit", data=edit_baru, follow_redirects=True
)
print("POST edit Tenan lewat popup ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    diedit = db.execute("SELECT * FROM tenan WHERE id = ?", (tid_sd,)).fetchone()
    kes = db.execute(
        "SELECT * FROM kesepakatan_tenan WHERE tenan_id = ? AND aktif = 1", (tid_sd,)
    ).fetchone()
    bg = db.execute(
        "SELECT kode FROM barang_titipan WHERE id = ?", (barang["SD-001"]["id"],)
    ).fetchone()
    print("Tenan setelah edit:", dict(diedit))
    print("Kesepakatan setelah edit:", dict(kes))
    assert diedit["kode_prefix"] == "SDX"
    assert diedit["nama"] == "Sari Dagang (ubah)"
    assert diedit["kontak"] == "0812-0000-0000"
    assert diedit["nama_bank"] == "Mandiri"
    assert diedit["rekening"] == "777888"
    assert bg["kode"] == "SDX-001", bg["kode"]
    assert kes["periode_settlement"] == "bulanan"
    assert kes["cutoff"] == "akhir_bulan"
    assert kes["jatuh_tempo"] == "tanggal 5"
# Kembalikan data semula
client.post(f"/tenan/{tid_sd}/edit", data=edit_lama)

# --- Tambah Tenan: prefix otomatis dari huruf pertama tiap kata nama ---
res = client.get("/tenan")
assert b"tambah-nama" in res.data and b"dieditManual" in res.data
assert b'name="nama_bank"' in res.data
res = client.post(
    "/tenan",
    data={
        "nama": "Mitra Niaga Utama",
        "kode_prefix": "",
        "kontak": "0813-0000-0000",
        "nama_bank": "BNI",
        "rekening": "999123",
    },
    follow_redirects=True,
)
print("POST tambah Tenan dengan prefix otomatis ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    tenan_baru = db.execute(
        "SELECT * FROM tenan WHERE nama = ?", ("Mitra Niaga Utama",)
    ).fetchone()
    print("Tenan baru:", dict(tenan_baru))
    assert tenan_baru["kode_prefix"] == "MNU", tenan_baru["kode_prefix"]
    assert tenan_baru["nama_bank"] == "BNI"
    assert tenan_baru["rekening"] == "999123"

# Prefix yang diisi manual tetap dipakai.
res = client.post(
    "/tenan",
    data={"nama": "CV Dolan Raya", "kode_prefix": "DOL"},
    follow_redirects=True,
)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    manual = db.execute(
        "SELECT * FROM tenan WHERE nama = ?", ("CV Dolan Raya",)
    ).fetchone()
    assert manual["kode_prefix"] == "DOL"

# --- Aturan model/komisi berbeda per barang ---
res = client.get("/kesepakatan-barang")
print("GET /kesepakatan-barang ->", res.status_code)
assert res.status_code == 200
assert b"Aturan Aktif per Barang" in res.data

res = client.post(
    "/kesepakatan-barang",
    data={
        "barang_id": barang["SBK-001"]["id"],
        "model": "B",
        "tipe_komisi": "tetap",
        "nilai_komisi": "1000",
    },
    follow_redirects=True,
)
print("POST aturan barang SBK-001 ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    aturan_aktif = db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1""",
        (barang["SBK-001"]["id"],),
    ).fetchall()
    print("Aturan SBK-001 setelah diubah:", [dict(a) for a in aturan_aktif])
    assert len(aturan_aktif) == 1
    assert aturan_aktif[0]["tipe_komisi"] == "tetap"
    assert aturan_aktif[0]["nilai_komisi"] == 1000
    versi_lama = db.execute(
        "SELECT COUNT(*) FROM kesepakatan_barang WHERE barang_id = ?",
        (barang["SBK-001"]["id"],),
    ).fetchone()[0]
    assert versi_lama >= 2, "Aturan lama harus diarsipkan, bukan ditimpa"

# Tambah barang baru membawa aturan sendiri, kode tetap otomatis.
res = client.post(
    "/barang",
    data={
        "tenan_id": tenan["SBK"]["id"],
        "nama": "Barang Uji Aturan",
        "harga_acuan": "5000",
        "harga_jual": "10000",
        "expired": "",
        "model": "A",
        "tipe_komisi": "tetap",
        "nilai_komisi": "0",
    },
    follow_redirects=True,
)
print("POST tambah barang dengan aturan A ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    b_rule = db.execute(
        "SELECT * FROM barang_titipan WHERE nama = ?", ("Barang Uji Aturan",)
    ).fetchone()
    print("Kode barang aturan A:", b_rule["kode"])
    assert b_rule["kode"] == "SBK-020", b_rule["kode"]
    a_rule = db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1""",
        (b_rule["id"],),
    ).fetchone()
    assert a_rule and a_rule["model"] == "A"

# --- Jual Model B, komisi tetap ---
res = client.post(
    "/penjualan",
    data={
        "nomor": "JUAL-SMOKE-001",
        "tanggal": date.today().isoformat(),
        "kasir": "Tester",
        "barang_1": barang["MN-001"]["id"],
        "qty_1": "5",
        "harga_1": "12000",
    },
    follow_redirects=True,
)
print("POST penjualan ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    jual = db.execute("SELECT * FROM penjualan WHERE nomor='JUAL-SMOKE-001'").fetchone()
    print("Penjualan:", dict(jual))
    assert jual["total_penjualan"] == 60000
    assert jual["total_komisi"] == 10000
    pi = db.execute(
        "SELECT * FROM penjualan_item WHERE penjualan_id=?", (jual["id"],)
    ).fetchone()
    print("Item:", dict(pi))
    assert pi["hutang_per_unit_saat_jual"] == 10000

# --- Retur konsumen, masih bisa dijual ---
res = client.post(
    "/retur",
    data={
        "jenis_form": "konsumen",
        "penjualan_item_id": pi["id"],
        "qty": "2",
        "kondisi": "bisa_dijual",
        "alasan": "Salah kirim",
        "tanggal": date.today().isoformat(),
    },
    follow_redirects=True,
)
print("POST retur konsumen ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    rki = db.execute("SELECT * FROM retur_konsumen_item").fetchone()
    print("Koreksi:", dict(rki))
    assert rki["koreksi_hutang"] == -20000
    assert rki["koreksi_komisi"] == -4000

# --- Settlement mingguan ---
awal = date.today() - timedelta(days=date.today().weekday())
res = client.post(
    "/settlement",
    data={
        "tenan_id": tenan["MN"]["id"],
        "periode_awal": awal.isoformat(),
        "periode_akhir": date.today().isoformat(),
    },
    follow_redirects=True,
)
print("POST settlement ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    s = db.execute("SELECT * FROM settlement ORDER BY created_at DESC LIMIT 1").fetchone()
    print("Settlement:", dict(s))
    assert s["total_penjualan"] == 60000
    assert s["total_komisi"] == 10000
    assert s["total_koreksi"] == -20000
    assert s["total_bayar"] == 30000
    sid = s["id"]
    items = db.execute("SELECT * FROM settlement_item").fetchall()
    print("Settlement item:", [dict(i) for i in items])

res = client.get(f"/settlement/{sid}")
print("GET detail settlement ->", res.status_code)
assert res.status_code == 200

for status in ("DISETUJUI", "DIBAYAR"):
    res = client.post(f"/settlement/{sid}/status", data={"status": status})
    print(f"POST status {status} ->", res.status_code)
    assert res.status_code == 302

# --- Jual Model A (margin dari harga acuan) ---
res = client.post(
    "/penjualan",
    data={
        "nomor": "JUAL-SMOKE-002",
        "tanggal": date.today().isoformat(),
        "kasir": "Tester",
        "barang_1": barang["BJ-001"]["id"],
        "qty_1": "2",
        "harga_1": "12000",
    },
    follow_redirects=True,
)
print("POST penjualan Model A ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    jual_a = db.execute(
        "SELECT * FROM penjualan WHERE nomor='JUAL-SMOKE-002'"
    ).fetchone()
    print("Penjualan Model A:", dict(jual_a))
    assert jual_a["total_penjualan"] == 24000
    assert jual_a["total_komisi"] == 6000
    item_a = db.execute(
        "SELECT * FROM penjualan_item WHERE penjualan_id=?", (jual_a["id"],)
    ).fetchone()
    assert item_a["model_saat_jual"] == "A"
    assert item_a["komisi_per_unit_saat_jual"] == 3000
    assert item_a["hutang_per_unit_saat_jual"] == 9000

# --- Kasir: tunai dengan kembalian ---
res = client.post(
    "/kasir",
    json={
        "items": [{"barang_id": barang["SBK-001"]["id"], "qty": 2, "harga_jual": 22000}],
        "kasir": "Nama yang Diabaikan",
        "metode_bayar": "tunai",
        "uang_diterima": 50000,
        "diskon": 2000,
        "charge": 3000,
    },
)
print("POST kasir ->", res.status_code)
data = res.get_json()
assert data and data["ok"], data
kid = data["id"]

res = client.get(f"/struk/{kid}")
print("GET struk ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    k = db.execute("SELECT * FROM penjualan WHERE id = ?", (kid,)).fetchone()
    print("Kasir:", dict(k))
    assert k["total_penjualan"] == 44000
    assert k["diskon"] == 2000
    assert k["charge"] == 3000
    assert k["total_akhir"] == 45000
    assert k["uang_diterima"] == 50000
    assert k["kembalian"] == 5000
    assert k["metode_bayar"] == "tunai"
    assert k["kasir"] == "Administrator", k["kasir"]
    ki = db.execute(
        "SELECT * FROM penjualan_item WHERE penjualan_id = ?", (kid,)
    ).fetchone()
    assert ki["model_saat_jual"] == "B"
    assert ki["komisi_per_unit_saat_jual"] == 1000
    assert ki["hutang_per_unit_saat_jual"] == 21000

res = client.get("/kasir")
print("GET /kasir alur baru ->", res.status_code)
assert res.status_code == 200
assert b"Daftar Produk" in res.data
assert b"Input Manual" in res.data
assert b"Detail Pesanan" in res.data
assert b"Kode QRIS" in res.data
assert b"Add Charge or Discount" in res.data

# --- Analitik tab Penjualan ---
res = client.get("/penjualan")
print("GET /penjualan analitik ->", res.status_code)
assert res.status_code == 200
assert b"Filter Waktu Penjualan" in res.data
assert b"Barang Paling Banyak Terjual" in res.data
assert b"Grafik Penjualan per Jam" in res.data
assert b"Penjualan berdasarkan Hari" in res.data
assert b"Kalender Penjualan" in res.data
assert b"Subtotal penjualan" in res.data
assert b"JUAL-SMOKE-001" in res.data
assert b"Catat Penjualan" not in res.data
assert b'name="nomor"' not in res.data
assert b"Simpan Penjualan" not in res.data

awal, akhir, _periode = filter_waktu_penjualan({
    "periode": "custom",
    "tanggal_awal": today(),
    "tanggal_akhir": today(),
})
with app.app_context():
    db = get_db()
    subtotal = db.execute(
        """SELECT COALESCE(SUM(pi.qty * pi.harga_jual_saat_jual), 0)
           FROM penjualan p
           JOIN penjualan_item pi ON pi.penjualan_id = p.id
           WHERE p.tanggal BETWEEN ? AND ?""",
        (awal, akhir),
    ).fetchone()[0]
    ring = ringkasan_penjualan(db, awal, akhir)
    print("Ringkasan penjualan:", {
        "subtotal": ring["total_penjualan"],
        "nota": ring["jumlah_nota"],
        "jam": len(ring["grafik_jam"]),
        "hari": len(ring["grafik_hari"]),
    })
    assert ring["total_penjualan"] == subtotal
    assert sum(r["penjualan"] for r in ring["grafik_jam"]) == subtotal
    assert sum(r["penjualan"] for r in ring["grafik_hari"]) == subtotal
    assert sum(r["penjualan"] for r in ring["grafik_nama_hari"]) == subtotal
    assert len(ring["grafik_jam"]) == 18
    assert len(ring["grafik_nama_hari"]) == 7
    assert len(ring["grafik_hari"]) == 1
    assert ring["terlaris"]
    assert sum(r["qty_terjual"] for r in ring["terlaris"]) == ring["total_qty"]

res = client.get("/penjualan", query_string={
    "periode": "custom",
    "tanggal_awal": "2000-01-01",
    "tanggal_akhir": "2000-01-02",
})
print("GET /penjualan rentang kosong ->", res.status_code)
assert res.status_code == 200
assert b"JUAL-SMOKE-001" not in res.data
assert b"Belum ada penjualan." in res.data

res = client.get("/penjualan", query_string={
    "periode": "hari_ini",
    "tanggal_awal": "2000-01-01",
    "tanggal_akhir": "2000-01-02",
})
print("GET /penjualan preset hari ini ->", res.status_code)
assert res.status_code == 200
assert b"JUAL-SMOKE-001" in res.data

res = client.get("/penjualan", query_string={
    "periode": "bulan",
    "bulan": today()[:7],
})
print("GET /penjualan preset per bulan ->", res.status_code)
assert res.status_code == 200
assert b"JUAL-SMOKE-001" in res.data

res = client.get("/penjualan", query_string={"periode": "semua"})
print("GET /penjualan preset semua waktu ->", res.status_code)
assert res.status_code == 200
assert b"JUAL-SMOKE-001" in res.data

res = client.get("/")
print("GET dashboard akhir ->", res.status_code)
assert res.status_code == 200

# --- Uji kewenangan per role ---
anon = app.test_client()
res = anon.get("/")
print("GET / tanpa login ->", res.status_code)
assert res.status_code == 302 and "/login" in res.headers["Location"]

kasir = app.test_client()
res = kasir.post("/login", data={"username": "kasir", "password": "kasir123"})
assert res.status_code == 302
for page,expected in [("/kasir", 200), ("/penjualan", 200), ("/barang", 200),
                      ("/kesepakatan-barang", 200), ("/tenan", 302),
                      ("/settlement", 302), ("/users", 302)]:
    res = kasir.get(page)
    print(f"kasir GET {page:14} -> {res.status_code}")
    assert res.status_code == expected, page
res = kasir.post(f"/tenan/{tid_sd}/edit", data=edit_baru)
print("kasir POST edit Tenan ->", res.status_code)
assert res.status_code == 302, "Kasir tidak boleh menyimpan edit Tenan"

manajer = app.test_client()
res = manajer.post("/login", data={"username": "manajer", "password": "manajer123"})
assert res.status_code == 302
for page,expected in [("/settlement", 200), ("/kasir", 302),
                      ("/tenan", 302), ("/users", 302)]:
    res = manajer.get(page)
    print(f"manajer GET {page:14} -> {res.status_code}")
    assert res.status_code == expected, page

tenan = app.test_client()
res = tenan.post("/login", data={"username": "tenan1", "password": "tenan123"})
print("login tenan ->", res.status_code, res.headers.get("Location"))
assert res.status_code == 302
res = tenan.get("/portal")
print("GET /portal ->", res.status_code)
assert res.status_code == 200
assert b"Sukabakmi" in res.data
assert b"Mitra Niaga" not in res.data, "Portal Tenan menampilkan data Tenan lain"
res = tenan.get("/")
print("tenan GET / ->", res.status_code)
assert res.status_code == 302

# --- Pengajuan Tenan -> validasi admin -> laporan harian ---
with app.app_context():
    db = get_db()
    tid_sbk = db.execute(
        "SELECT id FROM tenan WHERE kode_prefix = 'SBK'"
    ).fetchone()["id"]
    bid_sbk = barang["SBK-001"]["id"]
    ambil_stok = """SELECT COALESCE(SUM(qty), 0) FROM stok_titipan
                    WHERE tenan_id = ? AND barang_id = ?"""
    stok_awal = db.execute(ambil_stok, (tid_sbk, bid_sbk)).fetchone()[0]
    tanggal_kedaluwarsa = (date.today() - timedelta(days=1)).isoformat()

res = tenan.get("/penerimaan")
print("tenan GET /penerimaan ->", res.status_code)
assert res.status_code == 200
assert b"Ajukan Penerimaan Titipan" in res.data
assert b"Mitra Niaga" not in res.data, "Form Tenan menampilkan Tenan lain"

res = tenan.post(
    "/penerimaan",
    data={
        "nomor": "TER-SMOKE-PENDING-001",
        "tanggal": today(),
        "barang_id": bid_sbk,
        "qty": "4",
        "expired": tanggal_kedaluwarsa,
        "catatan": "Uji pending",
    },
    follow_redirects=True,
)
print("tenan POST pengajuan ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    pengajuan = db.execute(
        "SELECT * FROM penerimaan WHERE nomor = ?", ("TER-SMOKE-PENDING-001",)
    ).fetchone()
    print("Pengajuan:", dict(pengajuan))
    assert pengajuan["status"] == "PENDING"
    assert pengajuan["created_by"] is not None
    stok_pending = db.execute(ambil_stok, (tid_sbk, bid_sbk)).fetchone()[0]
    assert stok_pending == stok_awal, "Stok tidak boleh berubah sebelum disetujui"

res = client.get("/")
print("Dashboard memuat waiting room ->", res.status_code)
assert b"Menunggu Validasi" in res.data
assert b"TER-SMOKE-PENDING-001" in res.data

res = client.post(
    "/",
    data={"aksi": "approve", "penerimaan_id": pengajuan["id"]},
    follow_redirects=True,
)
print("admin approve ->", res.status_code)
assert res.status_code == 200

with app.app_context():
    db = get_db()
    disetujui = db.execute(
        "SELECT * FROM penerimaan WHERE id = ?", (pengajuan["id"],)
    ).fetchone()
    assert disetujui["status"] == "DISETUJUI"
    assert disetujui["validated_by"] is not None
    stok_setelah = db.execute(ambil_stok, (tid_sbk, bid_sbk)).fetchone()[0]
    assert stok_setelah == stok_awal + 4, (stok_awal, stok_setelah)

res = tenan.post(
    "/penerimaan",
    data={
        "nomor": "TER-SMOKE-PENDING-002",
        "tanggal": today(),
        "barang_id": bid_sbk,
        "qty": "5",
        "expired": "",
        "catatan": "Uji tolak",
    },
    follow_redirects=True,
)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    ditolak = db.execute(
        "SELECT * FROM penerimaan WHERE nomor = ?", ("TER-SMOKE-PENDING-002",)
    ).fetchone()

res = client.post(
    "/",
    data={
        "aksi": "reject",
        "penerimaan_id": ditolak["id"],
        "alasan_tolak": "Rusak saat pengiriman",
    },
    follow_redirects=True,
)
print("admin reject ->", res.status_code)
assert res.status_code == 200
with app.app_context():
    db = get_db()
    ditolak = db.execute(
        "SELECT * FROM penerimaan WHERE id = ?", (ditolak["id"],)
    ).fetchone()
    assert ditolak["status"] == "DITOLAK"
    assert ditolak["alasan_tolak"] == "Rusak saat pengiriman"
    stok_setelah_tolak = db.execute(ambil_stok, (tid_sbk, bid_sbk)).fetchone()[0]
    assert stok_setelah_tolak == stok_awal + 4

# Barang habis: beri stok 1 lalu jual 1.
with app.app_context():
    db = get_db()
    catat_penerimaan(
        db, tid_sbk, "TER-SMOKE-HABIS-001", today(),
        [{"barang_id": barang["SBK-018"]["id"], "qty": 1}],
        "Uji barang habis", status="DISETUJUI",
    )
    catat_penjualan(
        db, "JUAL-SMOKE-HABIS-001", today(), "Tester",
        [{"barang_id": barang["SBK-018"]["id"], "qty": 31, "harga_jual": 10000}],
    )
    db.commit()

res = tenan.get(f"/portal/laporan-harian?tanggal={today()}")
print("GET laporan harian Tenan ->", res.status_code)
assert res.status_code == 200
assert b"Daftar Barang Habis" in res.data
assert b"SBK-018" in res.data
assert b"Daftar Barang Reject" in res.data
assert b"Ditolak validasi" in res.data
assert b"Rusak saat pengiriman" in res.data
assert b"Daftar Barang Expired" in res.data
assert tanggal_kedaluwarsa.encode() in res.data

# --- Penerimaan tidak boleh membuat barang baru ---
res = tenan.post(
    "/penerimaan",
    data={
        "nomor": "TER-SMOKE-TANPA-BARANG-001",
        "tanggal": today(),
        "barang_id": "",
        "nama_barang_baru": "Uji Minuman Baru",
        "harga_acuan_baru": "6000",
        "harga_jual_baru": "10000",
        "qty": "2",
        "expired": "",
        "catatan": "Harus ditolak",
    },
    follow_redirects=True,
)
print("tenan POST penerimaan tanpa barang ->", res.status_code)
assert res.status_code == 200
assert b"Barang harus dipilih" in res.data

with app.app_context():
    db = get_db()
    assert db.execute(
        "SELECT 1 FROM penerimaan WHERE nomor = ?", ("TER-SMOKE-TANPA-BARANG-001",)
    ).fetchone() is None
    assert db.execute(
        "SELECT 1 FROM barang_titipan WHERE nama = ?", ("Uji Minuman Baru",)
    ).fetchone() is None

res = tenan.get("/penerimaan")
assert b'name="barang_id"' in res.data
assert b'name="kode_barang_baru"' not in res.data
assert b'name="nama_barang_baru"' not in res.data
assert b"Barang baru dibuat lewat menu Tenan" in res.data

# --- Admin mengubah hak akses role kasir ---
def semua_hak():
    return {
        f"{role}|{key}": "1"
        for role in ROLES for key, _ in PERMISSIONS
        if key in DEFAULT_ACCESS[role]
    }

# Kasus yang dilaporkan: dashboard.view kasir dicabut, kasir.use tetap aktif.
hak = semua_hak()
hak.pop("kasir|dashboard.view")
res = client.post("/hak-akses", data=hak, follow_redirects=True)
print("POST hak akses (dashboard.view kasir dicabut) ->", res.status_code)
assert res.status_code == 200

kasir2 = app.test_client()
res = kasir2.post("/login", data={"username": "kasir", "password": "kasir123"})
assert res.status_code == 302
res = kasir2.get("/")
print("kasir GET / ->", res.status_code, res.headers.get("Location"))
assert res.status_code == 302
assert res.headers["Location"] == "/kasir", "Harusnya masuk ke Kasir, bukan loop ke /"
res = kasir2.get("/akses-ditolak")
print("kasir GET /akses-ditolak ->", res.status_code)
assert res.status_code == 200
assert b"Kasir" in res.data
assert kasir2.get("/kasir").status_code == 200
res = kasir2.get("/", follow_redirects=True)
print("kasir GET / follow redirect ->", res.status_code)
assert res.status_code == 200, "Masih ada redirect loop"

# Kasus kedua: kasir.use dicabut.
hak = semua_hak()
hak.pop("kasir|kasir.use")
res = client.post("/hak-akses", data=hak, follow_redirects=True)
assert res.status_code == 200
kasir2b = app.test_client()
kasir2b.post("/login", data={"username": "kasir", "password": "kasir123"})
res = kasir2b.get("/kasir")
print("kasir GET /kasir setelah kasir.use dicabut ->", res.status_code)
assert res.status_code == 302
assert res.headers["Location"] != "/kasir"
print("kasir GET /kasir setelah kasir.use dicabut -> Location", res.headers["Location"])

# Kembalikan hak akses semula
res = client.post("/hak-akses", data=semua_hak(), follow_redirects=True)
assert res.status_code == 200
kasir3 = app.test_client()
kasir3.post("/login", data={"username": "kasir", "password": "kasir123"})
assert kasir3.get("/kasir").status_code == 200
assert kasir3.get("/").status_code == 200

print("\nSMOKE TEST SELESAI")
