"""Import 2 file historis (22 Okt–12 Nov & 13–19 Nov 2026) tanpa nota canceled,
tambah 3 produk baru ke Tenan Tapuy, sinkronkan komisi historis, dan tutup
Settlement arsip (DIBAYAR) sehingga Sisa Hutang Dashboard = Rp 0.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from collections import Counter, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import app as konsinyasi_app  # noqa: E402
from estimasi_detail_excel import (  # noqa: E402
    ekspor_excel,
    jalankan_solver,
    muat_master_barang,
)
from import_summary_excel import wib_ke_utc_str  # noqa: E402

HISTORICAL_BATCHES = [
    {
        "input": r"C:\Users\is124\Downloads\transaction-report_2026-10-22-2026-11-12.xlsx",
        "output": os.path.join(PROJECT_DIR, "hasil-estimasi_2026-10-22-2026-11-12.xlsx"),
        "tag": "20261022",
    },
    {
        "input": r"C:\Users\is124\Downloads\transaction-report_2026-11-13-2026-11-19.xlsx",
        "output": os.path.join(PROJECT_DIR, "hasil-estimasi_2026-11-13-2026-11-19.xlsx"),
        "tag": "20261113",
    },
]

NEW_TAPUY_PRODUCTS = [
    ("Arabica Wine (dingin)", 27000, 0, "B", "persen", 20.0),
    ("Java Milk 1L", 120000, 0, "B", "persen", 20.0),
    ("Mangga Sago", 10000, 0, "B", "persen", 20.0),
]

ARCHIVE_PERIODS = [
    ("2026-10-22", "2026-11-12"),
    ("2026-11-13", "2026-11-19"),
    ("2026-11-20", "2026-11-26"),
    ("2026-11-27", "2026-12-03"),
]


def tambah_produk_tapuy(db: sqlite3.Connection) -> list[str]:
    tapuy = db.execute("SELECT id FROM tenan WHERE kode_prefix = 'T'").fetchone()
    if not tapuy:
        raise RuntimeError("Tenan Tapuy (T) tidak ditemukan di database.")
    tid = tapuy["id"]
    ada = {
        r["nama"].strip().lower()
        for r in db.execute("SELECT nama FROM barang_titipan WHERE aktif = 1").fetchall()
    }
    ditambah = []
    for nama, jual, acuan, model, tipe, nilai in NEW_TAPUY_PRODUCTS:
        if nama.strip().lower() in ada:
            continue
        kode = konsinyasi_app.kode_barang_berikutnya(db, tid)
        bid = konsinyasi_app.uid()
        db.execute(
            """INSERT INTO barang_titipan
               (id, tenan_id, kode, nama, harga_acuan_tenan, harga_jual, aktif)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (bid, tid, kode, nama, acuan, jual),
        )
        konsinyasi_app.set_kesepakatan_barang(db, bid, model, tipe, nilai)
        ditambah.append(f"{kode} — {nama}")
    return ditambah


def insert_batch_historis(
    db: sqlite3.Connection,
    s_rows_success: list[dict],
    tx_concrete: dict[int, list[dict]],
    master_by_name: dict[str, dict],
    batch_tag: str,
) -> tuple[int, int, int]:
    """Masukkan nota success beserta penerimaan awal & mutasi ke DB."""
    # Hindari duplikat nomor jika sudah ada
    existing = {r["nomor"] for r in db.execute("SELECT nomor FROM penjualan").fetchall()}
    to_insert = [tx for tx in s_rows_success if tx["id"] not in existing]
    if not to_insert:
        return 0, 0, 0

    # Penerimaan awal per Tenan sejumlah total qty terjual di batch ini
    qty_by_tenan_barang = defaultdict(Counter)
    for tx in to_insert:
        for it in tx_concrete[tx["orig_idx"]]:
            brg = master_by_name[it["produk"].strip().lower()]
            qty_by_tenan_barang[brg["tenan_id"]][brg["id"]] += it["qty"]

    tenan_prefix_by_id = {
        r["id"]: r["kode_prefix"] for r in db.execute("SELECT id, kode_prefix FROM tenan").fetchall()
    }
    tgl_awal = min(tx["tanggal"] for tx in to_insert)
    tgl_akhir = max(tx["tanggal"] for tx in to_insert)

    for tid, b_counter in qty_by_tenan_barang.items():
        prefix = tenan_prefix_by_id[tid]
        items_terima = [{"barang_id": bid, "qty": q} for bid, q in b_counter.items()]
        konsinyasi_app.catat_penerimaan(
            db,
            tenan_id=tid,
            nomor=f"TER-HIST-{batch_tag}-{prefix}",
            tanggal=tgl_awal,
            items=items_terima,
            catatan=f"Stok awal otomatis untuk arsip penjualan {tgl_awal} s.d. {tgl_akhir}",
            status="DISETUJUI",
        )

    total_omzet = 0
    total_items = 0
    for tx in sorted(to_insert, key=lambda x: (x["tanggal"], x["waktu"], x["id"])):
        metode = "tunai" if tx["pembayaran"].lower() == "cash" else "transfer"
        items_payload = []
        for it in tx_concrete[tx["orig_idx"]]:
            brg = master_by_name[it["produk"].strip().lower()]
            items_payload.append({
                "barang_id": brg["id"],
                "qty": it["qty"],
                "harga_jual": it["harga_satuan"],
            })
        pid = konsinyasi_app.catat_penjualan(
            db,
            nomor=tx["id"],
            tanggal=tx["tanggal"],
            kasir="Import POS (Estimasi)",
            items=items_payload,
            metode=metode,
            uang_diterima=tx["total"],
            diskon=0,
            charge=0,
            nama_pembeli=tx["nama_tagihan"],
        )
        created_utc = wib_ke_utc_str(tx["tanggal"], tx["waktu"])
        db.execute("UPDATE penjualan SET created_at = ? WHERE id = ?", (created_utc, pid))
        total_omzet += tx["total"]
        total_items += len(items_payload)

    return len(to_insert), total_items, total_omzet


def sinkronkan_komisi_historis(db: sqlite3.Connection) -> int:
    """Perbarui snapshot komisi/hutang pada seluruh transaksi historis agar sesuai aturan terbaru."""
    aturan_by_bid = {}
    for r in db.execute(
        """SELECT b.id, b.harga_acuan_tenan, kb.model, kb.tipe_komisi, kb.nilai_komisi
           FROM barang_titipan b
           LEFT JOIN kesepakatan_barang kb ON kb.barang_id = b.id AND kb.aktif = 1"""
    ).fetchall():
        aturan_by_bid[r["id"]] = dict(r)

    items = db.execute("SELECT * FROM penjualan_item").fetchall()
    berubah = 0
    for it in items:
        a = aturan_by_bid[it["barang_id"]]
        ks = {
            "model": a["model"] or "B",
            "tipe_komisi": a["tipe_komisi"] or "persen",
            "nilai_komisi": a["nilai_komisi"] or 0,
        }
        kom_unit, tipe = konsinyasi_app.hitung_komisi(
            ks, it["harga_jual_saat_jual"], a["harga_acuan_tenan"]
        )
        hut_unit = it["harga_jual_saat_jual"] - kom_unit
        if (
            kom_unit != it["komisi_per_unit_saat_jual"]
            or hut_unit != it["hutang_per_unit_saat_jual"]
            or ks["model"] != it["model_saat_jual"]
            or tipe != it["tipe_komisi_saat_jual"]
        ):
            db.execute(
                """UPDATE penjualan_item
                      SET harga_acuan_tenan_saat_jual = ?,
                          model_saat_jual = ?,
                          tipe_komisi_saat_jual = ?,
                          komisi_per_unit_saat_jual = ?,
                          hutang_per_unit_saat_jual = ?
                    WHERE id = ?""",
                (a["harga_acuan_tenan"], ks["model"], tipe, kom_unit, hut_unit, it["id"]),
            )
            berubah += 1

    # Recompute header total_komisi & total_penjualan
    db.execute(
        """UPDATE penjualan
              SET total_penjualan = (
                    SELECT COALESCE(SUM(subtotal_penjualan), 0)
                    FROM penjualan_item WHERE penjualan_id = penjualan.id
                  ),
                  total_komisi = (
                    SELECT COALESCE(SUM(subtotal_komisi), 0)
                    FROM penjualan_item WHERE penjualan_id = penjualan.id
                  )"""
    )
    return berubah


def tutup_settlement_arsip(db: sqlite3.Connection) -> list[dict]:
    """Hapus draft lama dan buat Settlement arsip DIBAYAR untuk 4 periode historis utuh."""
    db.execute("DELETE FROM settlement_item")
    db.execute("DELETE FROM settlement")

    tenans = db.execute("SELECT id, nama FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
    ringkas = []
    for awal, akhir in ARCHIVE_PERIODS:
        cnt_t = 0
        tot_bayar = 0
        for t in tenans:
            try:
                sid = konsinyasi_app.buat_settlement(db, t["id"], awal, akhir)
                db.execute("UPDATE settlement SET status = 'DIBAYAR' WHERE id = ?", (sid,))
                row = db.execute("SELECT total_bayar FROM settlement WHERE id = ?", (sid,)).fetchone()
                cnt_t += 1
                tot_bayar += int(row["total_bayar"] or 0)
            except ValueError:
                pass
        ringkas.append({"awal": awal, "akhir": akhir, "tenan_count": cnt_t, "total_bayar": tot_bayar})
    return ringkas


def main():
    konsinyasi_app.init_db()
    db = sqlite3.connect(konsinyasi_app.DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    # 1. Tambah 3 produk baru di Tenan Tapuy
    baru = tambah_produk_tapuy(db)
    print("Produk baru Tapuy ditambahkan:", baru)
    master_by_name = muat_master_barang(db)

    # 2. Jalankan solver & masukkan 2 file historis (tanpa 4 nota canceled!)
    for batch in HISTORICAL_BATCHES:
        print("\n" + "=" * 75)
        print("Memproses:", os.path.basename(batch["input"]))
        s_rows, d_rows, tx_concrete = jalankan_solver(batch["input"])

        canceled = [tx for tx in s_rows if tx["status"].lower() != "success"]
        success = [tx for tx in s_rows if tx["status"].lower() == "success"]
        print(
            f"  Memisahkan nota canceled: {len(canceled)} nota dibuang "
            f"(Rp {sum(x['total'] for x in canceled):,}) -> sisa {len(success)} nota success "
            f"(Rp {sum(x['total'] for x in success):,})".replace(",", ".")
        )
        for c in canceled:
            c_items = ", ".join(f"{it['produk']} x{it['qty']} ({it['harga']})" for it in tx_concrete[c["orig_idx"]])
            print(f"    [DIKELUARKAN] {c['id']} | {c['tanggal']} {c['waktu']} | Rp {c['total']:,} | item: {c_items}".replace(",", "."))

        tgl_min = min(x["tanggal"] for x in success)
        tgl_max = max(x["tanggal"] for x in success)
        ekspor_excel(success, tx_concrete, master_by_name, batch["output"], f"{tgl_min} s.d. {tgl_max} (Success Only)")

        n_nota, n_item, tot_rp = insert_batch_historis(
            db, success, tx_concrete, master_by_name, batch["tag"]
        )
        print(f"  Masuk DB: {n_nota} nota, {n_item} baris item, Rp {tot_rp:,}".replace(",", "."))

    # 3. Sinkronkan snapshot komisi seluruh transaksi historis agar konsisten dengan aturan final
    n_sync = sinkronkan_komisi_historis(db)
    print(f"\nSnapshot komisi disinkronkan pada {n_sync} baris item penjualan.")

    # 4. Buat Settlement arsip DIBAYAR untuk seluruh 4 periode (22 Okt – 3 Des)
    arsip = tutup_settlement_arsip(db)
    print("\nSettlement arsip (status DIBAYAR):")
    for a in arsip:
        print(f"  {a['awal']} s.d. {a['akhir']} | {a['tenan_count']} Tenan | total dibayar=Rp {a['total_bayar']:,}".replace(",", "."))

    # 5. Validasi akhir menyeluruh
    stok_bad = db.execute("SELECT COUNT(*) FROM stok_titipan WHERE qty <> 0").fetchone()[0]
    assert stok_bad == 0, f"Ada stok != 0: {stok_bad}"

    total_db = db.execute(
        "SELECT COUNT(*), MIN(tanggal), MAX(tanggal), SUM(total_penjualan), SUM(total_komisi) FROM penjualan"
    ).fetchone()
    sisa_hutang = db.execute(
        """WITH h AS (
             SELECT b.tenan_id, SUM(pi.subtotal_hutang) hutang
             FROM penjualan_item pi JOIN barang_titipan b ON b.id=pi.barang_id
             GROUP BY b.tenan_id
           ), d AS (
             SELECT tenan_id, SUM(total_bayar) dibayar
             FROM settlement WHERE status='DIBAYAR'
             GROUP BY tenan_id
           )
           SELECT t.nama, COALESCE(h.hutang,0) hutang, COALESCE(d.dibayar,0) dibayar,
                  COALESCE(h.hutang,0) - COALESCE(d.dibayar,0) sisa
           FROM tenan t LEFT JOIN h ON h.tenan_id=t.id LEFT JOIN d ON d.tenan_id=t.id
           ORDER BY t.nama"""
    ).fetchall()
    for r in sisa_hutang:
        assert r["sisa"] == 0, f"Sisa hutang {r['nama']} != 0: {dict(r)}"

    db.commit()
    db.close()

    print("\n=== VERIFIKASI AKHIR DATABASE ===")
    print(f"  Total transaksi : {total_db[0]} nota ({total_db[1]} s.d. {total_db[2]})")
    print(f"  Total omzet     : Rp {total_db[3]:,}".replace(",", "."))
    print(f"  Total komisi    : Rp {total_db[4]:,}".replace(",", "."))
    print("  Hutang & Status Pelunasan per Tenan (22 Okt – 3 Des):")
    for r in sisa_hutang:
        print(f"    {r['nama']:12s} | total_hak=Rp {r['hutang']:10,} | dibayar=Rp {r['dibayar']:10,} | sisa=Rp {r['sisa']}".replace(",", "."))


if __name__ == "__main__":
    main()
