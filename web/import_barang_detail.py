"""Import semua produk unik dari sheet Detail dua file Excel ke master barang_titipan.

Tidak menghapus/mengubah data penjualan Summary yang sudah ada.
Stok awal = 0; komisi mengikuti rumus Excel (file 1) dan 0% untuk yang belum ada rumus.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import app as konsinyasi_app  # noqa: E402
from import_summary_excel import DEFAULT_FILES, load_workbook_safe  # noqa: E402


def baca_rumus_komisi(path_file1: str) -> dict[str, tuple[str, str, float]]:
    """Baca rumus komisi per produk dari kolom O..R sheet Detail file pertama."""
    wb = load_workbook_safe(path_file1)
    ws = wb["Detail"]
    aturan: dict[str, tuple[str, str, float]] = {}
    for r in range(2, 40):
        nama = ws.cell(r, 15).value  # Kolom O
        rumus = ws.cell(r, 18).value  # Kolom R
        if not nama or not isinstance(rumus, str):
            continue
        kunci = str(nama).strip().lower()
        m_persen = re.search(r"\*(\d+(?:\.\d+)?)%", rumus)
        m_tetap = re.search(r"\*(\d+(?:\.\d+)?)$", rumus.strip())
        if m_persen:
            aturan[kunci] = ("B", "persen", float(m_persen.group(1)))
        elif m_tetap:
            aturan[kunci] = ("B", "tetap", float(m_tetap.group(1)))
    return aturan


def baca_semua_produk(paths: list[str]) -> list[dict]:
    """Kumpulkan seluruh produk unik dari sheet Detail kedua file Excel."""
    produk_map: dict[str, dict] = {}
    harga_counts: dict[str, Counter] = defaultdict(Counter)
    hpp_units: dict[str, Counter] = defaultdict(Counter)

    for path in paths:
        wb = load_workbook_safe(path)
        ws = wb["Detail"]
        for r in range(2, ws.max_row + 1):
            raw_nama = ws.cell(r, 1).value
            if not raw_nama:
                continue
            nama = str(raw_nama).strip()
            if not nama:
                continue
            kunci = nama.lower()
            qty = int(ws.cell(r, 2).value or 1)
            harga_produk = int(round(float(ws.cell(r, 3).value or 0)))
            col4 = ws.cell(r, 4).value

            if kunci not in produk_map:
                produk_map[kunci] = {"nama": nama, "kunci": kunci}
            if harga_produk > 0:
                harga_counts[kunci][harga_produk] += 1
            if col4 is not None and qty > 0:
                try:
                    hpp_unit = int(round(float(col4) / qty))
                    if hpp_unit >= 0:
                        hpp_units[kunci][hpp_unit] += 1
                except (TypeError, ValueError):
                    pass

    hasil = []
    for kunci, info in sorted(produk_map.items(), key=lambda kv: kv[1]["nama"].lower()):
        # Ambil harga jual terbaru/terbanyak; jika seri ambil yang terbesar (mis. Kacang koro 4000)
        hc = harga_counts[kunci]
        harga_jual = max(hc.items(), key=lambda kv: (kv[1], kv[0]))[0] if hc else 0
        hu = hpp_units[kunci]
        harga_acuan = hu.most_common(1)[0][0] if hu else 0
        hasil.append({
            "nama": info["nama"],
            "kunci": kunci,
            "harga_jual": harga_jual,
            "harga_acuan": harga_acuan,
        })
    return hasil


def import_barang(paths: list[str], db_path: str | None = None) -> None:
    # Baca rumus komisi dari file pertama (harus pakai data_only=False!)
    wb_f = None
    try:
        import openpyxl
        wb_f = openpyxl.load_workbook(paths[0], data_only=False)
    except PermissionError:
        import io, shutil, tempfile
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            shutil.copy2(paths[0], tmp)
            with open(tmp, "rb") as fh:
                import openpyxl
                wb_f = openpyxl.load_workbook(io.BytesIO(fh.read()), data_only=False)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    ws_f = wb_f["Detail"]
    aturan_excel: dict[str, tuple[str, str, float]] = {}
    for r in range(2, 40):
        nama = ws_f.cell(r, 15).value
        rumus = ws_f.cell(r, 18).value
        if not nama or not isinstance(rumus, str):
            continue
        kunci = str(nama).strip().lower()
        m_persen = re.search(r"\*(\d+(?:\.\d+)?)%", rumus)
        m_tetap = re.search(r"\*(\d+(?:\.\d+)?)$", rumus.strip())
        if m_persen:
            aturan_excel[kunci] = ("B", "persen", float(m_persen.group(1)))
        elif m_tetap:
            aturan_excel[kunci] = ("B", "tetap", float(m_tetap.group(1)))

    produk_list = baca_semua_produk(paths)

    target_db = db_path or konsinyasi_app.DB_PATH
    db = sqlite3.connect(target_db)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    tenan = db.execute("SELECT * FROM tenan WHERE kode_prefix = 'SBK'").fetchone()
    if not tenan:
        raise RuntimeError("Tenan Sukabakmi (SBK) tidak ditemukan di database.")
    tenan_id = tenan["id"]

    sudah_ada = {
        r["nama"].strip().lower()
        for r in db.execute(
            "SELECT nama FROM barang_titipan WHERE tenan_id = ?", (tenan_id,)
        ).fetchall()
    }

    ditambahkan = 0
    dilewati = 0
    hitung_aturan = Counter()

    for p in produk_list:
        if p["kunci"] in sudah_ada:
            dilewati += 1
            continue
        kode = konsinyasi_app.kode_barang_berikutnya(db, tenan_id)
        bid = konsinyasi_app.uid()
        db.execute(
            """INSERT INTO barang_titipan
               (id, tenan_id, kode, nama, harga_acuan_tenan, harga_jual, aktif)
               VALUES (?, ?, ?, ?, ?, ?, 1)""",
            (bid, tenan_id, kode, p["nama"], p["harga_acuan"], p["harga_jual"]),
        )
        model, tipe, nilai = aturan_excel.get(p["kunci"], ("B", "persen", 0.0))
        konsinyasi_app.set_kesepakatan_barang(db, bid, model, tipe, nilai)
        label_aturan = f"{tipe} {int(nilai) if nilai.is_integer() else nilai}"
        hitung_aturan[label_aturan] += 1
        ditambahkan += 1

    db.commit()

    total_aktif = db.execute("SELECT COUNT(*) FROM barang_titipan WHERE aktif = 1").fetchone()[0]
    total_penjualan = db.execute("SELECT COUNT(*), COALESCE(SUM(total_penjualan), 0) FROM penjualan").fetchone()
    db.close()

    print(f"Produk unik dari Excel : {len(produk_list)}")
    print(f"Ditambahkan            : {ditambahkan} (dilewati sudah ada: {dilewati})")
    print(f"Distribusi komisi      : {dict(hitung_aturan)}")
    print(f"Total barang aktif DB  : {total_aktif}")
    print(f"Data penjualan utuh    : {total_penjualan[0]} nota, Rp {total_penjualan[1]:,}".replace(",", "."))


if __name__ == "__main__":
    files = sys.argv[1:] or DEFAULT_FILES
    import_barang(files)
