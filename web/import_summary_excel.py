"""Reset web/konsinyasi.db dari 0 dan import tab Summary dari file Excel POS.

Pemakaian:
  python import_summary_excel.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

import openpyxl
from werkzeug.security import generate_password_hash

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import app as konsinyasi_app  # noqa: E402

DEFAULT_FILES = [
    os.path.join(PROJECT_DIR, "transaction-report_2026-11-20-2026-11-27.xlsx"),
    os.path.join(PROJECT_DIR, "transaction-report_2026-11-27-2026-12-03.xlsx"),
]


def load_workbook_safe(path: str):
    """Buka workbook; jika sedang dikunci Excel/WPS, coba baca salinan sementara."""
    try:
        return openpyxl.load_workbook(path, data_only=True)
    except PermissionError:
        fd, tmp_path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            shutil.copy2(path, tmp_path)
            wb = openpyxl.load_workbook(tmp_path, data_only=True)
            wb.close()
            # Re-open in memory by reading via BytesIO
            with open(tmp_path, "rb") as fh:
                import io
                return openpyxl.load_workbook(io.BytesIO(fh.read()), data_only=True)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)


def baca_summary(paths: list[str]) -> list[dict]:
    """Gabungkan tab Summary dan deduplikasi berdasarkan ID Transaksi."""
    by_id: dict[str, dict] = {}
    duplikat = 0

    for path in paths:
        wb = load_workbook_safe(path)
        ws = wb["Summary"]
        headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
        for r in range(2, ws.max_row + 1):
            vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
            if not vals[0]:
                continue
            rec = dict(zip(headers, vals))
            tid = str(rec["ID Transaksi"]).strip()
            if tid in by_id:
                duplikat += 1
                continue
            tanggal = str(rec["Tanggal"]).strip()
            waktu = str(rec["Waktu"] or "00:00:00").strip()
            pembayaran = str(rec["Pembayaran"] or "").strip()
            status = str(rec["Status"] or "").strip().lower()
            total = int(round(float(rec["Total"] or 0)))
            subtotal = int(round(float(rec["Subtotal"] or total)))
            nama_pembeli = str(rec.get("Nama Pelanggan") or rec.get("Nama Tagihan/Reservasi") or "").strip()
            by_id[tid] = {
                "id_transaksi": tid,
                "tanggal": tanggal,
                "waktu": waktu,
                "pembayaran": pembayaran,
                "status": status,
                "nama_pembeli": nama_pembeli,
                "subtotal": subtotal,
                "total": total,
            }

    hasil = sorted(
        by_id.values(),
        key=lambda x: (x["tanggal"], x["waktu"], x["id_transaksi"]),
    )
    print(f"Total transaksi unik: {len(hasil)} (duplikat dilewati: {duplikat})")
    return hasil


def wib_ke_utc_str(tanggal: str, waktu: str) -> str:
    """Konversi waktu lokal WIB (UTC+7) ke string UTC SQLite 'YYYY-MM-DD HH:MM:SS'."""
    dt_lokal = datetime.strptime(f"{tanggal} {waktu}", "%Y-%m-%d %H:%M:%S")
    dt_utc = dt_lokal - timedelta(hours=7)
    return dt_utc.strftime("%Y-%m-%d %H:%M:%S")


def reset_dan_import(paths: list[str], db_path: str | None = None) -> None:
    transaksi = baca_summary(paths)
    if not transaksi:
        raise ValueError("Tidak ada data transaksi pada tab Summary.")

    target_db = db_path or konsinyasi_app.DB_PATH
    if os.path.exists(target_db):
        os.remove(target_db)

    db = sqlite3.connect(target_db)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    with open(konsinyasi_app.SCHEMA_PATH, encoding="utf-8") as fh:
        db.executescript(fh.read())

    # Hak akses standar + penanda migrasi agar konsisten saat app start.
    konsinyasi_app.seed_permissions(db)
    for role, permission in [
        ("tenan", "penerimaan.view"),
        ("tenan", "penerimaan.submit"),
        ("tenan", "laporan_harian.view"),
        ("admin", "validasi.view"),
        ("admin", "validasi.edit"),
    ]:
        db.execute(
            "UPDATE role_permissions SET allowed = 1 WHERE role = ? AND permission = ?",
            (role, permission),
        )
    db.execute("INSERT OR IGNORE INTO migrasi (nama) VALUES (?)", ("akses_pengisi_tenan_v1",))

    # 1. Buat Tenan Sukabakmi (bersih tanpa data contoh lama).
    tenan_id = konsinyasi_app.uid()
    db.execute(
        """INSERT INTO tenan (id, kode_prefix, nama, kontak, nama_bank, rekening)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (tenan_id, "SBK", "Sukabakmi", "", "", ""),
    )
    db.execute(
        """INSERT INTO kesepakatan_tenan
           (id, tenan_id, periode_settlement, cutoff, jatuh_tempo)
           VALUES (?, ?, ?, ?, ?)""",
        (konsinyasi_app.uid(), tenan_id, "mingguan", "minggu", "senin"),
    )

    # 2. Akun login standar.
    users = [
        ("admin", "admin123", "Administrator", "admin", None),
        ("kasir", "kasir123", "Kasir Toko", "kasir", None),
        ("manajer", "manajer123", "Manajer", "manajer", None),
        ("tenan1", "tenan123", "Sukabakmi", "tenan", tenan_id),
    ]
    for username, password, nama, role, tid in users:
        db.execute(
            """INSERT INTO users (id, username, password_hash, nama, role, tenan_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (konsinyasi_app.uid(), username, generate_password_hash(password), nama, role, tid),
        )

    # 3. Barang rekap khusus POS (aktif=0 agar tidak mengotori layar Kasir).
    barang_id = konsinyasi_app.uid()
    db.execute(
        """INSERT INTO barang_titipan
           (id, tenan_id, kode, nama, harga_acuan_tenan, harga_jual, aktif)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (barang_id, tenan_id, "SBK-000", "Rekap Transaksi POS", 0, 0, 0),
    )
    konsinyasi_app.set_kesepakatan_barang(db, barang_id, "B", "persen", 0)

    # 4. Penerimaan awal agar stok barang rekap valid dan berakhir di 0.
    tgl_awal = transaksi[0]["tanggal"]
    konsinyasi_app.catat_penerimaan(
        db,
        tenan_id,
        "TER-POS-001",
        tgl_awal,
        [{"barang_id": barang_id, "qty": len(transaksi)}],
        catatan="Stok rekap otomatis untuk import Summary POS",
        status="DISETUJUI",
    )

    # 5. Masukkan seluruh transaksi Summary.
    total_omzet = 0
    hitung_metode = {"tunai": 0, "transfer": 0}
    for row in transaksi:
        metode = "tunai" if row["pembayaran"].lower() == "cash" else "transfer"
        hitung_metode[metode] += 1
        pid = konsinyasi_app.catat_penjualan(
            db,
            nomor=row["id_transaksi"],
            tanggal=row["tanggal"],
            kasir="Import POS",
            items=[{"barang_id": barang_id, "qty": 1, "harga_jual": row["total"]}],
            metode=metode,
            uang_diterima=row["total"],
            diskon=0,
            charge=0,
            nama_pembeli=row.get("nama_pembeli", ""),
        )
        created_utc = wib_ke_utc_str(row["tanggal"], row["waktu"])
        db.execute(
            "UPDATE penjualan SET created_at = ? WHERE id = ?",
            (created_utc, pid),
        )
        total_omzet += row["total"]

    db.commit()

    # Verifikasi cepat jam localtime SQLite
    sample_row = db.execute(
        "SELECT nomor, tanggal, created_at, strftime('%H', created_at, 'localtime') AS jam_lokal "
        "FROM penjualan ORDER BY tanggal, created_at LIMIT 1"
    ).fetchone()
    stok_akhir = db.execute(
        "SELECT COALESCE(qty, 0) FROM stok_titipan WHERE barang_id = ?", (barang_id,)
    ).fetchone()[0]
    db.close()

    print(f"Database berhasil di-reset dan diisi: {target_db}")
    print(f"Rentang tanggal : {transaksi[0]['tanggal']} s.d. {transaksi[-1]['tanggal']}")
    print(f"Jumlah nota     : {len(transaksi)}")
    print(f"Total omzet     : Rp {total_omzet:,}".replace(",", "."))
    print(f"Metode bayar    : tunai={hitung_metode['tunai']}, transfer={hitung_metode['transfer']}")
    print(f"Stok akhir rekap: {stok_akhir}")
    print(f"Sample jam lokal: {dict(sample_row)} (Excel awal: {transaksi[0]['tanggal']} {transaksi[0]['waktu']})")


if __name__ == "__main__":
    files = sys.argv[1:] or DEFAULT_FILES
    reset_dan_import(files)
