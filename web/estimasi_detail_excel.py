"""Cocokkan tab Detail ke tab Summary untuk file laporan POS (20–27 Nov atau 27 Nov–3 Des),
ekspor Excel review, dan perbarui nota yang belum terdetail di web/konsinyasi.db.

Pemakaian:
  python estimasi_detail_excel.py [path_excel_input] [path_excel_output] [--skip-existing-dates 2026-11-27]
"""

from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict

import numpy as np
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csc_matrix

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import app as konsinyasi_app  # noqa: E402

INPUT_EXCEL = os.path.join(PROJECT_DIR, "transaction-report_2026-11-20-2026-11-27.xlsx")
OUTPUT_EXCEL = os.path.join(PROJECT_DIR, "hasil-estimasi_2026-11-20-2026-11-27.xlsx")


def load_wb(path: str):
    try:
        return openpyxl.load_workbook(path, data_only=True)
    except PermissionError:
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        try:
            shutil.copy2(path, tmp)
            with open(tmp, "rb") as fh:
                return openpyxl.load_workbook(io.BytesIO(fh.read()), data_only=True)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


def is_tk(name: str) -> bool:
    return bool(re.search(r"\btk\b", name.lower()))


def find_subset_dp(
    target: int,
    avail: Counter,
    pref_cnt: int,
    tk_avail: Counter | None = None,
):
    """Cari multiset harga (dalam ribuan) yang tepat = target, jumlah item proporsional."""
    if target == 0:
        return {}
    INF = 10**9
    max_k = min(14, max(pref_cnt + 3, 5))
    dp = [None] * (target + 1)
    dp[0] = {0: (0.0, ())}

    prices = sorted(
        [p for p, c in avail.items() if c > 0 and p <= target],
        key=lambda p: (
            0 if (tk_avail and tk_avail.get(p, 0) > 0) else 1,
            -avail[p],
            -p,
        ),
    )

    for p in prices:
        max_take = min(avail[p], target // p, max_k)
        rarity_cost = 2.5 / max(1, avail[p])
        tk_cnt = tk_avail.get(p, 0) if tk_avail else 0

        new_dp = [dict(d) if d is not None else None for d in dp]
        for s in range(target - p, -1, -1):
            cur = dp[s]
            if not cur:
                continue
            for k, (sc, path) in cur.items():
                for take in range(1, max_take + 1):
                    ns = s + take * p
                    nk = k + take
                    if ns > target or nk > max_k:
                        break
                    tk_bonus = -1.6 * min(take, tk_cnt) if tk_cnt > 0 else 0.0
                    dup_pen = 1.2 * max(0, take - 1)
                    nsc = sc + take * rarity_cost + tk_bonus + dup_pen
                    if new_dp[ns] is None:
                        new_dp[ns] = {nk: (nsc, path + ((p, take),))}
                    elif nk not in new_dp[ns] or nsc < new_dp[ns][nk][0]:
                        new_dp[ns][nk] = (nsc, path + ((p, take),))
        dp = new_dp

    if not dp[target]:
        return None
    best_val = (INF, ())
    for k, (sc, path) in dp[target].items():
        total_sc = sc + 4.5 * abs(k - pref_cnt)
        if total_sc < best_val[0]:
            best_val = (total_sc, path)
    return dict(best_val[1])


def solve_residual_milp(tx_list, avail_counter, avg_price_k, time_limit=15.0):
    """Exact MILP untuk sisa transaksi terakhir agar 100% pas."""
    prices = sorted(p for p, c in avail_counter.items() if c > 0)
    B = len(tx_list)
    P = len(prices)
    var_map = {}
    ub_list = []
    c_list = []
    for b, tx in enumerate(tx_list):
        t = tx["rem_k"]
        for k, p in enumerate(prices):
            if p <= t:
                idx = len(ub_list)
                var_map[(b, k)] = idx
                ub_list.append(min(avail_counter[p], t // p))
                c_list.append(0.0)
    n_x = len(ub_list)
    u_off = n_x
    v_off = n_x + B
    for _ in range(2 * B):
        ub_list.append(50.0)
        c_list.append(1.0)
    n_vars = len(ub_list)

    rows_i, cols_j, vals = [], [], []
    lb_c, ub_c = [], []

    for b, tx in enumerate(tx_list):
        for k, p in enumerate(prices):
            if (b, k) in var_map:
                rows_i.append(b)
                cols_j.append(var_map[(b, k)])
                vals.append(float(p))
        lb_c.append(float(tx["rem_k"]))
        ub_c.append(float(tx["rem_k"]))

    for k, p in enumerate(prices):
        rid = B + k
        for b in range(B):
            if (b, k) in var_map:
                rows_i.append(rid)
                cols_j.append(var_map[(b, k)])
                vals.append(1.0)
        cnt = float(avail_counter[p])
        lb_c.append(cnt)
        ub_c.append(cnt)

    for b, tx in enumerate(tx_list):
        rid = B + P + b
        for k in range(P):
            if (b, k) in var_map:
                rows_i.append(rid)
                cols_j.append(var_map[(b, k)])
                vals.append(1.0)
        rows_i.append(rid)
        cols_j.append(u_off + b)
        vals.append(-1.0)
        rows_i.append(rid)
        cols_j.append(v_off + b)
        vals.append(1.0)
        exp_n = max(1.0, round(tx["rem_k"] / avg_price_k))
        lb_c.append(exp_n)
        ub_c.append(exp_n)

    A = csc_matrix((vals, (rows_i, cols_j)), shape=(B + P + B, n_vars))
    integrality = np.zeros(n_vars, dtype=int)
    integrality[:n_x] = 1

    res = milp(
        c=np.array(c_list, dtype=float),
        integrality=integrality,
        bounds=Bounds(lb=np.zeros(n_vars), ub=np.array(ub_list, dtype=float)),
        constraints=LinearConstraint(A, lb=np.array(lb_c), ub=np.array(ub_c)),
        options={"time_limit": time_limit, "mip_rel_gap": 0.15},
    )
    if res.x is None:
        return None
    x = np.round(res.x[:n_x]).astype(int)
    out = {}
    for b, tx in enumerate(tx_list):
        d = {}
        for k, p in enumerate(prices):
            if (b, k) in var_map:
                val = int(x[var_map[(b, k)]])
                if val > 0:
                    d[p] = val
        out[tx["orig_idx"]] = d
    return out


def jalankan_solver(excel_path: str):
    t0 = time.time()
    wb = load_wb(excel_path)
    ws_s = wb["Summary"]
    s_rows = []
    for r in range(2, ws_s.max_row + 1):
        tid = ws_s.cell(r, 1).value
        if not tid:
            continue
        tot = int(ws_s.cell(r, 21).value or 0)
        assert tot % 500 == 0, f"Total bukan kelipatan 500: {tot}"
        s_rows.append({
            "orig_idx": len(s_rows),
            "id": str(tid).strip(),
            "tanggal": str(ws_s.cell(r, 2).value).strip(),
            "waktu": str(ws_s.cell(r, 3).value).strip(),
            "pembayaran": str(ws_s.cell(r, 4).value).strip(),
            "status": str(ws_s.cell(r, 5).value).strip(),
            "catatan": str(ws_s.cell(r, 6).value or "-").strip(),
            "nama_tagihan": str(ws_s.cell(r, 12).value or "").strip(),
            "total": tot,
            "rem_rp": tot,
        })

    ws_d = wb["Detail"]
    d_rows = []
    for r in range(2, ws_d.max_row + 1):
        p = ws_d.cell(r, 1).value
        if not p:
            continue
        h = int(ws_d.cell(r, 9).value or 0)
        assert h % 500 == 0, f"Harga item bukan kelipatan 500: {h}"
        nama = str(p).strip()
        d_rows.append({
            "idx": len(d_rows),
            "produk": nama,
            "qty": int(ws_d.cell(r, 2).value or 1),
            "harga_satuan": int(ws_d.cell(r, 3).value or 0),
            "harga": h,
            "tk": is_tk(nama),
        })

    assert sum(s["total"] for s in s_rows) == sum(d["harga"] for d in d_rows)

    # Pra-penugasan eksak untuk item berakhiran 500 (mis. Kacang koro Rp 3.500 -> nota Rp 148.500)
    preassigned = defaultdict(list)
    odd_items = [d for d in d_rows if d["harga"] % 1000 != 0]
    odd_txs = [s for s in s_rows if s["rem_rp"] % 1000 != 0]
    odd_item_ids = set()
    if odd_items:
        assert len(odd_items) == len(odd_txs), (
            f"Jumlah item ganjil 500 ({len(odd_items)}) != nota ganjil 500 ({len(odd_txs)})"
        )
        for tx, it in zip(
            sorted(odd_txs, key=lambda x: x["rem_rp"]),
            sorted(odd_items, key=lambda x: x["harga"]),
        ):
            assert tx["rem_rp"] >= it["harga"]
            preassigned[tx["orig_idx"]].append(it)
            tx["rem_rp"] -= it["harga"]
            odd_item_ids.add(it["idx"])

    # Setelah pra-penugasan, seluruh sisa nota dan item kelipatan Rp 1.000
    rem_d_rows = [d for d in d_rows if d["idx"] not in odd_item_ids]
    for d in rem_d_rows:
        assert d["harga"] % 1000 == 0
        d["harga_k"] = d["harga"] // 1000
    for s in s_rows:
        assert s["rem_rp"] % 1000 == 0
        s["rem_k"] = s["rem_rp"] // 1000

    avg_k = sum(d["harga_k"] for d in rem_d_rows) / len(rem_d_rows)
    avail = Counter(d["harga_k"] for d in rem_d_rows)
    tk_avail = Counter(d["harga_k"] for d in rem_d_rows if d["tk"])

    active_tx = [s for s in s_rows if s["rem_k"] > 0]
    delivery = sorted(
        [s for s in active_tx if s["pembayaran"] in ("Grab_Food", "Go_Food")],
        key=lambda x: x["rem_k"],
    )
    non_delivery = sorted(
        [s for s in active_tx if s["pembayaran"] not in ("Grab_Food", "Go_Food")],
        key=lambda x: x["rem_k"],
    )
    reserved_n = 14
    greedy_order = delivery + non_delivery[:-reserved_n]
    residual_tx = non_delivery[-reserved_n:]

    assigned_prices = {s["orig_idx"]: {} for s in s_rows if s["rem_k"] == 0}
    failed_greedy = []
    for tx in greedy_order:
        pref_cnt = max(1, round(tx["rem_k"] / avg_k))
        is_deliv = tx["pembayaran"] in ("Grab_Food", "Go_Food")
        sol = find_subset_dp(
            tx["rem_k"], avail, pref_cnt, tk_avail=tk_avail if is_deliv else None
        )
        if sol is None:
            failed_greedy.append(tx)
        else:
            assigned_prices[tx["orig_idx"]] = sol
            for p, c in sol.items():
                avail[p] -= c
                if avail[p] == 0:
                    del avail[p]
                if is_deliv and tk_avail.get(p, 0) > 0:
                    tk_avail[p] = max(0, tk_avail[p] - c)

    residual_tx = failed_greedy + residual_tx
    res_sol = solve_residual_milp(residual_tx, avail, avg_k, time_limit=15.0)
    assert res_sol is not None, "Residual MILP gagal menemukan solusi eksak!"
    assigned_prices.update(res_sol)

    # Validasi 100% eksak pada tahap harga
    used = Counter()
    for tx in s_rows:
        sol = assigned_prices[tx["orig_idx"]]
        assert sum(p * c for p, c in sol.items()) == tx["rem_k"]
        for p, c in sol.items():
            used[p] += c
    assert used == Counter(d["harga_k"] for d in rem_d_rows)

    # Tahap 2: Pasangkan baris Detail konkret ke tiap nota
    tk_pool = defaultdict(list)
    reg_pool = defaultdict(list)
    for d in rem_d_rows:
        (tk_pool if d["tk"] else reg_pool)[d["harga_k"]].append(d)

    tx_concrete = {}
    order_stage2 = sorted(
        s_rows,
        key=lambda s: (0 if s["pembayaran"] in ("Grab_Food", "Go_Food") else 1, s["orig_idx"]),
    )
    for tx in order_stage2:
        is_deliv = tx["pembayaran"] in ("Grab_Food", "Go_Food")
        sol = assigned_prices[tx["orig_idx"]]
        chosen = list(preassigned.get(tx["orig_idx"], []))
        seen_names = {it["produk"] for it in chosen}
        for p, cnt in sorted(sol.items()):
            for _ in range(cnt):
                primary = tk_pool[p] if is_deliv else reg_pool[p]
                secondary = reg_pool[p] if is_deliv else tk_pool[p]
                pool = primary if primary else secondary
                pick_idx = 0
                for idx, cand in enumerate(pool):
                    if cand["produk"] not in seen_names:
                        pick_idx = idx
                        break
                item = pool.pop(pick_idx)
                chosen.append(item)
                seen_names.add(item["produk"])
        assert sum(it["harga"] for it in chosen) == tx["total"]
        tx_concrete[tx["orig_idx"]] = chosen

    used_ids = [it["idx"] for items in tx_concrete.values() for it in items]
    assert len(used_ids) == len(d_rows) and len(set(used_ids)) == len(d_rows)
    print(
        f"Solver selesai dalam {time.time() - t0:.2f}s "
        f"({len(s_rows)}/{len(s_rows)} nota, {len(d_rows)}/{len(d_rows)} item, selisih Rp 0)"
    )
    return s_rows, d_rows, tx_concrete


def muat_master_barang(db: sqlite3.Connection) -> dict[str, dict]:
    rows = db.execute(
        """SELECT b.*, t.nama AS tenan_nama, t.kode_prefix AS tenan_prefix,
                  kb.model, kb.tipe_komisi, kb.nilai_komisi
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN kesepakatan_barang kb
             ON kb.barang_id = b.id AND kb.aktif = 1
           WHERE b.aktif = 1"""
    ).fetchall()
    return {r["nama"].strip().lower(): dict(r) for r in rows}


def label_aturan(brg: dict) -> str:
    if brg["model"] == "A":
        return f"Model A (Acuan Rp {brg['harga_acuan_tenan']:,})".replace(",", ".")
    if brg["tipe_komisi"] == "persen":
        n = brg["nilai_komisi"]
        s = f"{int(n)}" if float(n).is_integer() else f"{n}"
        return f"Model B · {s}%"
    return f"Model B · Rp {int(brg['nilai_komisi']):,}/pcs".replace(",", ".")


def ekspor_excel(s_rows, tx_concrete, master_by_name, out_path: str, periode_label: str):
    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(bold=True, color="FFFFFF")
    sub_fill = PatternFill("solid", fgColor="D9E1F2")
    bold_font = Font(bold=True)
    rupiah_fmt = "#,##0"

    ws1 = wb.active
    ws1.title = "Transaksi_Detail_Estimasi"
    h1 = [
        "ID Transaksi", "Tanggal", "Waktu", "Pembayaran", "Status",
        "Nama Tagihan", "Total Nota", "Kode Barang", "Produk", "Tenan",
        "Qty", "Harga Satuan", "Subtotal Item", "Aturan Komisi",
        "Komisi Toko", "Hak Tenan", "Catatan",
    ]
    ws1.append(h1)
    for col in range(1, len(h1) + 1):
        cell = ws1.cell(1, col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    ws2 = wb.create_sheet("Ringkasan_Per_Nota")
    h2 = [
        "ID Transaksi", "Tanggal", "Waktu", "Pembayaran", "Status",
        "Nama Tagihan", "Total Summary", "Total Estimasi", "Selisih",
        "Jumlah Baris Item", "Total Qty", "Total Komisi Toko", "Total Hak Tenan",
        "Rincian Item (Estimasi)",
    ]
    ws2.append(h2)
    for col in range(1, len(h2) + 1):
        cell = ws2.cell(1, col)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    rekap_produk = defaultdict(lambda: {"qty": 0, "omzet": 0, "komisi": 0, "hak": 0, "brg": None})
    rekap_tenan = defaultdict(lambda: {"qty": 0, "omzet": 0, "komisi": 0, "hak": 0})

    for tx in s_rows:
        items = tx_concrete[tx["orig_idx"]]
        nota_est = nota_qty = nota_komisi = nota_hak = 0
        desc_parts = []
        for it in items:
            brg = master_by_name[it["produk"].strip().lower()]
            ks = {
                "model": brg["model"] or "B",
                "tipe_komisi": brg["tipe_komisi"] or "persen",
                "nilai_komisi": brg["nilai_komisi"] or 0,
            }
            komisi_unit, _ = konsinyasi_app.hitung_komisi(
                ks, it["harga_satuan"], brg["harga_acuan_tenan"]
            )
            subtotal = it["harga"]
            komisi_tot = komisi_unit * it["qty"]
            hak_tot = subtotal - komisi_tot

            ws1.append([
                tx["id"], tx["tanggal"], tx["waktu"], tx["pembayaran"], tx["status"],
                tx["nama_tagihan"], tx["total"], brg["kode"], brg["nama"], brg["tenan_nama"],
                it["qty"], it["harga_satuan"], subtotal, label_aturan(brg),
                komisi_tot, hak_tot, "Estimasi pencocokan total",
            ])
            r_idx = ws1.max_row
            for c_num in (7, 12, 13, 15, 16):
                ws1.cell(r_idx, c_num).number_format = rupiah_fmt

            nota_est += subtotal
            nota_qty += it["qty"]
            nota_komisi += komisi_tot
            nota_hak += hak_tot
            desc_parts.append(f"{brg['nama']} x{it['qty']} ({brg['tenan_nama']})")

            rp = rekap_produk[(brg["tenan_nama"], brg["kode"])]
            rp["brg"] = brg
            rp["qty"] += it["qty"]
            rp["omzet"] += subtotal
            rp["komisi"] += komisi_tot
            rp["hak"] += hak_tot

            rt = rekap_tenan[brg["tenan_nama"]]
            rt["qty"] += it["qty"]
            rt["omzet"] += subtotal
            rt["komisi"] += komisi_tot
            rt["hak"] += hak_tot

        ws2.append([
            tx["id"], tx["tanggal"], tx["waktu"], tx["pembayaran"], tx["status"],
            tx["nama_tagihan"], tx["total"], nota_est, tx["total"] - nota_est,
            len(items), nota_qty, nota_komisi, nota_hak, "; ".join(desc_parts),
        ])
        r2 = ws2.max_row
        for c_num in (7, 8, 9, 12, 13):
            ws2.cell(r2, c_num).number_format = rupiah_fmt

    ws3 = wb.create_sheet("Rekap_Per_Tenan_Produk")
    ws3.append([f"REKAP PER TENAN ({periode_label} — 100% Eksak)"])
    ws3.cell(1, 1).font = Font(bold=True, size=12)
    h3a = ["Tenan", "Total Qty", "Total Omzet", "Komisi Toko", "Hak / Hutang Tenan"]
    ws3.append(h3a)
    for col in range(1, len(h3a) + 1):
        cell = ws3.cell(2, col)
        cell.fill = header_fill
        cell.font = header_font

    gt_qty = gt_omzet = gt_kom = gt_hak = 0
    for tenan_nama in sorted(rekap_tenan.keys()):
        d = rekap_tenan[tenan_nama]
        ws3.append([tenan_nama, d["qty"], d["omzet"], d["komisi"], d["hak"]])
        r3 = ws3.max_row
        for c_num in (3, 4, 5):
            ws3.cell(r3, c_num).number_format = rupiah_fmt
        gt_qty += d["qty"]
        gt_omzet += d["omzet"]
        gt_kom += d["komisi"]
        gt_hak += d["hak"]

    ws3.append(["GRAND TOTAL", gt_qty, gt_omzet, gt_kom, gt_hak])
    r_gt = ws3.max_row
    for col in range(1, 6):
        cell = ws3.cell(r_gt, col)
        cell.fill = sub_fill
        cell.font = bold_font
    for c_num in (3, 4, 5):
        ws3.cell(r_gt, c_num).number_format = rupiah_fmt

    ws3.append([])
    ws3.append(["RINCIAN PER PRODUK & TENAN"])
    ws3.cell(ws3.max_row, 1).font = Font(bold=True, size=12)
    h3b = ["Tenan", "Kode", "Produk", "Aturan Komisi", "Qty Terjual", "Total Omzet", "Komisi Toko", "Hak Tenan"]
    ws3.append(h3b)
    r_hdr = ws3.max_row
    for col in range(1, len(h3b) + 1):
        cell = ws3.cell(r_hdr, col)
        cell.fill = header_fill
        cell.font = header_font

    for (tenan_nama, kode) in sorted(rekap_produk.keys()):
        d = rekap_produk[(tenan_nama, kode)]
        brg = d["brg"]
        ws3.append([
            tenan_nama, kode, brg["nama"], label_aturan(brg),
            d["qty"], d["omzet"], d["komisi"], d["hak"],
        ])
        r3 = ws3.max_row
        for c_num in (6, 7, 8):
            ws3.cell(r3, c_num).number_format = rupiah_fmt

    for ws in (ws1, ws2, ws3):
        ws.freeze_panes = "A2" if ws != ws3 else None
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=8)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 3, 48)

    wb.save(out_path)
    print(f"File Excel estimasi tersimpan: {out_path}")
    return rekap_tenan


def update_database(
    db: sqlite3.Connection,
    s_rows,
    tx_concrete,
    master_by_name,
    skip_dates: set[str],
    batch_tag: str,
):
    """Perbarui nota di database (lewati tanggal overlap yang sudah terdetail)."""
    target_rows = [tx for tx in s_rows if tx["tanggal"] not in skip_dates]
    if not target_rows:
        raise RuntimeError("Tidak ada transaksi untuk diperbarui ke database.")

    sbk000 = db.execute("SELECT * FROM barang_titipan WHERE kode = 'SBK-000'").fetchone()

    id_map = {}
    for tx in target_rows:
        row = db.execute("SELECT id FROM penjualan WHERE nomor = ?", (tx["id"],)).fetchone()
        if not row:
            raise RuntimeError(f"Transaksi {tx['id']} tidak ditemukan di tabel penjualan.")
        id_map[tx["orig_idx"]] = row["id"]

    # 1. Hapus item lama & mutasi JUAL lama hanya untuk target_rows
    pid_list = list(id_map.values())
    placeholders = ",".join("?" for _ in pid_list)
    db.execute(f"DELETE FROM penjualan_item WHERE penjualan_id IN ({placeholders})", pid_list)
    db.execute(
        f"DELETE FROM mutasi_titipan WHERE ref_type = 'penjualan' AND ref_id IN ({placeholders})",
        pid_list,
    )

    # 2. Hapus penerimaan estimasi lama untuk batch_tag ini jika dijalankan ulang
    old_est_pids = [
        r["id"]
        for r in db.execute(
            "SELECT id FROM penerimaan WHERE nomor LIKE ?", (f"TER-EST-{batch_tag}-%",)
        ).fetchall()
    ]
    if old_est_pids:
        ph_est = ",".join("?" for _ in old_est_pids)
        db.execute(
            f"DELETE FROM mutasi_titipan WHERE ref_type = 'penerimaan' AND ref_id IN ({ph_est})",
            old_est_pids,
        )
        db.execute(f"DELETE FROM penerimaan_item WHERE penerimaan_id IN ({ph_est})", old_est_pids)
        db.execute(f"DELETE FROM penerimaan WHERE id IN ({ph_est})", old_est_pids)

    # 3. Sesuaikan sisa SBK-000 (atau bersihkan TER-POS-001 bila sudah 0)
    if sbk000:
        sisa_sbk000 = db.execute(
            "SELECT COALESCE(SUM(qty), 0) FROM penjualan_item WHERE barang_id = ?",
            (sbk000["id"],),
        ).fetchone()[0]
        ter_pos = db.execute("SELECT id FROM penerimaan WHERE nomor = 'TER-POS-001'").fetchone()
        if ter_pos:
            if sisa_sbk000 > 0:
                db.execute(
                    "UPDATE penerimaan_item SET qty = ? WHERE penerimaan_id = ? AND barang_id = ?",
                    (sisa_sbk000, ter_pos["id"], sbk000["id"]),
                )
                db.execute(
                    "UPDATE mutasi_titipan SET qty = ? WHERE ref_type = 'penerimaan' AND ref_id = ? AND barang_id = ?",
                    (sisa_sbk000, ter_pos["id"], sbk000["id"]),
                )
            else:
                db.execute(
                    "DELETE FROM mutasi_titipan WHERE ref_type = 'penerimaan' AND ref_id = ?",
                    (ter_pos["id"],),
                )
                db.execute("DELETE FROM penerimaan_item WHERE penerimaan_id = ?", (ter_pos["id"],))
                db.execute("DELETE FROM penerimaan WHERE id = ?", (ter_pos["id"],))
        db.execute(
            """UPDATE stok_titipan
                  SET qty = (SELECT COALESCE(SUM(qty), 0) FROM mutasi_titipan WHERE barang_id = ?),
                      updated_at = CURRENT_TIMESTAMP
                WHERE barang_id = ?""",
            (sbk000["id"], sbk000["id"]),
        )

    # 4. Buat penerimaan awal (disetujui) per Tenan sejumlah total qty terjual batch ini
    qty_by_tenan_barang = defaultdict(Counter)
    for tx in target_rows:
        for it in tx_concrete[tx["orig_idx"]]:
            brg = master_by_name[it["produk"].strip().lower()]
            qty_by_tenan_barang[brg["tenan_id"]][brg["id"]] += it["qty"]

    tenan_prefix_by_id = {
        r["id"]: r["kode_prefix"] for r in db.execute("SELECT id, kode_prefix FROM tenan").fetchall()
    }
    tgl_awal_batch = min(tx["tanggal"] for tx in target_rows)
    tgl_akhir_batch = max(tx["tanggal"] for tx in target_rows)

    for tid, b_counter in qty_by_tenan_barang.items():
        prefix = tenan_prefix_by_id[tid]
        items_terima = [{"barang_id": bid, "qty": q} for bid, q in b_counter.items()]
        konsinyasi_app.catat_penerimaan(
            db,
            tenan_id=tid,
            nomor=f"TER-EST-{batch_tag}-{prefix}",
            tanggal=tgl_awal_batch,
            items=items_terima,
            catatan=f"Stok awal otomatis untuk estimasi penjualan {tgl_awal_batch} s.d. {tgl_akhir_batch}",
            status="DISETUJUI",
        )

    # 5. Masukkan seluruh penjualan_item + mutasi JUAL + update header penjualan
    baris_item_masuk = 0
    for tx in target_rows:
        pid = id_map[tx["orig_idx"]]
        total_jual = 0
        total_komisi = 0
        for it in tx_concrete[tx["orig_idx"]]:
            brg = master_by_name[it["produk"].strip().lower()]
            ks = {
                "model": brg["model"] or "B",
                "tipe_komisi": brg["tipe_komisi"] or "persen",
                "nilai_komisi": brg["nilai_komisi"] or 0,
            }
            komisi_unit, tipe = konsinyasi_app.hitung_komisi(
                ks, it["harga_satuan"], brg["harga_acuan_tenan"]
            )
            hutang_unit = it["harga_satuan"] - komisi_unit
            db.execute(
                """INSERT INTO penjualan_item
                   (id, penjualan_id, barang_id, qty, harga_jual_saat_jual,
                    harga_acuan_tenan_saat_jual, model_saat_jual,
                    tipe_komisi_saat_jual, komisi_per_unit_saat_jual,
                    hutang_per_unit_saat_jual)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    konsinyasi_app.uid(), pid, brg["id"], it["qty"], it["harga_satuan"],
                    brg["harga_acuan_tenan"], ks["model"], tipe, komisi_unit, hutang_unit,
                ),
            )
            konsinyasi_app.tambah_mutasi(
                db, brg, "JUAL", -it["qty"], "penjualan", pid, tx["tanggal"]
            )
            total_jual += it["qty"] * it["harga_satuan"]
            total_komisi += it["qty"] * komisi_unit
            baris_item_masuk += 1

        assert total_jual == tx["total"], f"Total mismatch pada {tx['id']}: {total_jual} != {tx['total']}"
        db.execute(
            """UPDATE penjualan
                  SET kasir = ?, total_penjualan = ?, total_komisi = ?, total_akhir = ?
                WHERE id = ?""",
            ("Import POS (Estimasi)", total_jual, total_komisi, total_jual, pid),
        )

    # 6. Validasi konsistensi akhir
    stok_neg = db.execute("SELECT COUNT(*) FROM stok_titipan WHERE qty < 0").fetchone()[0]
    stok_pos = db.execute("SELECT COUNT(*) FROM stok_titipan WHERE qty > 0").fetchone()[0]
    assert stok_neg == 0, f"Ada stok negatif: {stok_neg}"
    assert stok_pos == 0, f"Ada sisa stok tak terduga: {stok_pos}"

    cek_all = db.execute(
        "SELECT COUNT(*), COALESCE(SUM(total_penjualan),0), COALESCE(SUM(total_komisi),0) FROM penjualan"
    ).fetchone()
    sisa_rekap = db.execute(
        """SELECT COUNT(*) FROM penjualan_item pi
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE b.kode = 'SBK-000'"""
    ).fetchone()[0]
    assert cek_all[0] == 390 and cek_all[1] == 19464500, f"Total DB mismatch: {cek_all[:]}"

    db.commit()
    print(f"DB terupdate sempurna!")
    print(f"  Batch diperbarui   : {len(target_rows)} nota ({tgl_awal_batch} s.d. {tgl_akhir_batch}), {baris_item_masuk} baris item (dilewati overlap: {len(s_rows) - len(target_rows)})")
    print(f"  Total DB (390 nota): omzet=Rp {cek_all[1]:,}, komisi=Rp {cek_all[2]:,}, sisa item SBK-000={sisa_rekap}".replace(",", "."))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input_excel", nargs="?", default=INPUT_EXCEL)
    parser.add_argument("output_excel", nargs="?", default=OUTPUT_EXCEL)
    parser.add_argument("--skip-dates", default="", help="Tanggal dipisahkan koma yang dilewati saat update DB (mis. 2026-11-27)")
    args = parser.parse_args()

    s_rows, d_rows, tx_concrete = jalankan_solver(args.input_excel)
    tgl_min = min(r["tanggal"] for r in s_rows)
    tgl_max = max(r["tanggal"] for r in s_rows)
    periode_label = f"{tgl_min} s.d. {tgl_max}"

    db = sqlite3.connect(konsinyasi_app.DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    master_by_name = muat_master_barang(db)
    missing = sorted({d["produk"] for d in d_rows if d["produk"].strip().lower() not in master_by_name})
    if missing:
        db.close()
        raise RuntimeError(f"Produk berikut tidak ditemukan di master barang_titipan aktif: {missing}")

    rekap_tenan = ekspor_excel(s_rows, tx_concrete, master_by_name, args.output_excel, periode_label)
    skip_set = {d.strip() for d in args.skip_dates.split(",") if d.strip()}
    batch_tag = tgl_min.replace("-", "") if not skip_set else min(
        r["tanggal"] for r in s_rows if r["tanggal"] not in skip_set
    ).replace("-", "")
    update_database(db, s_rows, tx_concrete, master_by_name, skip_set, batch_tag)

    print("\n--- Rekap File Excel Penuh per Tenan (" + periode_label + ") ---")
    for t_nama in sorted(rekap_tenan.keys()):
        d = rekap_tenan[t_nama]
        print(
            f"  {t_nama:12s} | qty={d['qty']:4d} | omzet=Rp {d['omzet']:10,} | komisi=Rp {d['komisi']:9,} | hak_tenan=Rp {d['hak']:10,}".replace(",", ".")
        )

    print("\n--- Total Akumulasi Database (20 Nov–3 Des 2026, bebas duplikat 27 Nov) ---")
    for r in db.execute(
        """SELECT t.nama, SUM(pi.qty) qty, SUM(pi.subtotal_penjualan) omzet,
                  SUM(pi.subtotal_komisi) komisi, SUM(pi.subtotal_hutang) hak
           FROM penjualan_item pi
           JOIN barang_titipan b ON b.id = pi.barang_id
           JOIN tenan t ON t.id = b.tenan_id
           GROUP BY t.id ORDER BY t.nama"""
    ).fetchall():
        print(
            f"  {r['nama']:12s} | qty={r['qty']:4d} | omzet=Rp {r['omzet']:10,} | komisi=Rp {r['komisi']:9,} | hak_tenan=Rp {r['hak']:10,}".replace(",", ".")
        )
    db.close()


if __name__ == "__main__":
    main()
