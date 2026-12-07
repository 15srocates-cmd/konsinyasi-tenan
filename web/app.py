"""Aplikasi web konsinyasi 'Tenan' — versi uji coba dengan SQLite.

Versi produksi memakai PostgreSQL (schema.sql). Logika bisnis di file ini
sengaja dibuat tetap sama supaya mudah dipindah ke psycopg later.
"""

from __future__ import annotations

import calendar
import json
import os
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (
    Flask, flash, g, jsonify, redirect, render_template,
    request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "konsinyasi.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema_sqlite.sql")

app = Flask(__name__)
app.secret_key = os.environ.get("KONSINYASI_SECRET_KEY", "konsinyasi-dev-only")


# ------------------------------------------------------------------
# Autentikasi & kewenangan (dapat diatur admin lewat /hak-akses)
# ------------------------------------------------------------------

ROLES = ("admin", "kasir", "manajer", "tenan")

PERMISSIONS = [
    ("dashboard.view", "Dashboard — lihat"),
    ("tenan.view", "Tenan & Kesepakatan — lihat"),
    ("tenan.edit", "Tenan & Kesepakatan — ubah"),
    ("barang.view", "Barang titipan — lihat"),
    ("barang.edit", "Barang titipan — tambah/ubah"),
    ("penerimaan.view", "Penerimaan — lihat"),
    ("penerimaan.edit", "Penerimaan — catat"),
    ("penerimaan.submit", "Penerimaan — ajukan (Tenan)"),
    ("validasi.view", "Validasi penerimaan — lihat di Dashboard"),
    ("validasi.edit", "Validasi penerimaan — setujui / tolak"),
    ("laporan_harian.view", "Laporan harian Tenan — lihat"),
    ("penjualan.view", "Penjualan — lihat"),
    ("penjualan.edit", "Penjualan — input manual"),
    ("kasir.use", "Kasir & struk — pakai"),
    ("retur.view", "Retur — lihat"),
    ("retur.edit", "Retur konsumen — catat"),
    ("retur.edit_tenan", "Retur ke Tenan — catat"),
    ("settlement.view", "Settlement — lihat"),
    ("settlement.edit", "Settlement — buat / ubah status"),
    ("users.view", "User — lihat"),
    ("users.edit", "User — tambah / nonaktifkan"),
    ("permissions.view", "Hak akses — lihat"),
    ("permissions.edit", "Hak akses — ubah"),
]

# Hak yang tidak boleh dicabut dari admin agar admin tidak mengunci diri sendiri.
ADMIN_LOCKED = {
    "users.view", "users.edit", "permissions.view", "permissions.edit",
    "validasi.view", "validasi.edit",
}

# Dipakai halaman "akses ditolak" untuk mengarahkan user ke menu yang masih ia punya.
MENU_FALLBACK = [
    ("dashboard.view", "dashboard", "Dashboard"),
    ("kasir.use", "kasir", "Kasir"),
    ("penjualan.view", "penjualan", "Penjualan"),
    ("barang.view", "barang", "Barang Titipan"),
    ("penerimaan.view", "penerimaan", "Penerimaan"),
    ("retur.view", "retur", "Retur"),
    ("settlement.view", "settlement", "Settlement"),
    ("users.view", "users", "User"),
    ("permissions.view", "hak_akses", "Hak Akses"),
]

DEFAULT_ACCESS = {
    "admin": {key for key, _ in PERMISSIONS},
    "kasir": {
        "dashboard.view", "barang.view", "penjualan.view", "penjualan.edit",
        "kasir.use", "retur.view", "retur.edit",
    },
    "manajer": {
        "dashboard.view", "barang.view", "penjualan.view",
        "retur.view", "settlement.view", "settlement.edit",
    },
    "tenan": {
        "penerimaan.view", "penerimaan.submit", "laporan_harian.view",
    },
}


def current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    return get_db().execute(
        "SELECT * FROM users WHERE id = ? AND aktif = 1", (user_id,)
    ).fetchone()


def can(permission: str, role: str | None = None) -> bool:
    if role is None:
        user = current_user()
        if not user:
            return False
        role = user["role"]
    row = get_db().execute(
        "SELECT allowed FROM role_permissions WHERE role = ? AND permission = ?",
        (role, permission),
    ).fetchone()
    if row is None:
        return permission in DEFAULT_ACCESS.get(role, set())
    return bool(row["allowed"])


def redirect_aman(user) -> str:
    """Tujuan redirect saat akses ditolak: menu pertama yang masih dimiliki user."""
    if user["role"] == "tenan":
        return url_for("portal")
    for key, endpoint, _ in MENU_FALLBACK:
        if can(key, user["role"]):
            return url_for(endpoint)
    return url_for("akses_ditolak")


@app.context_processor
def inject_user():
    return {"user": current_user(), "can": can}


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapper


def role_required(*roles):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                return redirect(url_for("login", next=request.path))
            if user["role"] not in roles:
                flash("Anda tidak memiliki kewenangan untuk halaman ini.", "err")
                return redirect(redirect_aman(user))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def permission_required(permission: str):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if not user:
                return redirect(url_for("login", next=request.path))
            if not can(permission):
                flash("Anda tidak memiliki kewenangan untuk halaman ini.", "err")
                # Jangan redirect ke / (dashboard): bisa memicu loop jika
                # dashboard.view yang dicabut. Pilih menu pertama yang masih aktif.
                return redirect(redirect_aman(user))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def uid() -> str:
    return str(uuid.uuid4())


def short_no(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def today() -> str:
    return date.today().isoformat()


def rupiah(value) -> str:
    return f"{int(value or 0):,}".replace(",", ".")


app.jinja_env.filters["rupiah"] = rupiah


PERIODE_PENJUALAN = (
    ("hari_ini", "Hari ini"),
    ("7_hari", "7 hari terakhir"),
    ("30_hari", "30 hari terakhir"),
    ("bulan", "Per bulan"),
    ("semua", "Semua waktu"),
    ("custom", "Rentang sendiri"),
)


def _tanggal_aman(nilai, fallback: str) -> str:
    try:
        return date.fromisoformat(nilai).isoformat()
    except (TypeError, ValueError):
        return fallback


def _bulan_aman(nilai: str | None, fallback: str) -> str:
    try:
        bagian = (nilai or "").strip().split("-")
        if len(bagian) == 2:
            tahun, bulan = int(bagian[0]), int(bagian[1])
            if 2000 <= tahun <= 2100 and 1 <= bulan <= 12:
                return f"{tahun:04d}-{bulan:02d}"
    except (TypeError, ValueError):
        pass
    return fallback


def filter_waktu_penjualan(args, db=None) -> tuple[str, str, str]:
    """Ambil rentang tanggal untuk analitik Penjualan."""
    hari_ini = date.today()
    awal = (hari_ini - timedelta(days=29)).isoformat()
    akhir = hari_ini.isoformat()
    periode = args.get("periode") or "30_hari"

    if periode == "hari_ini":
        awal = akhir = hari_ini.isoformat()
    elif periode == "7_hari":
        awal = (hari_ini - timedelta(days=6)).isoformat()
    elif periode == "30_hari":
        awal = (hari_ini - timedelta(days=29)).isoformat()
    elif periode == "bulan":
        bulan_str = _bulan_aman(args.get("bulan"), hari_ini.strftime("%Y-%m"))
        tahun, bln = int(bulan_str[:4]), int(bulan_str[5:7])
        hari_akhir = calendar.monthrange(tahun, bln)[1]
        awal = date(tahun, bln, 1).isoformat()
        akhir = date(tahun, bln, hari_akhir).isoformat()
    elif periode == "semua":
        if db is not None:
            batas = db.execute(
                "SELECT MIN(tanggal) AS t_awal, MAX(tanggal) AS t_akhir FROM penjualan"
            ).fetchone()
            if batas and batas["t_awal"] and batas["t_akhir"]:
                awal = batas["t_awal"]
                akhir = batas["t_akhir"]
    elif periode == "custom":
        awal = _tanggal_aman(args.get("tanggal_awal"), awal)
        akhir = _tanggal_aman(args.get("tanggal_akhir"), akhir)
        if awal > akhir:
            awal, akhir = akhir, awal
        if akhir > hari_ini.isoformat():
            akhir = hari_ini.isoformat()
        if (date.fromisoformat(akhir) - date.fromisoformat(awal)).days > 365:
            awal = (date.fromisoformat(akhir) - timedelta(days=365)).isoformat()
    else:
        periode = "30_hari"
    return awal, akhir, periode


NAMA_BULAN_ID = [
    "", "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
NAMA_HARI_ID = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


def _rupiah_singkat(nilai: int) -> str:
    n = int(nilai or 0)
    if n <= 0:
        return ""
    if n >= 1_000_000:
        jt = n / 1_000_000
        return f"{jt:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " jt"
    if n >= 1_000:
        rb = round(n / 1_000)
        return f"{rb} rb"
    return str(n)


def kalender_penjualan_bulanan(db, bulan_str: str) -> dict:
    """Bangun data kalender heatmap (Senin–Minggu) untuk satu bulan YYYY-MM."""
    tahun, bln = int(bulan_str[:4]), int(bulan_str[5:7])
    hari_akhir = calendar.monthrange(tahun, bln)[1]
    awal = date(tahun, bln, 1).isoformat()
    akhir = date(tahun, bln, hari_akhir).isoformat()

    rows = db.execute(
        """SELECT p.tanggal,
                  COALESCE(SUM(pi.qty * pi.harga_jual_saat_jual), 0) AS penjualan,
                  COUNT(DISTINCT p.id) AS nota
           FROM penjualan p
           JOIN penjualan_item pi ON pi.penjualan_id = p.id
           WHERE p.tanggal BETWEEN ? AND ?
           GROUP BY p.tanggal""",
        (awal, akhir),
    ).fetchall()
    peta = {
        r["tanggal"]: {"penjualan": int(r["penjualan"] or 0), "nota": int(r["nota"] or 0)}
        for r in rows
    }

    nilai_aktif = [v["penjualan"] for v in peta.values() if v["penjualan"] > 0]
    total_bulan = sum(nilai_aktif)
    total_nota = sum(v["nota"] for v in peta.values())
    hari_aktif = len(nilai_aktif)
    rata_harian = int(round(total_bulan / hari_aktif)) if hari_aktif else 0
    maks_hari = max(nilai_aktif) if nilai_aktif else 0

    puncak = None
    if maks_hari > 0:
        tgl_max = max(peta.keys(), key=lambda t: peta[t]["penjualan"])
        wd_max = date.fromisoformat(tgl_max).weekday()
        puncak = {
            "tanggal": tgl_max,
            "hari": NAMA_HARI_ID[wd_max],
            "penjualan": peta[tgl_max]["penjualan"],
            "nota": peta[tgl_max]["nota"],
        }

    cal = calendar.Calendar(firstweekday=0)
    minggu_list = []
    for week in cal.monthdatescalendar(tahun, bln):
        baris = []
        for d in week:
            dalam_bulan = d.month == bln
            iso = d.isoformat()
            info = peta.get(iso, {"penjualan": 0, "nota": 0}) if dalam_bulan else {"penjualan": 0, "nota": 0}
            penj = info["penjualan"]
            nota = info["nota"]
            if not dalam_bulan or penj <= 0:
                level = 0
            elif maks_hari > 0 and penj >= maks_hari * 0.85:
                level = 4
            elif rata_harian > 0 and penj > rata_harian:
                level = 3
            elif rata_harian > 0 and penj >= rata_harian * 0.55:
                level = 2
            else:
                level = 1
            baris.append({
                "dalam_bulan": dalam_bulan,
                "tanggal": iso,
                "hari_num": d.day,
                "penjualan": penj,
                "nota": nota,
                "singkat": _rupiah_singkat(penj),
                "level": level,
                "is_puncak": bool(dalam_bulan and maks_hari > 0 and penj == maks_hari),
            })
        minggu_list.append(baris)

    prev_y, prev_m = (tahun - 1, 12) if bln == 1 else (tahun, bln - 1)
    next_y, next_m = (tahun + 1, 1) if bln == 12 else (tahun, bln + 1)

    return {
        "bulan": bulan_str,
        "nama_bulan": f"{NAMA_BULAN_ID[bln]} {tahun}",
        "bulan_prev": f"{prev_y:04d}-{prev_m:02d}",
        "bulan_next": f"{next_y:04d}-{next_m:02d}",
        "minggu": minggu_list,
        "total_bulan": total_bulan,
        "total_nota": total_nota,
        "hari_aktif": hari_aktif,
        "rata_harian": rata_harian,
        "maks_hari": maks_hari,
        "puncak": puncak,
    }


def ringkasan_penjualan(db, awal: str, akhir: str) -> dict:
    """Ringkasan Penjualan: subtotal item, terlaris, grafik jam, grafik hari."""
    total = db.execute(
        """SELECT COALESCE(SUM(pi.qty * pi.harga_jual_saat_jual), 0) AS penjualan,
                  COALESCE(SUM(pi.qty * pi.komisi_per_unit_saat_jual), 0) AS komisi,
                  COALESCE(SUM(pi.qty), 0) AS qty
           FROM penjualan p
           JOIN penjualan_item pi ON pi.penjualan_id = p.id
           WHERE p.tanggal BETWEEN ? AND ?""",
        (awal, akhir),
    ).fetchone()
    jumlah_nota = db.execute(
        "SELECT COUNT(*) AS n FROM penjualan WHERE tanggal BETWEEN ? AND ?",
        (awal, akhir),
    ).fetchone()["n"]

    terlaris = db.execute(
        """SELECT b.kode, b.nama, t.nama AS tenan,
                  SUM(pi.qty) AS qty_terjual,
                  SUM(pi.qty * pi.harga_jual_saat_jual) AS penjualan,
                  COUNT(DISTINCT p.id) AS jumlah_nota
           FROM penjualan_item pi
           JOIN penjualan p ON p.id = pi.penjualan_id
           JOIN barang_titipan b ON b.id = pi.barang_id
           JOIN tenan t ON t.id = b.tenan_id
           WHERE p.tanggal BETWEEN ? AND ?
             AND b.kode <> 'SBK-000'
           GROUP BY b.id, b.kode, b.nama, t.nama
           ORDER BY qty_terjual DESC, penjualan DESC
           LIMIT 10""",
        (awal, akhir),
    ).fetchall()

    per_hari = db.execute(
        """SELECT p.tanggal AS tanggal,
                  COALESCE(SUM(pi.qty * pi.harga_jual_saat_jual), 0) AS penjualan
           FROM penjualan p
           JOIN penjualan_item pi ON pi.penjualan_id = p.id
           WHERE p.tanggal BETWEEN ? AND ?
           GROUP BY p.tanggal ORDER BY p.tanggal""",
        (awal, akhir),
    ).fetchall()
    peta_hari = {r["tanggal"]: r["penjualan"] for r in per_hari}
    grafik_hari = []
    hari = date.fromisoformat(awal)
    akhir_hari = date.fromisoformat(akhir)
    while hari <= akhir_hari:
        iso = hari.isoformat()
        grafik_hari.append({"tanggal": iso, "penjualan": int(peta_hari.get(iso, 0) or 0)})
        hari += timedelta(days=1)

    per_jam = db.execute(
        """SELECT strftime('%H', p.created_at, 'localtime') AS jam,
                  COALESCE(SUM(pi.qty * pi.harga_jual_saat_jual), 0) AS penjualan
           FROM penjualan p
           JOIN penjualan_item pi ON pi.penjualan_id = p.id
           WHERE p.tanggal BETWEEN ? AND ?
           GROUP BY jam ORDER BY jam""",
        (awal, akhir),
    ).fetchall()
    peta_jam = {r["jam"]: r["penjualan"] for r in per_jam if r["jam"]}
    grafik_jam = [
        {
            "jam": f"{jam:02d}",
            "penjualan": int(peta_jam.get("00" if jam == 24 else f"{jam:02d}", 0) or 0),
        }
        for jam in range(7, 25)
    ]

    nama_hari_list = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
    penjualan_per_weekday = [0] * 7
    nota_per_weekday = [0] * 7
    for r in per_hari:
        wd = date.fromisoformat(r["tanggal"]).weekday()
        penjualan_per_weekday[wd] += int(r["penjualan"] or 0)
    nota_per_tgl = db.execute(
        """SELECT tanggal, COUNT(*) AS n
           FROM penjualan
           WHERE tanggal BETWEEN ? AND ?
           GROUP BY tanggal""",
        (awal, akhir),
    ).fetchall()
    for r in nota_per_tgl:
        wd = date.fromisoformat(r["tanggal"]).weekday()
        nota_per_weekday[wd] += int(r["n"] or 0)
    grafik_nama_hari = [
        {
            "hari": nama_hari_list[i],
            "penjualan": penjualan_per_weekday[i],
            "nota": nota_per_weekday[i],
        }
        for i in range(7)
    ]

    return {
        "total_penjualan": int(total["penjualan"] or 0),
        "total_komisi": int(total["komisi"] or 0),
        "total_qty": int(total["qty"] or 0),
        "jumlah_nota": int(jumlah_nota or 0),
        "terlaris": terlaris,
        "grafik_jam": grafik_jam,
        "grafik_hari": grafik_hari,
        "grafik_nama_hari": grafik_nama_hari,
        "maks_jam": max([r["penjualan"] for r in grafik_jam] + [1]),
        "maks_hari": max([r["penjualan"] for r in grafik_hari] + [1]),
        "maks_nama_hari": max([r["penjualan"] for r in grafik_nama_hari] + [1]),
    }


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        db = get_db()
        username = request.form.get("username", "").strip()
        user = db.execute(
            "SELECT * FROM users WHERE username = ? AND aktif = 1", (username,)
        ).fetchone()
        if user and check_password_hash(
            user["password_hash"], request.form.get("password", "")
        ):
            session.clear()
            session["user_id"] = user["id"]
            session["role"] = user["role"]
            session["nama"] = user["nama"]
            nxt = request.form.get("next") or request.args.get("next")
            if nxt and nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(
                url_for("portal" if user["role"] == "tenan" else "dashboard")
            )
        flash("Username atau password salah.", "err")
    return render_template("login.html", next=request.args.get("next", ""))


@app.route("/logout")
def logout():
    session.clear()
    flash("Anda sudah logout.", "ok")
    return redirect(url_for("login"))


@app.route("/profil", methods=["GET", "POST"])
@login_required
def profil():
    if request.method == "POST":
        baru = request.form.get("password_baru", "")
        if len(baru) < 4:
            flash("Password minimal 4 karakter.", "err")
        else:
            db = get_db()
            db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(baru), session["user_id"]),
            )
            db.commit()
            flash("Password berhasil diperbarui.", "ok")
        return redirect(url_for("profil"))
    return render_template("profil.html", user=current_user())


@app.route("/akses-ditolak")
@login_required
def akses_ditolak():
    user = current_user()
    if user["role"] == "tenan":
        menu = [("portal", "Portal Tenan")]
        for key, endpoint, label in [
            ("penerimaan.view", "penerimaan", "Input Titipan"),
            ("laporan_harian.view", "laporan_harian", "Laporan Harian"),
        ]:
            if can(key, user["role"]):
                menu.append((endpoint, label))
    else:
        menu = [
            (endpoint, label)
            for key, endpoint, label in MENU_FALLBACK
            if can(key, user["role"])
        ]
    return render_template("akses_ditolak.html", menu=menu)


@app.route("/users", methods=["GET", "POST"])
@permission_required("users.view")
def users():
    db = get_db()
    if request.method == "POST":
        if not can("users.edit"):
            flash("Anda tidak memiliki kewenangan untuk mengubah user.", "err")
            return redirect(url_for("users"))
        if request.form.get("aksi") == "toggle":
            db.execute(
                """UPDATE users
                   SET aktif = CASE WHEN aktif = 1 THEN 0 ELSE 1 END
                   WHERE id = ? AND id <> ?""",
                (request.form["user_id"], session["user_id"]),
            )
            db.commit()
            flash("Status user diperbarui.", "ok")
            return redirect(url_for("users"))

        role = request.form["role"]
        tenan_id = request.form.get("tenan_id") or None
        if role == "tenan" and not tenan_id:
            flash("User dengan role tenan wajib memilih Tenan.", "err")
        else:
            try:
                db.execute(
                    """INSERT INTO users
                       (id, username, password_hash, nama, role, tenan_id)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (uid(), request.form["username"].strip(),
                     generate_password_hash(request.form["password"]),
                     request.form["nama"].strip(), role, tenan_id),
                )
                db.commit()
                flash("User berhasil dibuat.", "ok")
            except sqlite3.IntegrityError:
                db.rollback()
                flash("Username sudah dipakai.", "err")
        return redirect(url_for("users"))

    rows = db.execute(
        """SELECT u.*, t.nama AS tenan
           FROM users u LEFT JOIN tenan t ON t.id = u.tenan_id
           ORDER BY u.role, u.username"""
    ).fetchall()
    tenans = db.execute("SELECT * FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
    return render_template("users.html", rows=rows, tenans=tenans)


@app.route("/hak-akses", methods=["GET", "POST"])
@permission_required("permissions.view")
def hak_akses():
    db = get_db()
    if request.method == "POST":
        if not can("permissions.edit"):
            flash("Anda tidak memiliki kewenangan untuk mengubah hak akses.", "err")
            return redirect(url_for("hak_akses"))
        for role in ROLES:
            for key, _ in PERMISSIONS:
                allowed = 1 if request.form.get(f"{role}|{key}") else 0
                if role == "admin" and key in ADMIN_LOCKED:
                    allowed = 1
                db.execute(
                    """INSERT INTO role_permissions (role, permission, allowed)
                       VALUES (?, ?, ?)
                       ON CONFLICT(role, permission) DO UPDATE SET allowed = excluded.allowed""",
                    (role, key, allowed),
                )
        db.commit()
        flash("Hak akses diperbarui.", "ok")
        return redirect(url_for("hak_akses"))

    rows = db.execute("SELECT * FROM role_permissions").fetchall()
    matrix = {(r["role"], r["permission"]): bool(r["allowed"]) for r in rows}
    return render_template(
        "hak_akses.html",
        permissions=PERMISSIONS,
        roles=ROLES,
        matrix=matrix,
        locked=ADMIN_LOCKED,
    )


@app.route("/portal")
@role_required("tenan")
def portal():
    """Portal read-only khusus Tenan: hanya data miliknya sendiri."""
    db = get_db()
    tenan_id = current_user()["tenan_id"]
    if not tenan_id:
        flash("User tenan belum terhubung ke data Tenan.", "err")
        return redirect(url_for("logout"))

    stok = db.execute(
        """SELECT b.kode, b.nama AS barang, s.qty
           FROM stok_titipan s
           JOIN barang_titipan b ON b.id = s.barang_id
           WHERE s.tenan_id = ? AND s.qty > 0
           ORDER BY b.kode""",
        (tenan_id,),
    ).fetchall()
    penjualan = db.execute(
        """SELECT p.nomor, p.tanggal, b.kode, b.nama AS barang,
                  pi.qty, pi.harga_jual_saat_jual,
                  pi.subtotal_penjualan, pi.subtotal_komisi, pi.subtotal_hutang
           FROM penjualan_item pi
           JOIN penjualan p ON p.id = pi.penjualan_id
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE b.tenan_id = ?
           ORDER BY p.tanggal DESC LIMIT 30""",
        (tenan_id,),
    ).fetchall()
    settlement = db.execute(
        """SELECT * FROM settlement
           WHERE tenan_id = ? ORDER BY periode_akhir DESC""",
        (tenan_id,),
    ).fetchall()

    total_hutang = db.execute(
        """SELECT COALESCE(SUM(pi.subtotal_hutang), 0)
           FROM penjualan_item pi
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE b.tenan_id = ?""",
        (tenan_id,),
    ).fetchone()[0]
    total_koreksi = db.execute(
        """SELECT COALESCE(SUM(rki.koreksi_hutang), 0)
           FROM retur_konsumen_item rki
           JOIN barang_titipan b ON b.id = rki.barang_id
           WHERE b.tenan_id = ?""",
        (tenan_id,),
    ).fetchone()[0]
    dibayar = db.execute(
        """SELECT COALESCE(SUM(total_bayar), 0)
           FROM settlement
           WHERE tenan_id = ? AND status = 'DIBAYAR'""",
        (tenan_id,),
    ).fetchone()[0]

    return render_template(
        "portal.html",
        stok=stok,
        penjualan=penjualan,
        settlement=settlement,
        total_hutang=total_hutang,
        total_koreksi=total_koreksi,
        dibayar=dibayar,
        sisa=total_hutang + total_koreksi - dibayar,
    )


@app.route("/portal/laporan-harian")
@role_required("tenan")
@permission_required("laporan_harian.view")
def laporan_harian():
    """Laporan harian khusus Tenan yang sedang login."""
    db = get_db()
    user = current_user()
    tenan_id = user["tenan_id"]
    if not tenan_id:
        flash("User tenan belum terhubung ke data Tenan.", "err")
        return redirect(url_for("logout"))
    tanggal = request.args.get("tanggal") or today()

    # Barang habis dihitung dari ledger sampai tanggal laporan.
    habis = db.execute(
        """SELECT b.kode, b.nama AS barang,
                  COALESCE(SUM(m.qty), 0) AS sisa,
                  MAX(CASE WHEN m.qty < 0 THEN m.tanggal END) AS terakhir_keluar
           FROM barang_titipan b
           JOIN mutasi_titipan m ON m.barang_id = b.id AND m.tanggal <= ?
           WHERE b.tenan_id = ? AND b.aktif = 1
           GROUP BY b.id
           HAVING COALESCE(SUM(m.qty), 0) <= 0
           ORDER BY b.kode""",
        (tanggal, tenan_id),
    ).fetchall()

    reject = []
    reject += [
        dict(r) for r in db.execute(
            """SELECT p.nomor, p.tanggal, b.kode, b.nama AS barang,
                      pi.qty, p.alasan_tolak AS alasan,
                      'Ditolak validasi' AS sumber
               FROM penerimaan p
               JOIN penerimaan_item pi ON pi.penerimaan_id = p.id
               JOIN barang_titipan b ON b.id = pi.barang_id
               WHERE p.tenan_id = ? AND p.status = 'DITOLAK'
                 AND COALESCE(DATE(p.validated_at), p.tanggal) = ?""",
            (tenan_id, tanggal),
        ).fetchall()
    ]
    reject += [
        dict(r) for r in db.execute(
            """SELECT p.nomor, r.tanggal, b.kode, b.nama AS barang,
                      ri.qty, r.alasan, 'Rusak (retur konsumen)' AS sumber
               FROM retur_konsumen r
               JOIN penjualan p ON p.id = r.penjualan_id
               JOIN retur_konsumen_item ri ON ri.retur_konsumen_id = r.id
               JOIN barang_titipan b ON b.id = ri.barang_id
               WHERE b.tenan_id = ? AND r.kondisi = 'tidak_bisa_dijual'
                 AND r.tanggal = ?""",
            (tenan_id, tanggal),
        ).fetchall()
    ]
    reject += [
        dict(r) for r in db.execute(
            """SELECT r.nomor, r.tanggal, b.kode, b.nama AS barang,
                      ri.qty, r.alasan, 'Retur ke Tenan' AS sumber
               FROM retur_tenan r
               JOIN retur_tenan_item ri ON ri.retur_tenan_id = r.id
               JOIN barang_titipan b ON b.id = ri.barang_id
               WHERE r.tenan_id = ? AND r.tanggal = ?""",
            (tenan_id, tanggal),
        ).fetchall()
    ]
    reject.sort(key=lambda r: (r["tanggal"], r["kode"]))

    expired = db.execute(
        """SELECT b.kode, b.nama AS barang,
                  MIN(COALESCE(pi.expired, b.expired)) AS expired,
                  SUM(pi.qty) AS qty_diterima
           FROM penerimaan p
           JOIN penerimaan_item pi ON pi.penerimaan_id = p.id
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE p.tenan_id = ? AND p.status = 'DISETUJUI'
             AND b.aktif = 1
             AND COALESCE(pi.expired, b.expired) IS NOT NULL
             AND COALESCE(pi.expired, b.expired) <= ?
           GROUP BY b.id
           ORDER BY expired, b.kode""",
        (tenan_id, tanggal),
    ).fetchall()

    return render_template(
        "laporan_harian.html",
        tanggal=tanggal, habis=habis, reject=reject, expired=expired,
    )


# ------------------------------------------------------------------
# Database
# ------------------------------------------------------------------

def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(reset: bool = False) -> None:
    if reset and os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        db.executescript(fh.read())

    # Migrasi ringan: database lama belum punya kolom diskon/charge/nama_pembeli.
    kolom = {r["name"] for r in db.execute("PRAGMA table_info(penjualan)")}
    for nama, ddl in [
        ("diskon", "INTEGER NOT NULL DEFAULT 0"),
        ("charge", "INTEGER NOT NULL DEFAULT 0"),
        ("total_akhir", "INTEGER NOT NULL DEFAULT 0"),
        ("nama_pembeli", "TEXT"),
    ]:
        if nama not in kolom:
            db.execute(f"ALTER TABLE penjualan ADD COLUMN {nama} {ddl}")
    db.execute(
        "UPDATE penjualan SET total_akhir = total_penjualan WHERE total_akhir = 0"
    )

    # Migrasi ringan: database lama belum punya status validasi penerimaan.
    kolom_penerimaan = {r["name"] for r in db.execute("PRAGMA table_info(penerimaan)")}
    for nama, ddl in [
        ("status", "TEXT NOT NULL DEFAULT 'DISETUJUI'"),
        ("created_by", "TEXT"),
        ("validated_by", "TEXT"),
        ("validated_at", "TEXT"),
        ("alasan_tolak", "TEXT"),
    ]:
        if nama not in kolom_penerimaan:
            db.execute(f"ALTER TABLE penerimaan ADD COLUMN {nama} {ddl}")
    db.execute(
        "UPDATE penerimaan SET status = 'DISETUJUI' "
        "WHERE status IS NULL OR status = ''"
    )

    # Migrasi ringan: database lama belum punya usulan barang baru.
    kolom_item = {r["name"] for r in db.execute("PRAGMA table_info(penerimaan_item)")}
    for nama in ("kode_usulan", "nama_usulan"):
        if nama not in kolom_item:
            db.execute(f"ALTER TABLE penerimaan_item ADD COLUMN {nama} TEXT")

    # Migrasi ringan: database lama belum memisahkan nama bank dari rekening.
    kolom_tenan = {r["name"] for r in db.execute("PRAGMA table_info(tenan)")}
    if "nama_bank" not in kolom_tenan:
        db.execute("ALTER TABLE tenan ADD COLUMN nama_bank TEXT")
        # Data lama menyimpan "BCA 123456" dalam satu kolom rekening.
        for r in db.execute(
            "SELECT id, rekening FROM tenan "
            "WHERE rekening IS NOT NULL AND rekening LIKE '% %'"
        ).fetchall():
            bank, _, nomor = r["rekening"].partition(" ")
            db.execute(
                "UPDATE tenan SET nama_bank = ?, rekening = ? WHERE id = ?",
                (bank.strip(), nomor.strip(), r["id"]),
            )

    # Migrasi: model/komisi dulu berlaku per Tenan, sekarang per barang.
    # Salin aturan lama ke tiap barang supaya transaksi tidak berubah.
    ada_tabel_baru = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        ("kesepakatan_barang",),
    ).fetchone()
    if ada_tabel_baru:
        kolom_ks_tenan = {
            r["name"] for r in db.execute("PRAGMA table_info(kesepakatan_tenan)")
        }
        punya_aturan_lama = {"model", "tipe_komisi", "nilai_komisi"} <= kolom_ks_tenan
        for b in db.execute("SELECT id, tenan_id FROM barang_titipan").fetchall():
            if kesepakatan_barang_aktif(db, b["id"]):
                continue
            ks_lama = None
            if punya_aturan_lama:
                ks_lama = db.execute(
                    """SELECT model, tipe_komisi, nilai_komisi
                       FROM kesepakatan_tenan
                       WHERE tenan_id = ? AND aktif = 1
                       ORDER BY berlaku_dari DESC LIMIT 1""",
                    (b["tenan_id"],),
                ).fetchone()
            if ks_lama:
                set_kesepakatan_barang(
                    db, b["id"], ks_lama["model"],
                    ks_lama["tipe_komisi"], ks_lama["nilai_komisi"],
                )
            else:
                pastikan_kesepakatan_barang(db, b["id"], b["tenan_id"])

    seed_permissions(db)

    # Database lama menyimpan tenan|penerimaan.view = 0. Aktifkan hak-hak baru
    # untuk alur Pengisi Tenan sekali saja, agar perubahan admin berikutnya
    # tidak ditimpa setiap kali aplikasi start.
    kunci_migrasi = "akses_pengisi_tenan_v1"
    if not db.execute(
        "SELECT 1 FROM migrasi WHERE nama = ?", (kunci_migrasi,)
    ).fetchone():
        for role, permission in [
            ("tenan", "penerimaan.view"),
            ("tenan", "penerimaan.submit"),
            ("tenan", "laporan_harian.view"),
            ("admin", "validasi.view"),
            ("admin", "validasi.edit"),
        ]:
            db.execute(
                "UPDATE role_permissions SET allowed = 1 "
                "WHERE role = ? AND permission = ?",
                (role, permission),
            )
        db.execute("INSERT INTO migrasi (nama) VALUES (?)", (kunci_migrasi,))

    seed_data(db)
    db.commit()
    db.close()


# ------------------------------------------------------------------
# Logika bisnis
# ------------------------------------------------------------------

def kesepakatan_aktif(db, tenan_id: str):
    """Aturan settlement (periode & jatuh tempo) yang aktif untuk Tenan."""
    return db.execute(
        """SELECT * FROM kesepakatan_tenan
           WHERE tenan_id = ? AND aktif = 1
           ORDER BY berlaku_dari DESC LIMIT 1""",
        (tenan_id,),
    ).fetchone()


def kesepakatan_barang_aktif(db, barang_id: str):
    """Aturan hutang/komisi yang aktif untuk satu barang."""
    return db.execute(
        """SELECT * FROM kesepakatan_barang
           WHERE barang_id = ? AND aktif = 1
           ORDER BY berlaku_dari DESC LIMIT 1""",
        (barang_id,),
    ).fetchone()


def set_kesepakatan_barang(db, barang_id: str, model: str, tipe: str, nilai):
    """Simpan aturan baru untuk barang; aturan lama diarsipkan."""
    if model not in ("A", "B") or tipe not in ("persen", "tetap"):
        raise ValueError("Model atau bentuk komisi tidak valid")
    nilai = float(nilai or 0)
    if nilai < 0 or (tipe == "persen" and nilai > 100):
        raise ValueError("Nilai komisi tidak valid")
    db.execute(
        "UPDATE kesepakatan_barang SET aktif = 0 WHERE barang_id = ? AND aktif = 1",
        (barang_id,),
    )
    db.execute(
        """INSERT INTO kesepakatan_barang
           (id, barang_id, model, tipe_komisi, nilai_komisi)
           VALUES (?, ?, ?, ?, ?)""",
        (uid(), barang_id, model, tipe, nilai),
    )


def pastikan_kesepakatan_barang(db, barang_id: str, tenan_id: str):
    """Buat aturan default jika barang belum punya aturan aktif."""
    if kesepakatan_barang_aktif(db, barang_id):
        return
    contoh = db.execute(
        """SELECT kb.model, kb.tipe_komisi, kb.nilai_komisi
           FROM kesepakatan_barang kb
           JOIN barang_titipan b ON b.id = kb.barang_id
           WHERE b.tenan_id = ? AND kb.aktif = 1
           ORDER BY kb.created_at LIMIT 1""",
        (tenan_id,),
    ).fetchone()
    if contoh:
        model, tipe, nilai = contoh["model"], contoh["tipe_komisi"], contoh["nilai_komisi"]
    else:
        model, tipe, nilai = "B", "persen", 0
    set_kesepakatan_barang(db, barang_id, model, tipe, nilai)


def hitung_komisi(ks, harga_jual: int, harga_acuan: int):
    """Kembalikan (komisi_per_unit, tipe_yang_disimpan).

    Model B: komisi sesuai aturan barang.
    Model A: komisi = margin = harga jual - harga acuan.
    """
    if ks is None:
        raise ValueError("Barang belum punya aturan kesepakatan aktif")
    if ks["model"] == "A":
        return int(harga_jual - harga_acuan), "tetap"
    if ks["tipe_komisi"] == "persen":
        return int(round(harga_jual * float(ks["nilai_komisi"]) / 100)), "persen"
    return int(ks["nilai_komisi"]), "tetap"


def tambah_mutasi(db, barang, jenis: str, qty: int, ref_type: str, ref_id: str, tanggal: str):
    db.execute(
        """INSERT INTO mutasi_titipan
           (id, tenan_id, barang_id, lokasi_id, jenis, qty, ref_type, ref_id, tanggal)
           VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)""",
        (uid(), barang["tenan_id"], barang["id"], jenis, qty, ref_type, ref_id, tanggal),
    )


def catat_penerimaan(db, tenan_id, nomor, tanggal, items, catatan="",
                     created_by=None, status="PENDING"):
    """Catat pengajuan penerimaan untuk barang yang sudah ada.

    Status PENDING tidak langsung mengubah stok. Stok hanya bertambah saat
    admin menyetujui lewat validasi_penerimaan(). Barang baru dibuat lewat
    menu Tenan → Input Barang, bukan lewat Penerimaan.
    """
    if status not in ("PENDING", "DISETUJUI", "DITOLAK"):
        raise ValueError("Status penerimaan tidak dikenal")
    pid = uid()
    db.execute(
        """INSERT INTO penerimaan
           (id, tenan_id, nomor, tanggal, catatan, status,
            created_by, validated_by, validated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            pid, tenan_id, nomor, tanggal, catatan, status, created_by,
            created_by if status == "DISETUJUI" else None,
            tanggal if status == "DISETUJUI" else None,
        ),
    )
    for item in items:
        barang_id = item.get("barang_id")
        if not barang_id:
            raise ValueError("Barang harus dipilih")
        barang = db.execute(
            "SELECT * FROM barang_titipan WHERE id = ?", (barang_id,)
        ).fetchone()
        if not barang or barang["tenan_id"] != tenan_id:
            raise ValueError("Barang tidak cocok dengan Tenan yang dipilih")
        expired = item.get("expired") or None

        qty = int(item["qty"])
        if qty <= 0:
            raise ValueError("Jumlah harus lebih dari 0")
        db.execute(
            """INSERT INTO penerimaan_item
               (id, penerimaan_id, barang_id, qty, expired,
                harga_acuan_saat_terima, kode_usulan, nama_usulan)
               VALUES (?, ?, ?, ?, ?, ?, NULL, NULL)""",
            (
                uid(), pid, barang["id"], qty, expired,
                barang["harga_acuan_tenan"],
            ),
        )
        if status == "DISETUJUI":
            tambah_mutasi(db, barang, "TERIMA", qty, "penerimaan", pid, tanggal)
    return pid


def validasi_penerimaan(db, pid, aksi, validator_id, alasan=""):
    """Setujui atau tolak pengajuan penerimaan dari dashboard admin."""
    row = db.execute("SELECT * FROM penerimaan WHERE id = ?", (pid,)).fetchone()
    if not row:
        raise ValueError("Pengajuan tidak ditemukan")
    if row["status"] != "PENDING":
        raise ValueError(f"Pengajuan sudah berstatus {row['status']}")

    if aksi == "approve":
        items = db.execute(
            """SELECT pi.*, b.nama AS barang
               FROM penerimaan_item pi
               JOIN barang_titipan b ON b.id = pi.barang_id
               WHERE pi.penerimaan_id = ?""",
            (pid,),
        ).fetchall()
        for item in items:
            barang = db.execute(
                "SELECT * FROM barang_titipan WHERE id = ?", (item["barang_id"],)
            ).fetchone()
            if item["kode_usulan"]:
                db.execute(
                    "UPDATE barang_titipan SET aktif = 1 WHERE id = ?",
                    (item["barang_id"],),
                )
            tambah_mutasi(
                db, barang, "TERIMA", item["qty"], "penerimaan", pid, row["tanggal"]
            )
        db.execute(
            """UPDATE penerimaan
               SET status = 'DISETUJUI', validated_by = ?, validated_at = ?,
                   alasan_tolak = NULL
               WHERE id = ?""",
            (validator_id, today(), pid),
        )
    elif aksi == "reject":
        alasan = (alasan or "").strip()
        if not alasan:
            raise ValueError("Alasan penolakan wajib diisi")
        db.execute(
            """UPDATE penerimaan
               SET status = 'DITOLAK', validated_by = ?, validated_at = ?,
                   alasan_tolak = ?
               WHERE id = ?""",
            (validator_id, today(), alasan, pid),
        )
    else:
        raise ValueError("Aksi validasi tidak dikenal")
    return aksi


def catat_penjualan(db, nomor, tanggal, kasir, items, metode="tunai",
                    uang_diterima=0, diskon=0, charge=0, nama_pembeli=""):
    if not items:
        raise ValueError("Minimal satu barang harus diisi")
    metode = metode if metode in ("tunai", "transfer", "qris") else "tunai"
    uang = int(uang_diterima or 0)
    diskon = int(diskon or 0)
    charge = int(charge or 0)
    pembeli = (nama_pembeli or "").strip()
    if diskon < 0 or charge < 0:
        raise ValueError("Diskon dan biaya tambahan tidak boleh negatif")
    penjualan_id = uid()
    db.execute(
        """INSERT INTO penjualan
           (id, nomor, tanggal, kasir, nama_pembeli, metode_bayar, uang_diterima, diskon, charge)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (penjualan_id, nomor, tanggal, kasir or "", pembeli, metode, uang, diskon, charge),
    )
    total_jual = 0
    total_komisi = 0
    for item in items:
        barang = db.execute("SELECT * FROM barang_titipan WHERE id = ?", (item["barang_id"],)).fetchone()
        if not barang:
            raise ValueError("Barang tidak ditemukan")
        qty = int(item["qty"])
        harga = int(item["harga_jual"])
        if qty <= 0 or harga < 0:
            raise ValueError("Jumlah dan harga tidak valid")

        stok = db.execute(
            """SELECT COALESCE(SUM(qty), 0) AS qty FROM stok_titipan
               WHERE tenan_id = ? AND barang_id = ?""",
            (barang["tenan_id"], barang["id"]),
        ).fetchone()["qty"]
        if qty > stok:
            raise ValueError(f"Stok {barang['kode']} hanya {stok}")

        ks = kesepakatan_barang_aktif(db, barang["id"])
        if ks is None:
            pastikan_kesepakatan_barang(db, barang["id"], barang["tenan_id"])
            ks = kesepakatan_barang_aktif(db, barang["id"])
        komisi, tipe = hitung_komisi(ks, harga, barang["harga_acuan_tenan"])
        hutang = harga - komisi

        db.execute(
            """INSERT INTO penjualan_item
               (id, penjualan_id, barang_id, qty, harga_jual_saat_jual,
                harga_acuan_tenan_saat_jual, model_saat_jual,
                tipe_komisi_saat_jual, komisi_per_unit_saat_jual,
                hutang_per_unit_saat_jual)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (uid(), penjualan_id, barang["id"], qty, harga,
             barang["harga_acuan_tenan"], ks["model"], tipe, komisi, hutang),
        )
        tambah_mutasi(db, barang, "JUAL", -qty, "penjualan", penjualan_id, tanggal)
        total_jual += qty * harga
        total_komisi += qty * komisi

    if diskon > total_jual:
        raise ValueError("Diskon tidak boleh lebih besar dari subtotal")
    total_akhir = total_jual + charge - diskon
    kembalian = max(0, uang - total_akhir) if metode == "tunai" else 0
    db.execute(
        """UPDATE penjualan
           SET total_penjualan = ?, total_komisi = ?, uang_diterima = ?, kembalian = ?,
               diskon = ?, charge = ?, total_akhir = ?
           WHERE id = ?""",
        (total_jual, total_komisi, uang, kembalian,
         diskon, charge, total_akhir, penjualan_id),
    )
    return penjualan_id


def catat_retur_konsumen(db, penjualan_item_id, qty, kondisi, alasan, tanggal):
    pi = db.execute(
        """SELECT pi.*, p.tanggal AS tanggal_jual, b.tenan_id
           FROM penjualan_item pi
           JOIN penjualan p ON p.id = pi.penjualan_id
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE pi.id = ?""",
        (penjualan_item_id,),
    ).fetchone()
    if not pi:
        raise ValueError("Item penjualan tidak ditemukan")
    qty = int(qty)
    if qty <= 0 or qty > pi["qty"]:
        raise ValueError(f"Jumlah retur harus antara 1 dan {pi['qty']}")

    koreksi_hutang = -qty * pi["hutang_per_unit_saat_jual"]
    koreksi_komisi = -qty * pi["komisi_per_unit_saat_jual"]

    rid = uid()
    db.execute(
        """INSERT INTO retur_konsumen
           (id, penjualan_id, tanggal, alasan, kondisi)
           VALUES (?, ?, ?, ?, ?)""",
        (rid, pi["penjualan_id"], tanggal, alasan or "", kondisi),
    )
    db.execute(
        """INSERT INTO retur_konsumen_item
           (id, retur_konsumen_id, penjualan_item_id, barang_id, qty,
            koreksi_hutang, koreksi_komisi)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (uid(), rid, pi["id"], pi["barang_id"], qty, koreksi_hutang, koreksi_komisi),
    )

    barang = db.execute("SELECT * FROM barang_titipan WHERE id = ?", (pi["barang_id"],)).fetchone()
    if kondisi == "bisa_dijual":
        tambah_mutasi(db, barang, "RETUR_KONSUMEN", qty, "retur_konsumen", rid, tanggal)
    else:
        tambah_mutasi(db, barang, "RETUR_TENAN", -qty, "retur_konsumen", rid, tanggal)
    return rid


def catat_retur_tenan(db, barang_id, qty, tanggal, alasan):
    barang = db.execute("SELECT * FROM barang_titipan WHERE id = ?", (barang_id,)).fetchone()
    if not barang:
        raise ValueError("Barang tidak ditemukan")
    qty = int(qty)
    if qty <= 0:
        raise ValueError("Jumlah harus lebih dari 0")
    rid = uid()
    db.execute(
        """INSERT INTO retur_tenan (id, tenan_id, nomor, tanggal, alasan)
           VALUES (?, ?, ?, ?, ?)""",
        (rid, barang["tenan_id"], short_no("RT"), tanggal, alasan or ""),
    )
    db.execute(
        """INSERT INTO retur_tenan_item (id, retur_tenan_id, barang_id, qty, expired)
           VALUES (?, ?, ?, ?, ?)""",
        (uid(), rid, barang_id, qty, barang["expired"]),
    )
    tambah_mutasi(db, barang, "RETUR_TENAN", -qty, "retur_tenan", rid, tanggal)
    return rid


def tanggal_jatuh_tempo(ks, periode_akhir: str) -> str:
    akhir = date.fromisoformat(periode_akhir)
    if ks and ks["periode_settlement"] == "mingguan":
        return (akhir + timedelta(days=1)).isoformat()
    try:
        hari = int(ks["jatuh_tempo"]) if ks else 5
    except (TypeError, ValueError):
        hari = 5
    tahun, bulan = (akhir.year + 1, 1) if akhir.month == 12 else (akhir.year, akhir.month + 1)
    hari = min(hari, calendar.monthrange(tahun, bulan)[1])
    return date(tahun, bulan, hari).isoformat()


def pastikan_kesepakatan_tenan(db, tenan_id: str):
    """Pastikan Tenan punya jadwal settlement aktif (default: mingguan Jumat–Kamis, bayar Jumat)."""
    ks = kesepakatan_aktif(db, tenan_id)
    if ks:
        return ks
    db.execute(
        """INSERT INTO kesepakatan_tenan
           (id, tenan_id, periode_settlement, cutoff, jatuh_tempo)
           VALUES (?, ?, 'mingguan', 'kamis', 'jumat')""",
        (uid(), tenan_id),
    )
    return kesepakatan_aktif(db, tenan_id)


def buat_settlement(db, tenan_id, awal, akhir):
    ks = pastikan_kesepakatan_tenan(db, tenan_id)

    penjualan = db.execute(
        """SELECT pi.barang_id,
                  SUM(pi.qty) AS qty,
                  SUM(pi.subtotal_penjualan) AS penjualan,
                  SUM(pi.subtotal_komisi) AS komisi
           FROM penjualan_item pi
           JOIN penjualan p ON p.id = pi.penjualan_id
           JOIN barang_titipan b ON b.id = pi.barang_id
           WHERE b.tenan_id = ? AND p.tanggal BETWEEN ? AND ?
           GROUP BY pi.barang_id""",
        (tenan_id, awal, akhir),
    ).fetchall()
    if not penjualan:
        raise ValueError("Tidak ada penjualan pada periode ini")

    koreksi = {
        row["barang_id"]: row["koreksi"]
        for row in db.execute(
            """SELECT rki.barang_id, SUM(rki.koreksi_hutang) AS koreksi
               FROM retur_konsumen_item rki
               JOIN retur_konsumen r ON r.id = rki.retur_konsumen_id
               JOIN barang_titipan b ON b.id = rki.barang_id
               WHERE b.tenan_id = ? AND r.tanggal BETWEEN ? AND ?
               GROUP BY rki.barang_id""",
            (tenan_id, awal, akhir),
        ).fetchall()
    }

    sid = uid()
    total_penjualan = total_komisi = total_koreksi = total_bayar = 0
    detail = []
    for row in penjualan:
        kor = int(koreksi.get(row["barang_id"], 0))
        netto = row["penjualan"] - row["komisi"] + kor
        detail.append((row, kor))
        total_penjualan += row["penjualan"]
        total_komisi += row["komisi"]
        total_koreksi += kor
        total_bayar += netto

    # Header dulu, baru item agar foreign key terpenuhi
    db.execute(
        """INSERT INTO settlement
           (id, tenan_id, periode_awal, periode_akhir, tanggal_jatuh_tempo,
            total_penjualan, total_komisi, total_koreksi, total_bayar)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (sid, tenan_id, awal, akhir, tanggal_jatuh_tempo(ks, akhir),
         total_penjualan, total_komisi, total_koreksi, total_bayar),
    )
    for row, kor in detail:
        db.execute(
            """INSERT INTO settlement_item
               (id, settlement_id, barang_id, qty_terjual, penjualan, komisi, koreksi)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (uid(), sid, row["barang_id"], row["qty"], row["penjualan"], row["komisi"], kor),
        )
    return sid


# ------------------------------------------------------------------
# Data contoh
# ------------------------------------------------------------------

def seed_permissions(db):
    for role in ROLES:
        for key, _ in PERMISSIONS:
            allowed = 1 if key in DEFAULT_ACCESS[role] else 0
            if role == "admin" and key in ADMIN_LOCKED:
                allowed = 1
            db.execute(
                """INSERT OR IGNORE INTO role_permissions (role, permission, allowed)
                   VALUES (?, ?, ?)""",
                (role, key, allowed),
            )


def seed_data(db):
    if db.execute("SELECT COUNT(*) FROM tenan").fetchone()[0] > 0:
        return

    tenans = [
        ("SD", "Sari Dagang", "0812-1111", "BCA", "123456"),
        ("MN", "Mitra Niaga", "0813-2222", "Mandiri", "654321"),
        ("BJ", "Bumi Jaya", "0814-3333", "BNI", "111222"),
        ("SBK", "Sukabakmi", "0815-4444", "BCA", "888999"),
    ]
    for kode, nama, kontak, bank, rekening in tenans:
        db.execute(
            """INSERT INTO tenan
               (id, kode_prefix, nama, kontak, nama_bank, rekening)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (uid(), kode, nama, kontak, bank, rekening),
        )

    by_kode = {r["kode_prefix"]: r["id"] for r in db.execute("SELECT * FROM tenan")}
    # Periode settlement tetap berlaku per Tenan.
    kesepakatans = [
        (by_kode["SD"], "mingguan", "minggu", "senin"),
        (by_kode["MN"], "bulanan", "akhir_bulan", "5"),
        (by_kode["BJ"], "mingguan", "minggu", "senin"),
        (by_kode["SBK"], "mingguan", "minggu", "senin"),
    ]
    for tenan_id, periode, cutoff, tempo in kesepakatans:
        db.execute(
            """INSERT INTO kesepakatan_tenan
               (id, tenan_id, periode_settlement, cutoff, jatuh_tempo)
               VALUES (?, ?, ?, ?, ?)""",
            (uid(), tenan_id, periode, cutoff, tempo),
        )

    # Barang lama dipertahankan sebagai data uji Model A/B, tapi disembunyikan
    # dari daftar menu (aktif = 0). Menu yang tampil adalah produk Sukabakmi.
    barangs = [
        (by_kode["SD"], "SD-001", "Kopi A", 10000, 15000, 0),
        (by_kode["SD"], "SD-002", "Kopi B", 12000, 18000, 0),
        (by_kode["MN"], "MN-001", "Teh B", 8000, 12000, 0),
        (by_kode["BJ"], "BJ-001", "Gula C", 9000, 12000, 0),
    ]
    produk_sbk = [
        ("SBK-001", "Suka Chili Oil", 22000),
        ("SBK-002", "Suka Laksa", 25000),
        ("SBK-003", "Suka Maka", 25000),
        ("SBK-004", "Suka Original Jamur/Rebus", 19000),
        ("SBK-005", "Bakso Rebus", 19000),
        ("SBK-006", "Pangsit Rebus (2 pcs)", 5000),
        ("SBK-007", "Bakso Goreng", 7000),
        ("SBK-008", "Lumpia Kulit Tahu Ayam", 20000),
        ("SBK-009", "Lumpia Kulit Tahu Udang", 20000),
        ("SBK-010", "Siomay Ayam", 20000),
        ("SBK-011", "Siomay Noki", 20000),
        ("SBK-012", "Siomay Udang", 20000),
        ("SBK-013", "Siomay Cumi", 20000),
        ("SBK-014", "Siomay Kepiting", 20000),
        ("SBK-015", "Hakau", 20000),
        ("SBK-016", "Hlaitkau", 20000),
        ("SBK-017", "Ajk Minekar", 5000),
        ("SBK-018", "Liang Tea", 10000),
    ]
    for kode, nama, jual in produk_sbk:
        acuan = int(round(jual * 0.6 / 500) * 500)
        barangs.append((by_kode["SBK"], kode, nama, acuan, jual, 1))

    for tenan_id, kode, nama, acuan, jual, aktif in barangs:
        db.execute(
            """INSERT INTO barang_titipan
               (id, tenan_id, kode, nama, harga_acuan_tenan, harga_jual, aktif)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (uid(), tenan_id, kode, nama, acuan, jual, aktif),
        )

    by_barang = {r["kode"]: r for r in db.execute("SELECT * FROM barang_titipan")}

    # Aturan komisi sekarang berbeda per barang (bukan lagi per Tenan).
    aturan_contoh = {
        by_kode["SD"]: ("B", "persen", 20),
        by_kode["MN"]: ("B", "tetap", 2000),
        by_kode["BJ"]: ("A", "tetap", 0),
        by_kode["SBK"]: ("B", "persen", 20),
    }
    for kode, b in by_barang.items():
        model, tipe, nilai = aturan_contoh[b["tenan_id"]]
        if kode == "SBK-018":
            nilai = 15  # contoh komisi berbeda di dalam satu Tenan
        set_kesepakatan_barang(db, b["id"], model, tipe, nilai)

    penerimaan_seed = [("SD", "SD-001", 100), ("SD", "SD-002", 50),
                       ("MN", "MN-001", 80), ("BJ", "BJ-001", 60)]
    for kode, _, _ in produk_sbk:
        penerimaan_seed.append(("SBK", kode, 30))
    nomor_by_tenan = {}
    for tenan_kode, barang_kode, qty in penerimaan_seed:
        tenan_id = by_kode[tenan_kode]
        nomor_by_tenan[tenan_kode] = nomor_by_tenan.get(tenan_kode, 0) + 1
        catat_penerimaan(
            db, tenan_id,
            f"TER-{tenan_kode}-{nomor_by_tenan[tenan_kode]:03d}",
            today(),
            [{"barang_id": by_barang[barang_kode]["id"], "qty": qty}],
            "Data contoh",
            status="DISETUJUI",
        )

    catat_penjualan(
        db, "JUAL-CONTO-001", today(), "Admin Contoh",
        [
            {"barang_id": by_barang["SD-001"]["id"], "qty": 30, "harga_jual": 15000},
            {"barang_id": by_barang["BJ-001"]["id"], "qty": 10, "harga_jual": 12000},
        ],
    )

    users_contoh = [
        ("admin", "admin123", "Administrator", "admin", None),
        ("kasir", "kasir123", "Kasir Toko", "kasir", None),
        ("manajer", "manajer123", "Manajer", "manajer", None),
        ("tenan1", "tenan123", "Sukabakmi", "tenan", by_kode["SBK"]),
        ("tenan2", "tenan123", "Sari Dagang", "tenan", by_kode["SD"]),
    ]
    for username, password, nama, role, tenan_id in users_contoh:
        db.execute(
            """INSERT INTO users
               (id, username, password_hash, nama, role, tenan_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (uid(), username, generate_password_hash(password), nama, role, tenan_id),
        )


# ------------------------------------------------------------------
# Route
# ------------------------------------------------------------------

@app.route("/", methods=["GET", "POST"])
@permission_required("dashboard.view")
def dashboard():
    db = get_db()
    if request.method == "POST":
        if not can("validasi.edit"):
            flash("Anda tidak memiliki kewenangan untuk memvalidasi penerimaan.", "err")
            return redirect(url_for("dashboard"))
        try:
            aksi = validasi_penerimaan(
                db,
                request.form.get("penerimaan_id"),
                request.form.get("aksi"),
                current_user()["id"],
                request.form.get("alasan_tolak", ""),
            )
            db.commit()
            flash(
                "Penerimaan disetujui, stok sudah bertambah." if aksi == "approve"
                else "Penerimaan ditolak.",
                "ok",
            )
        except (ValueError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
        return redirect(url_for("dashboard"))

    hutang = db.execute(
        """WITH hutang_transaksi AS (
             SELECT b.tenan_id, SUM(pi.subtotal_hutang) AS hutang
             FROM penjualan_item pi
             JOIN barang_titipan b ON b.id = pi.barang_id
             GROUP BY b.tenan_id
           ),
           koreksi_retur AS (
             SELECT b.tenan_id, SUM(rki.koreksi_hutang) AS koreksi
             FROM retur_konsumen_item rki
             JOIN barang_titipan b ON b.id = rki.barang_id
             GROUP BY b.tenan_id
           ),
           dibayar AS (
             SELECT tenan_id, SUM(total_bayar) AS dibayar
             FROM settlement WHERE status = 'DIBAYAR'
             GROUP BY tenan_id
           )
           SELECT t.nama AS tenan,
                  COALESCE(h.hutang, 0) AS total_hutang,
                  COALESCE(k.koreksi, 0) AS total_koreksi,
                  COALESCE(d.dibayar, 0) AS sudah_dibayar,
                  COALESCE(h.hutang, 0) + COALESCE(k.koreksi, 0)
                    - COALESCE(d.dibayar, 0) AS sisa_hutang
           FROM tenan t
           LEFT JOIN hutang_transaksi h ON h.tenan_id = t.id
           LEFT JOIN koreksi_retur k ON k.tenan_id = t.id
           LEFT JOIN dibayar d ON d.tenan_id = t.id
           ORDER BY t.nama"""
    ).fetchall()
    jatuh_tempo = (
        date.today() + timedelta(days=7)
    ).isoformat()
    settlement_dekat = db.execute(
        """SELECT s.*, t.nama AS tenan FROM settlement s
           JOIN tenan t ON t.id = s.tenan_id
           WHERE s.status <> 'DIBAYAR' AND s.tanggal_jatuh_tempo <= ?
           ORDER BY s.tanggal_jatuh_tempo""",
        (jatuh_tempo,),
    ).fetchall()
    penjualan_terakhir = db.execute(
        "SELECT * FROM penjualan ORDER BY created_at DESC LIMIT 5"
    ).fetchall()

    # Grafik pendapatan 7 hari terakhir (termasuk hari tanpa transaksi).
    awal_grafik = (date.today() - timedelta(days=6)).isoformat()
    per_hari = db.execute(
        """SELECT tanggal,
                  COALESCE(SUM(total_akhir), 0) AS penjualan,
                  COALESCE(SUM(total_komisi), 0) AS pendapatan
           FROM penjualan
           WHERE tanggal >= ?
           GROUP BY tanggal
           ORDER BY tanggal""",
        (awal_grafik,),
    ).fetchall()
    peta = {r["tanggal"]: r for r in per_hari}
    grafik = []
    for i in range(6, -1, -1):
        tanggal = (date.today() - timedelta(days=i)).isoformat()
        r = peta.get(tanggal)
        grafik.append(
            {
                "tanggal": tanggal,
                "penjualan": r["penjualan"] if r else 0,
                "pendapatan": r["pendapatan"] if r else 0,
            }
        )
    grafik_maks = max(
        [r["penjualan"] for r in grafik] + [r["pendapatan"] for r in grafik] + [1]
    )

    pending_validasi = []
    if can("validasi.view"):
        pending_validasi = db.execute(
            """SELECT p.*, t.nama AS tenan, u.nama AS pengisi,
                      COUNT(pi.id) AS jumlah_item, SUM(pi.qty) AS total_qty,
                      MAX(pi.kode_usulan) AS kode_usulan,
                      MAX(pi.nama_usulan) AS nama_usulan
               FROM penerimaan p
               JOIN tenan t ON t.id = p.tenan_id
               LEFT JOIN users u ON u.id = p.created_by
               LEFT JOIN penerimaan_item pi ON pi.penerimaan_id = p.id
               WHERE p.status = 'PENDING'
               GROUP BY p.id
               ORDER BY p.tanggal, p.created_at"""
        ).fetchall()

    return render_template(
        "dashboard.html",
        hutang=hutang,
        settlement_dekat=settlement_dekat,
        penjualan_terakhir=penjualan_terakhir,
        grafik=grafik,
        grafik_maks=grafik_maks,
        pending_validasi=pending_validasi,
    )


def prefix_dari_nama(nama: str) -> str:
    """Kode prefix = huruf pertama dari setiap kata pada nama Tenan."""
    return "".join(
        kata[0] for kata in (nama or "").split() if kata
    ).upper()[:10]


def kode_barang_berikutnya(db, tenan_id: str) -> str:
    """Nomor kode barang otomatis: PREFIX-001, PREFIX-002, ... per Tenan."""
    tenan = db.execute(
        "SELECT kode_prefix FROM tenan WHERE id = ?", (tenan_id,)
    ).fetchone()
    if not tenan:
        raise ValueError("Tenan tidak ditemukan")
    prefix = tenan["kode_prefix"].upper()
    baris = db.execute(
        "SELECT kode FROM barang_titipan WHERE kode LIKE ?", (prefix + "-%",)
    ).fetchall()
    terbesar = 0
    lebar = 3
    for r in baris:
        ekor = r["kode"].rsplit("-", 1)[-1]
        if not ekor.isdigit():
            continue
        angka = int(ekor)
        terbesar = max(terbesar, angka)
        lebar = max(lebar, len(ekor))
    return f"{prefix}-{terbesar + 1:0{lebar}d}"


@app.route("/tenan", methods=["GET", "POST"])
@permission_required("tenan.view")
def tenan():
    db = get_db()
    if request.method == "POST":
        if not can("tenan.edit"):
            flash("Anda tidak memiliki kewenangan untuk mengubah Tenan.", "err")
            return redirect(url_for("tenan"))
        try:
            nama = request.form["nama"].strip()
            kode = request.form.get("kode_prefix", "").strip().upper() \
                or prefix_dari_nama(nama)
            if not nama or not kode:
                raise ValueError("Nama Tenan wajib diisi")
            tid_baru = uid()
            db.execute(
                """INSERT INTO tenan
                   (id, kode_prefix, nama, kontak, nama_bank, rekening)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    tid_baru, kode, nama, request.form.get("kontak", ""),
                    request.form.get("nama_bank", "").strip(),
                    request.form.get("rekening", "").strip(),
                ),
            )
            pastikan_kesepakatan_tenan(db, tid_baru)
            db.commit()
            flash("Tenan berhasil ditambahkan", "ok")
        except (sqlite3.IntegrityError, ValueError) as exc:
            db.rollback()
            flash(f"Gagal menambah Tenan: {exc}", "err")
        return redirect(url_for("tenan"))

    rows_mentah = db.execute(
        """SELECT t.*, k.periode_settlement, k.cutoff, k.jatuh_tempo
           FROM tenan t
           LEFT JOIN kesepakatan_tenan k
             ON k.tenan_id = t.id AND k.aktif = 1
           ORDER BY t.nama"""
    ).fetchall()
    rows = []
    for r in rows_mentah:
        data = dict(r)
        data["kode_barang_berikutnya"] = kode_barang_berikutnya(db, data["id"])
        rows.append(data)
    barang = db.execute(
        """SELECT b.*, t.nama AS tenan, COALESCE(s.qty, 0) AS stok,
                  kb.model AS aturan_model, kb.tipe_komisi AS aturan_tipe,
                  kb.nilai_komisi AS aturan_nilai
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN stok_titipan s
             ON s.barang_id = b.id AND s.tenan_id = b.tenan_id
           LEFT JOIN kesepakatan_barang kb
             ON kb.barang_id = b.id AND kb.aktif = 1
           WHERE b.aktif = 1 ORDER BY t.nama, b.kode"""
    ).fetchall()
    bisa_edit_barang = can("barang.edit")
    barang_per_tenan: dict[str, list[dict]] = {}
    for b in barang:
        item = {
            "kode": b["kode"],
            "nama": b["nama"],
            "harga_acuan": int(b["harga_acuan_tenan"] or 0),
            "harga_jual": int(b["harga_jual"] or 0),
            "stok": int(b["stok"] or 0),
            "aturan_model": b["aturan_model"] or "",
            "aturan_tipe": b["aturan_tipe"] or "",
            "aturan_nilai": b["aturan_nilai"] if b["aturan_nilai"] is not None else 0,
            "edit_url": (
                url_for("barang_edit", bid=b["id"], kembali="tenan")
                if bisa_edit_barang
                else None
            ),
        }
        barang_per_tenan.setdefault(b["tenan_id"], []).append(item)
    for r in rows:
        r["jumlah_barang"] = len(barang_per_tenan.get(r["id"], []))
    return render_template(
        "tenan.html",
        rows=rows,
        barang=barang,
        barang_per_tenan_json=json.dumps(barang_per_tenan),
    )


@app.route("/tenan/<tid>/edit", methods=["POST"])
@permission_required("tenan.edit")
def tenan_edit(tid):
    """Simpan perubahan dari popup Edit pada daftar Tenan."""
    db = get_db()
    row = db.execute("SELECT * FROM tenan WHERE id = ?", (tid,)).fetchone()
    if not row:
        flash("Tenan tidak ditemukan.", "err")
        return redirect(url_for("tenan"))

    kode = request.form.get("kode_prefix", "").strip().upper()
    nama = request.form.get("nama", "").strip()
    periode = request.form.get("periode_settlement", "mingguan")
    cutoff = request.form.get("cutoff", "minggu").strip() or "minggu"
    tempo = request.form.get("jatuh_tempo", "senin").strip() or "senin"

    if not kode or not nama:
        flash("Kode dan nama Tenan wajib diisi.", "err")
        return redirect(url_for("tenan"))
    if periode not in ("mingguan", "bulanan"):
        flash("Periode settlement tidak valid.", "err")
        return redirect(url_for("tenan"))

    try:
        bentrok = db.execute(
            "SELECT id FROM tenan WHERE kode_prefix = ? AND id <> ?", (kode, tid)
        ).fetchone()
        if bentrok:
            raise sqlite3.IntegrityError("Kode prefix sudah dipakai Tenan lain")

        # Jika prefix berubah, sesuaikan kode barang Tenan ini agar tetap konsisten.
        ubah_barang = []
        if kode != row["kode_prefix"]:
            awalan = row["kode_prefix"] + "-"
            for b in db.execute(
                "SELECT id, kode FROM barang_titipan WHERE tenan_id = ?", (tid,)
            ).fetchall():
                if not b["kode"].startswith(awalan):
                    continue
                kode_baru = kode + b["kode"][len(awalan) - 1:]
                ada = db.execute(
                    """SELECT id FROM barang_titipan
                       WHERE tenan_id = ? AND kode = ? AND id <> ?""",
                    (tid, kode_baru, b["id"]),
                ).fetchone()
                if ada:
                    raise sqlite3.IntegrityError(
                        f"Kode barang {kode_baru} sudah dipakai"
                    )
                ubah_barang.append((kode_baru, b["id"]))

        db.execute(
            """UPDATE tenan
                  SET kode_prefix = ?, nama = ?, kontak = ?,
                      nama_bank = ?, rekening = ?,
                      updated_at = CURRENT_TIMESTAMP
                WHERE id = ?""",
            (
                kode, nama, request.form.get("kontak", "").strip(),
                request.form.get("nama_bank", "").strip(),
                request.form.get("rekening", "").strip(), tid,
            ),
        )
        for kode_baru, bid in ubah_barang:
            db.execute(
                "UPDATE barang_titipan SET kode = ? WHERE id = ?", (kode_baru, bid)
            )

        kes = db.execute(
            """SELECT id FROM kesepakatan_tenan
               WHERE tenan_id = ? AND aktif = 1""",
            (tid,),
        ).fetchone()
        if kes:
            db.execute(
                """UPDATE kesepakatan_tenan
                      SET periode_settlement = ?, cutoff = ?, jatuh_tempo = ?,
                          updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?""",
                (periode, cutoff, tempo, kes["id"]),
            )
        else:
            db.execute(
                """INSERT INTO kesepakatan_tenan
                   (id, tenan_id, periode_settlement, cutoff, jatuh_tempo, berlaku_dari)
                   VALUES (?, ?, ?, ?, ?, CURRENT_DATE)""",
                (uid(), tid, periode, cutoff, tempo),
            )

        db.commit()
        flash("Data Tenan berhasil diperbarui.", "ok")
    except sqlite3.IntegrityError as exc:
        db.rollback()
        flash(f"Gagal memperbarui Tenan: {exc}", "err")
    return redirect(url_for("tenan"))


@app.route("/periode-tenan", methods=["POST"])
@app.route("/kesepakatan", methods=["POST"])  # URL lama, tetap diterima
@permission_required("tenan.edit")
def periode_tenan():
    """Perbarui periode pembayaran & jatuh tempo (bukan aturan komisi)."""
    db = get_db()
    tenan_id = request.form["tenan_id"]
    periode = request.form.get("periode_settlement", "mingguan")
    if periode not in ("mingguan", "bulanan"):
        flash("Periode settlement tidak valid.", "err")
        return redirect(url_for("tenan"))
    db.execute(
        "UPDATE kesepakatan_tenan SET aktif = 0 WHERE tenan_id = ? AND aktif = 1",
        (tenan_id,),
    )
    db.execute(
        """INSERT INTO kesepakatan_tenan
           (id, tenan_id, periode_settlement, cutoff, jatuh_tempo)
           VALUES (?, ?, ?, ?, ?)""",
        (
            uid(), tenan_id, periode,
            request.form.get("cutoff") or "minggu",
            request.form.get("jatuh_tempo") or "senin",
        ),
    )
    db.commit()
    flash("Periode settlement diperbarui", "ok")
    return redirect(url_for("tenan"))


@app.route("/kesepakatan-barang", methods=["GET", "POST"])
@permission_required("barang.view")
def kesepakatan_barang():
    """Atur model/komisi per barang (bisa berbeda dalam satu Tenan)."""
    db = get_db()
    if request.method == "POST":
        if not can("barang.edit"):
            flash("Anda tidak memiliki kewenangan mengubah aturan barang.", "err")
            if request.form.get("dari") == "tenan":
                return redirect(url_for("tenan"))
            return redirect(url_for("kesepakatan_barang"))
        barang_id = request.form.get("barang_id", "")
        try:
            if not db.execute(
                "SELECT 1 FROM barang_titipan WHERE id = ?", (barang_id,)
            ).fetchone():
                raise ValueError("Barang tidak ditemukan")
            set_kesepakatan_barang(
                db, barang_id,
                request.form.get("model", "B"),
                request.form.get("tipe_komisi", "persen"),
                request.form.get("nilai_komisi", 0),
            )
            db.commit()
            flash("Aturan kesepakatan barang diperbarui", "ok")
        except (ValueError, KeyError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
        if request.form.get("dari") == "tenan":
            return redirect(url_for("tenan"))
        return redirect(url_for("kesepakatan_barang"))

    rows = db.execute(
        """SELECT b.id, b.kode, b.nama AS barang, t.nama AS tenan,
                  kb.model, kb.tipe_komisi, kb.nilai_komisi, kb.berlaku_dari
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN kesepakatan_barang kb
             ON kb.barang_id = b.id AND kb.aktif = 1
           ORDER BY t.nama, b.kode"""
    ).fetchall()
    tenans = db.execute("SELECT * FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
    barangs = db.execute(
        """SELECT b.id, b.kode, b.nama, t.nama AS tenan
           FROM barang_titipan b JOIN tenan t ON t.id = b.tenan_id
           ORDER BY t.nama, b.kode"""
    ).fetchall()
    return render_template(
        "kesepakatan_barang.html", rows=rows, tenans=tenans, barangs=barangs
    )


@app.route("/barang", methods=["GET", "POST"])
@permission_required("barang.view")
def barang():
    db = get_db()
    if request.method == "POST":
        if not can("barang.edit"):
            flash("Anda tidak memiliki kewenangan untuk menambah barang.", "err")
            return redirect(url_for("barang"))
        bid = uid()
        try:
            tenan_id = request.form["tenan_id"]
            kode = kode_barang_berikutnya(db, tenan_id)
            model = request.form.get("model", "B")
            harga_acuan = 0 if model == "B" else int(request.form.get("harga_acuan") or 0)
            db.execute(
                """INSERT INTO barang_titipan
                   (id, tenan_id, kode, nama, harga_acuan_tenan, harga_jual, expired)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (bid, tenan_id, kode,
                 request.form["nama"].strip(), harga_acuan,
                 int(request.form.get("harga_jual") or 0),
                 request.form.get("expired") or None),
            )
            tipe = request.form.get("tipe_komisi", "persen")
            nilai = request.form.get("nilai_komisi", 0)
            set_kesepakatan_barang(db, bid, model, tipe, nilai)
            db.commit()
            ringkas = f"Model {model}"
            if model == "B":
                satuan = "%" if tipe == "persen" else ""
                ringkas += f", komisi {tipe} {nilai}{satuan}"
            flash(f"Barang {kode} ditambahkan ({ringkas})", "ok")
        except (sqlite3.IntegrityError, ValueError, KeyError) as exc:
            db.rollback()
            flash(f"Gagal menambah barang: {exc}", "err")
        return redirect(url_for("tenan") if request.form.get("dari") == "tenan" else url_for("barang"))

    rows = db.execute(
        """SELECT b.*, t.nama AS tenan, COALESCE(s.qty, 0) AS stok,
                  kb.model AS aturan_model, kb.tipe_komisi AS aturan_tipe,
                  kb.nilai_komisi AS aturan_nilai
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN stok_titipan s
             ON s.barang_id = b.id AND s.tenan_id = b.tenan_id
           LEFT JOIN kesepakatan_barang kb
             ON kb.barang_id = b.id AND kb.aktif = 1
           WHERE b.aktif = 1 ORDER BY t.nama, b.kode"""
    ).fetchall()
    tenans = db.execute("SELECT * FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
    return render_template("barang.html", rows=rows, tenans=tenans)


@app.route("/barang/<bid>/edit", methods=["GET", "POST"])
@permission_required("barang.edit")
def barang_edit(bid):
    db = get_db()
    row = db.execute("SELECT * FROM barang_titipan WHERE id = ?", (bid,)).fetchone()
    if not row:
        flash("Barang tidak ditemukan.", "err")
        return redirect(url_for("barang"))

    if request.method == "POST":
        try:
            tenan_id_baru = (request.form.get("tenan_id") or "").strip() or row["tenan_id"]
            kode_baru = request.form["kode"].strip().upper()
            pindah_tenan = tenan_id_baru != row["tenan_id"]

            if pindah_tenan:
                target = db.execute(
                    "SELECT * FROM tenan WHERE id = ?", (tenan_id_baru,)
                ).fetchone()
                if not target:
                    raise ValueError("Tenan tujuan tidak ditemukan.")
                if kode_baru == row["kode"]:
                    kode_baru = kode_barang_berikutnya(db, tenan_id_baru)

            model_baru = request.form.get("model", "B")
            harga_acuan_baru = (
                0 if model_baru == "B" else int(request.form.get("harga_acuan") or 0)
            )
            db.execute(
                """UPDATE barang_titipan
                      SET tenan_id = ?, kode = ?, nama = ?, harga_acuan_tenan = ?,
                          harga_jual = ?, expired = ?, aktif = ?
                    WHERE id = ?""",
                (
                    tenan_id_baru,
                    kode_baru,
                    request.form["nama"].strip(),
                    harga_acuan_baru,
                    int(request.form.get("harga_jual") or 0),
                    request.form.get("expired") or None,
                    1 if request.form.get("aktif") else 0,
                    bid,
                ),
            )
            if pindah_tenan:
                db.execute(
                    "UPDATE stok_titipan SET tenan_id = ? WHERE barang_id = ?",
                    (tenan_id_baru, bid),
                )
                db.execute(
                    "UPDATE mutasi_titipan SET tenan_id = ? WHERE barang_id = ?",
                    (tenan_id_baru, bid),
                )
                # Pindahkan nota penerimaan yang hanya berisi barang ini (jika nomor tidak bentrok).
                penerimaan_ids = db.execute(
                    """SELECT p.id, p.nomor
                       FROM penerimaan p
                       JOIN penerimaan_item pi ON pi.penerimaan_id = p.id
                       WHERE pi.barang_id = ?
                       GROUP BY p.id
                       HAVING COUNT(*) = (
                         SELECT COUNT(*) FROM penerimaan_item pi2 WHERE pi2.penerimaan_id = p.id
                       )""",
                    (bid,),
                ).fetchall()
                for pr in penerimaan_ids:
                    bentrok = db.execute(
                        "SELECT 1 FROM penerimaan WHERE tenan_id = ? AND nomor = ? AND id <> ?",
                        (tenan_id_baru, pr["nomor"], pr["id"]),
                    ).fetchone()
                    if not bentrok:
                        db.execute(
                            "UPDATE penerimaan SET tenan_id = ? WHERE id = ?",
                            (tenan_id_baru, pr["id"]),
                        )

            set_kesepakatan_barang(
                db, bid,
                model_baru,
                request.form.get("tipe_komisi", "persen"),
                request.form.get("nilai_komisi", 0),
            )
            db.commit()
            pesan = (
                f"Barang dipindahkan ke Tenan baru dengan kode {kode_baru}."
                if pindah_tenan
                else "Barang berhasil diperbarui."
            )
            flash(pesan, "ok")
            tujuan = request.form.get("kembali") or request.args.get("kembali")
            return redirect(url_for("tenan" if tujuan == "tenan" else "barang"))
        except (sqlite3.IntegrityError, ValueError) as exc:
            db.rollback()
            flash(f"Gagal memperbarui barang: {exc}", "err")

    tenan = db.execute(
        "SELECT nama FROM tenan WHERE id = ?", (row["tenan_id"],)
    ).fetchone()
    tenans = db.execute(
        "SELECT id, kode_prefix, nama FROM tenan WHERE aktif = 1 OR id = ? ORDER BY nama",
        (row["tenan_id"],),
    ).fetchall()
    aturan = kesepakatan_barang_aktif(db, bid)
    return render_template(
        "barang_edit.html",
        r=row,
        tenan=tenan["nama"],
        tenans=tenans,
        aturan=aturan,
        kembali=request.args.get("kembali", ""),
    )


@app.route("/penerimaan", methods=["GET", "POST"])
@permission_required("penerimaan.view")
def penerimaan():
    db = get_db()
    user = current_user()
    mode_tenan = user["role"] == "tenan"
    tenan_id_user = user["tenan_id"]

    if request.method == "POST":
        if not (can("penerimaan.submit") or can("penerimaan.edit")):
            flash("Anda tidak memiliki kewenangan untuk mengajukan penerimaan.", "err")
            return redirect(url_for("penerimaan"))
        try:
            tenan_id = tenan_id_user if mode_tenan else request.form.get("tenan_id")
            if not tenan_id:
                raise ValueError("Tenan harus dipilih")
            catat_penerimaan(
                db,
                tenan_id,
                request.form["nomor"].strip(),
                request.form.get("tanggal") or today(),
                [{
                    "barang_id": request.form.get("barang_id") or None,
                    "qty": request.form["qty"],
                    "expired": request.form.get("expired"),
                }],
                request.form.get("catatan", ""),
                created_by=user["id"],
                status="PENDING",
            )
            db.commit()
            flash("Pengajuan dikirim. Stok menunggu validasi admin.", "ok")
        except (ValueError, KeyError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
        return redirect(url_for("penerimaan"))

    params = []
    where = ""
    if mode_tenan:
        where = "WHERE p.tenan_id = ?"
        params.append(tenan_id_user)
    rows = db.execute(
        f"""SELECT p.*, t.nama AS tenan, u.nama AS pengisi,
                   COUNT(pi.id) AS jumlah_item, SUM(pi.qty) AS total_qty,
                   MAX(pi.kode_usulan) AS kode_usulan,
                   MAX(pi.nama_usulan) AS nama_usulan
            FROM penerimaan p
            JOIN tenan t ON t.id = p.tenan_id
            LEFT JOIN users u ON u.id = p.created_by
            LEFT JOIN penerimaan_item pi ON pi.penerimaan_id = p.id
            {where}
            GROUP BY p.id ORDER BY p.tanggal DESC, p.created_at DESC""",
        params,
    ).fetchall()

    if mode_tenan:
        tenans = db.execute(
            "SELECT * FROM tenan WHERE id = ?", (tenan_id_user,)
        ).fetchall()
        # Barang usulan yang ditolak tetap tampil di form Tenan yang bersangkutan
        # supaya bisa diajukan ulang tanpa duplikat kode.
        barangs = db.execute(
            """SELECT b.*, t.nama AS tenan FROM barang_titipan b
               JOIN tenan t ON t.id = b.tenan_id
               WHERE b.tenan_id = ?
               ORDER BY b.kode""",
            (tenan_id_user,),
        ).fetchall()
    else:
        tenans = db.execute("SELECT * FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
        barangs = db.execute(
            """SELECT b.*, t.nama AS tenan FROM barang_titipan b
               JOIN tenan t ON t.id = b.tenan_id
               WHERE b.aktif = 1 ORDER BY t.nama, b.kode"""
        ).fetchall()
    return render_template(
        "penerimaan.html", rows=rows, tenans=tenans, barangs=barangs,
        today=today(), mode_tenan=mode_tenan,
    )


@app.route("/penjualan", methods=["GET", "POST"])
@permission_required("penjualan.view")
def penjualan():
    db = get_db()
    if request.method == "POST":
        if not can("penjualan.edit"):
            flash("Anda tidak memiliki kewenangan untuk input penjualan.", "err")
            return redirect(url_for("penjualan"))
        items = []
        for i in range(1, 4):
            barang_id = request.form.get(f"barang_{i}")
            qty = request.form.get(f"qty_{i}")
            harga = request.form.get(f"harga_{i}")
            if barang_id and qty and harga:
                items.append({"barang_id": barang_id, "qty": qty, "harga_jual": harga})
        try:
            catat_penjualan(
                db,
                request.form["nomor"].strip(),
                request.form.get("tanggal") or today(),
                current_user()["nama"],
                items,
                metode=request.form.get("metode_bayar", "tunai"),
                uang_diterima=request.form.get("uang_diterima", 0),
                nama_pembeli=request.form.get("nama_pembeli", ""),
            )
            db.commit()
            flash("Penjualan dicatat", "ok")
        except (ValueError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
        return redirect(url_for("penjualan"))

    awal, akhir, periode = filter_waktu_penjualan(request.args, db)
    default_bulan = awal[:7] if periode == "bulan" else akhir[:7]
    if not request.args.get("bulan") and periode != "bulan":
        # Pilih bulan dengan transaksi terbanyak di rentang saat ini agar kalender langsung informatif.
        bln_ramai = db.execute(
            """SELECT substr(tanggal, 1, 7) AS bln, COUNT(*) AS n
               FROM penjualan
               WHERE tanggal BETWEEN ? AND ?
               GROUP BY bln ORDER BY n DESC, bln DESC LIMIT 1""",
            (awal, akhir),
        ).fetchone()
        if bln_ramai and bln_ramai["bln"]:
            default_bulan = bln_ramai["bln"]
    filter_bulan = _bulan_aman(request.args.get("bulan"), default_bulan)
    kalender = kalender_penjualan_bulanan(db, filter_bulan)
    rows = db.execute(
        """SELECT * FROM penjualan
           WHERE tanggal BETWEEN ? AND ?
           ORDER BY tanggal DESC, created_at DESC""",
        (awal, akhir),
    ).fetchall()
    return render_template(
        "penjualan.html", rows=rows,
        ringkasan=ringkasan_penjualan(db, awal, akhir),
        kalender=kalender,
        filter_awal=awal, filter_akhir=akhir, filter_bulan=filter_bulan,
        periode=periode, periode_opsi=PERIODE_PENJUALAN,
    )


@app.route("/penjualan/<pid>/detail")
@permission_required("penjualan.view")
def penjualan_detail(pid):
    """Detail item satu transaksi penjualan untuk popup di Riwayat Penjualan."""
    db = get_db()
    p = db.execute(
        """SELECT p.*,
                  strftime('%H:%M:%S', p.created_at, 'localtime') AS jam_lokal
           FROM penjualan p
           WHERE p.id = ?""",
        (pid,),
    ).fetchone()
    if not p:
        return jsonify({"ok": False, "error": "Transaksi tidak ditemukan."}), 404

    items = db.execute(
        """SELECT pi.qty, pi.harga_jual_saat_jual AS harga_jual,
                  pi.subtotal_penjualan AS subtotal,
                  pi.subtotal_komisi AS komisi,
                  pi.subtotal_hutang AS hutang,
                  b.kode, b.nama AS barang, t.nama AS tenan
           FROM penjualan_item pi
           JOIN barang_titipan b ON b.id = pi.barang_id
           JOIN tenan t ON t.id = b.tenan_id
           WHERE pi.penjualan_id = ?
           ORDER BY b.kode, b.nama""",
        (pid,),
    ).fetchall()
    return jsonify({
        "ok": True,
        "penjualan": {
            "id": p["id"],
            "nomor": p["nomor"],
            "tanggal": p["tanggal"],
            "jam": p["jam_lokal"] or "-",
            "kasir": p["kasir"] or "-",
            "nama_pembeli": p["nama_pembeli"] or "-",
            "metode_bayar": p["metode_bayar"],
            "total_penjualan": int(p["total_penjualan"] or 0),
            "total_komisi": int(p["total_komisi"] or 0),
            "total_hutang": int((p["total_penjualan"] or 0) - (p["total_komisi"] or 0)),
            "diskon": int(p["diskon"] or 0),
            "charge": int(p["charge"] or 0),
            "total_akhir": int(p["total_akhir"] or 0),
            "struk_url": url_for("struk", sid=p["id"]) if can("kasir.use") else None,
        },
        "items": [dict(r) for r in items],
    })


@app.route("/kasir", methods=["GET", "POST"])
@permission_required("kasir.use")
def kasir():
    """Layar kasir web: keranjang di browser, submit sekali ke server."""
    db = get_db()
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        items = payload.get("items") or []
        metode = payload.get("metode_bayar", "tunai")
        uang = payload.get("uang_diterima", 0)
        diskon = payload.get("diskon", 0)
        charge = payload.get("charge", 0)
        nama_pembeli = (payload.get("nama_pembeli") or "").strip()
        nama_kasir = current_user()["nama"]
        try:
            nomor = (
                "KAS-" + datetime.now().strftime("%Y%m%d") + "-"
                + uuid.uuid4().hex[:5].upper()
            )
            sid = catat_penjualan(
                db, nomor, today(), nama_kasir, items,
                metode=metode, uang_diterima=uang,
                diskon=diskon, charge=charge,
                nama_pembeli=nama_pembeli,
            )
            db.commit()
            return jsonify({"ok": True, "id": sid, "nomor": nomor})
        except (ValueError, sqlite3.IntegrityError, TypeError) as exc:
            db.rollback()
            return jsonify({"ok": False, "error": str(exc)}), 400

    barangs = db.execute(
        """SELECT b.*, t.nama AS tenan, COALESCE(s.qty, 0) AS stok
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN stok_titipan s
             ON s.barang_id = b.id AND s.tenan_id = b.tenan_id
           WHERE b.aktif = 1
           ORDER BY t.nama, b.kode"""
    ).fetchall()
    return render_template(
        "kasir.html",
        barangs=barangs,
        barangs_json=json.dumps([dict(r) for r in barangs]),
        today=today(),
        nama_kasir=current_user()["nama"],
    )


@app.route("/struk/<sid>")
@permission_required("kasir.use")
def struk(sid):
    db = get_db()
    penjualan = db.execute("SELECT * FROM penjualan WHERE id = ?", (sid,)).fetchone()
    if not penjualan:
        flash("Transaksi tidak ditemukan", "err")
        return redirect(url_for("kasir"))
    items = db.execute(
        """SELECT pi.*, b.kode, b.nama AS barang, t.nama AS tenan
           FROM penjualan_item pi
           JOIN barang_titipan b ON b.id = pi.barang_id
           JOIN tenan t ON t.id = b.tenan_id
           WHERE pi.penjualan_id = ?
           ORDER BY b.kode""",
        (sid,),
    ).fetchall()
    return render_template("struk.html", p=penjualan, items=items)


@app.route("/retur", methods=["GET", "POST"])
@permission_required("retur.view")
def retur():
    db = get_db()
    if request.method == "POST":
        jenis = request.form.get("jenis_form")
        if jenis == "konsumen" and not can("retur.edit"):
            flash("Anda tidak memiliki kewenangan untuk retur konsumen.", "err")
            return redirect(url_for("retur"))
        if jenis != "konsumen" and not can("retur.edit_tenan"):
            flash("Anda tidak memiliki kewenangan untuk retur ke Tenan.", "err")
            return redirect(url_for("retur"))
        try:
            if jenis == "konsumen":
                catat_retur_konsumen(
                    db,
                    request.form["penjualan_item_id"],
                    request.form["qty"],
                    request.form["kondisi"],
                    request.form.get("alasan", ""),
                    request.form.get("tanggal") or today(),
                )
                flash("Retur konsumen dicatat", "ok")
            else:
                catat_retur_tenan(
                    db,
                    request.form["barang_id"],
                    request.form["qty"],
                    request.form.get("tanggal") or today(),
                    request.form.get("alasan", ""),
                )
                flash("Retur ke Tenan dicatat", "ok")
            db.commit()
        except (ValueError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
        return redirect(url_for("retur"))

    barangs = db.execute(
        """SELECT b.*, t.nama AS tenan, COALESCE(s.qty, 0) AS stok
           FROM barang_titipan b
           JOIN tenan t ON t.id = b.tenan_id
           LEFT JOIN stok_titipan s
             ON s.barang_id = b.id AND s.tenan_id = b.tenan_id
           WHERE b.aktif = 1 ORDER BY t.nama, b.kode"""
    ).fetchall()
    retur_tenan_rows = db.execute(
        """SELECT r.*, t.nama AS tenan, SUM(ri.qty) AS total_qty
           FROM retur_tenan r
           JOIN tenan t ON t.id = r.tenan_id
           JOIN retur_tenan_item ri ON ri.retur_tenan_id = r.id
           GROUP BY r.id ORDER BY r.tanggal DESC"""
    ).fetchall()
    return render_template(
        "retur.html", barangs=barangs, retur_tenan_rows=retur_tenan_rows,
        today=today(),
    )


@app.route("/settlement", methods=["GET", "POST"])
@permission_required("settlement.view")
def settlement():
    db = get_db()
    if request.method == "POST":
        if not can("settlement.edit"):
            flash("Anda tidak memiliki kewenangan untuk mengubah settlement.", "err")
            return redirect(url_for("settlement"))
        tenan_id = request.form.get("tenan_id", "")
        awal_str = request.form["periode_awal"]
        akhir_str = request.form["periode_akhir"]
        try:
            if tenan_id == "__SEMUA__":
                semua = db.execute(
                    "SELECT id, nama FROM tenan WHERE aktif = 1 ORDER BY nama"
                ).fetchall()
                dibuat = []
                dilewati_ada = 0
                dilewati_kosong = 0
                for t in semua:
                    sudah = db.execute(
                        """SELECT 1 FROM settlement
                           WHERE tenan_id = ? AND periode_awal = ? AND periode_akhir = ?""",
                        (t["id"], awal_str, akhir_str),
                    ).fetchone()
                    if sudah:
                        dilewati_ada += 1
                        continue
                    try:
                        buat_settlement(db, t["id"], awal_str, akhir_str)
                        dibuat.append(t["nama"])
                    except ValueError:
                        dilewati_kosong += 1
                db.commit()
                if dibuat:
                    catatan = []
                    if dilewati_ada:
                        catatan.append(f"{dilewati_ada} sudah ada")
                    if dilewati_kosong:
                        catatan.append(f"{dilewati_kosong} tanpa penjualan")
                    ekor = f" ({', '.join(catatan)})" if catatan else ""
                    flash(
                        f"Berhasil membuat {len(dibuat)} settlement: {', '.join(dibuat)}{ekor}.",
                        "ok",
                    )
                else:
                    flash(
                        "Tidak ada settlement baru yang dibuat (sudah direkap atau belum ada penjualan pada periode ini).",
                        "err",
                    )
                return redirect(url_for("settlement"))

            sid = buat_settlement(db, tenan_id, awal_str, akhir_str)
            db.commit()
            flash("Settlement dibuat", "ok")
            return redirect(url_for("settlement_detail", sid=sid))
        except (ValueError, sqlite3.IntegrityError) as exc:
            db.rollback()
            flash(f"Gagal: {exc}", "err")
            return redirect(url_for("settlement"))

    rows = db.execute(
        """SELECT s.*, t.nama AS tenan, t.nama_bank, t.rekening, k.periode_settlement
           FROM settlement s
           JOIN tenan t ON t.id = s.tenan_id
           LEFT JOIN kesepakatan_tenan k
             ON k.tenan_id = s.tenan_id AND k.aktif = 1
           ORDER BY s.periode_akhir DESC, t.nama"""
    ).fetchall()
    tenans = db.execute("SELECT * FROM tenan WHERE aktif = 1 ORDER BY nama").fetchall()
    # Default siklus mingguan: Jumat s.d. Kamis (terakhir yang selesai), dibayar hari Jumat.
    hari_ini = date.today()
    selisih_kamis = (hari_ini.weekday() - 3) % 7
    akhir_default = hari_ini - timedelta(days=selisih_kamis)
    awal_default = akhir_default - timedelta(days=6)
    return render_template(
        "settlement.html", rows=rows, tenans=tenans,
        default_awal=awal_default.isoformat(), default_akhir=akhir_default.isoformat(),
    )


@app.route("/settlement/<sid>")
@permission_required("settlement.view")
def settlement_detail(sid):
    db = get_db()
    head = db.execute(
        """SELECT s.*, t.nama AS tenan, t.kode_prefix, t.kontak,
                  t.nama_bank, t.rekening
           FROM settlement s JOIN tenan t ON t.id = s.tenan_id
           WHERE s.id = ?""",
        (sid,),
    ).fetchone()
    if not head:
        flash("Settlement tidak ditemukan", "err")
        return redirect(url_for("settlement"))
    items = db.execute(
        """SELECT si.*, b.kode, b.nama AS barang
           FROM settlement_item si
           JOIN barang_titipan b ON b.id = si.barang_id
           WHERE si.settlement_id = ? ORDER BY b.kode""",
        (sid,),
    ).fetchall()
    total_qty = sum(int(r["qty_terjual"] or 0) for r in items)
    return render_template(
        "settlement_detail.html", s=head, items=items, total_qty=total_qty,
        dicetak_pada=datetime.now().strftime("%Y-%m-%d %H:%M"),
    )


@app.route("/settlement/<sid>/status", methods=["POST"])
@permission_required("settlement.edit")
def settlement_status(sid):
    db = get_db()
    target = request.form["status"]
    db.execute("UPDATE settlement SET status = ? WHERE id = ?", (target, sid))
    db.commit()
    flash(f"Status diperbarui menjadi {target}", "ok")
    return redirect(url_for("settlement_detail", sid=sid))


if __name__ == "__main__":
    import sys

    if "--init" in sys.argv:
        init_db(reset="--reset" in sys.argv)
        print(f"Database siap: {DB_PATH}")
    else:
        init_db()
        port = int(os.environ.get("PORT", "5000"))
        if os.environ.get("USE_WAITRESS") == "1":
            from waitress import serve
            serve(app, host="0.0.0.0", port=port)
        else:
            debug = os.environ.get("FLASK_DEBUG", "0") == "1"
            app.run(host="0.0.0.0", port=port, debug=debug)
