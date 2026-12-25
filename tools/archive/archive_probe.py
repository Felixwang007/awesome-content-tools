#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""archive_probe.py — 解压别人给的 tar / zip 之前，先量清楚"这一包会把什么东西写到哪儿"。

只用标准库。所有实验都在自己建的临时目录里做（逃逸目标也只逃到它的兄弟目录），
不会写到临时根之外。子命令：

    selftest                              断言本机这一份 CPython 的行为（退出码 0/1）
    tar      [--dir D] [--json F]         解包越界实验（相对路径 / 绝对路径 / 硬链接 / filter='data'）
    zip      [--dir D] [--json F]         zipfile 的 sanitize、手写循环、重名、大小写、后缀点、GBK 名、mtime
    bomb     [--mb 64]                    压缩比实测（默认 64MiB 零字节）
    compare                               用 PATH 上的 python3（若存在）再跑一遍 tar 电池，对比两个小版本

每个数字都是"本机本次"，换 CPython 小版本、换文件系统、换 Windows/POSIX 都要重跑。
"""

import argparse
import datetime
import io
import json
import os
import platform
import shutil
import struct
import sys
import tarfile
import tempfile
import time
import zipfile
import zlib

# ---------------------------------------------------------------- 基础设施

def _v():
    return "%d.%d.%d" % sys.version_info[:3]


def _mkroot(base=None):
    return tempfile.mkdtemp(prefix="arcprobe_", dir=base)


def _rm(root):
    shutil.rmtree(root, ignore_errors=True)


def _under(root, *parts):
    p = os.path.abspath(os.path.join(root, *parts))
    if not p.startswith(os.path.abspath(root)):
        raise RuntimeError("probe tried to build a path outside its sandbox: %r" % p)
    return p


# ---------------------------------------------------------------- tar 电池

def _tar_member(tf, name, data=b"x", typ=tarfile.REGTYPE, linkname=""):
    ti = tarfile.TarInfo(name)
    ti.type = typ
    ti.linkname = linkname
    ti.mtime = 1766496000  # 2025-12-23 固定，避免每次跑出不同数
    if typ == tarfile.REGTYPE:
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    else:
        tf.addfile(ti)


def tar_battery(base=None):
    """返回 dict：每条实验的 (结果名, 读数)。不抛异常，异常被记录成结果。"""
    root = _mkroot(base)
    out = {"python": _v(), "platform": platform.platform(), "cases": {}}
    try:
        tgt = _under(root, "tgt")

        # 1) 相对路径越界
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "rel.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "../rel_escape.txt", b"escaped")
            _tar_member(tf, "ok.txt", b"ok")
        c = {"outside_file": _under(root, "rel_escape.txt")}
        try:
            with tarfile.open(p) as tf:
                tf.extractall(tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["escaped"] = os.path.exists(c["outside_file"])
        c["inside"] = sorted(os.listdir(tgt))
        out["cases"]["rel_traversal"] = c

        # 2) 绝对路径（故意指向沙盒内部，绝不指 C:\ 根）
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        abs_target = _under(root, "abs_written.txt").replace("\\", "/")
        p = _under(root, "abs.tar.gz")
        with tarfile.open(p, "w:gz") as tf:
            _tar_member(tf, abs_target, b"abs")
            _tar_member(tf, "ok.txt", b"ok")
        c = {"abs_target": abs_target}
        try:
            with tarfile.open(p) as tf:
                tf.extractall(tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["written_at_abs"] = os.path.exists(abs_target)
        c["inside"] = sorted(os.listdir(tgt))
        out["cases"]["abs_path"] = c

        # 3) 硬链接成员指向包外文件
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        secret = _under(root, "secret.txt")
        with open(secret, "w", encoding="utf-8") as f:
            f.write("secret")
        p = _under(root, "hardlink.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "stolen.txt", typ=tarfile.LNKTYPE, linkname="../secret.txt")
        c = {"secret": secret}
        try:
            with tarfile.open(p) as tf:
                tf.extractall(tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        stolen = os.path.join(tgt, "stolen.txt")
        c["stolen_exists"] = os.path.exists(stolen)
        c["samefile"] = bool(os.path.exists(stolen) and os.path.samefile(stolen, secret)) if os.path.exists(stolen) else None
        if c["samefile"]:
            with open(stolen, "w", encoding="utf-8") as f:
                f.write("CHANGED")
            with open(secret, encoding="utf-8") as f:
                c["outside_content_after_write"] = f.read()
        out["cases"]["hardlink_outside"] = c

        # 4) 嵌套 ../ 两层以上
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "nested.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "sub/../../nested_escape.txt", b"x")
            _tar_member(tf, "a/../inside.txt", b"x")
        c = {"outside_file": _under(root, "nested_escape.txt")}
        try:
            with tarfile.open(p) as tf:
                tf.extractall(tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["escaped"] = os.path.exists(c["outside_file"])
        c["inside"] = sorted(os.listdir(tgt))
        out["cases"]["nested_dotdot"] = c

        # 5) 显式 filter='data'
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "rel.tar")
        stray = _under(root, "rel_escape.txt")
        if os.path.exists(stray):
            os.remove(stray)
        c = {}
        try:
            with tarfile.open(p) as tf:
                tf.extractall(tgt, filter="data")
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["escaped"] = os.path.exists(_under(root, "rel_escape.txt"))
        c["has_filter_param"] = "filter" in tarfile.TarFile.extractall.__code__.co_varnames
        out["cases"]["filter_data"] = c

        # 6) shutil.unpack_archive（Agent 最常写的那一行）
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "rel.tar")
        esc = _under(root, "rel_escape.txt")
        if os.path.exists(esc):
            os.remove(esc)
        c = {}
        try:
            shutil.unpack_archive(p, tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["escaped"] = os.path.exists(esc)
        out["cases"]["unpack_archive"] = c
    finally:
        _rm(root)
    return out


# ---------------------------------------------------------------- zip 电池

def _raw_zip(path, entries):
    """按 ZIP 规范手写一个"老工具"包：flag bit 11 (UTF-8) = 0，名字给原始字节。

    entries: [(name_bytes, data_bytes)]，全部 stored（不压缩）。
    """
    lh = b""
    cd = b""
    for name, data in entries:
        crc = zlib.crc32(data) & 0xFFFFFFFF
        dd = ((2026 - 1980) << 9) | (12 << 5) | 23
        dt = (14 << 11) | (0 << 5) | 0
        lh += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, dt, dd, crc,
                          len(data), len(data), len(name), 0) + name + data
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, dt, dd, crc,
                          len(data), len(data), len(name), 0, 0, 0, 0, 0, 0) + name
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(cd), len(lh), 0)
    with open(path, "wb") as f:
        f.write(lh + cd + eocd)


def zip_battery(base=None):
    root = _mkroot(base)
    out = {"python": _v(), "platform": platform.platform(), "cases": {}}
    try:
        tgt = _under(root, "tgt")

        # 1) '/' 分隔的相对越界 —— zipfile.extractall 自己会 sanitize
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "slash.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("../zslip.txt", "esc")
            z.writestr("/abs_head.txt", "abs")
            z.writestr("ok.txt", "ok")
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            z.extractall(tgt)
        out["cases"]["slash_traversal"] = {
            "namelist": names,
            "inside": sorted(os.listdir(tgt)),
            "parent_has_zslip": os.path.exists(_under(root, "zslip.txt")),
        }

        # 2) 手写循环（extractall 的保护不在格式里，在 helper 里）
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        p = _under(root, "slash.zip")
        with zipfile.ZipFile(p) as z:
            for n in z.namelist():
                dst = os.path.join(tgt, n)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with z.open(n) as src, open(dst, "wb") as dstf:
                    shutil.copyfileobj(src, dstf)
        out["cases"]["manual_loop"] = {
            "parent_has_zslip": os.path.exists(_under(root, "zslip.txt")),
            "inside": sorted(os.listdir(tgt)),
        }

        # 3) 同一名字写两次
        p = _under(root, "dup.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("a.txt", "FIRST")
            z.writestr("a.txt", "LAST")
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        with zipfile.ZipFile(p) as z:
            ns = z.namelist()
            by_name = z.read("a.txt")
            by_index = z.open(ns[0]).read()
            z.extractall(tgt)
        out["cases"]["duplicate_name"] = {
            "entries": len(ns),
            "files_on_disk": len(os.listdir(tgt)),
            "read_by_name": by_name.decode(),
            "read_by_index0": by_index.decode(),
            "disk_content": open(os.path.join(tgt, "a.txt"), encoding="utf-8").read(),
        }

        # 4) 只差大小写（Windows/macOS 默认卷上会撞）
        p = _under(root, "case.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("Readme.txt", "UPPER")
            z.writestr("readme.txt", "lower")
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        with zipfile.ZipFile(p) as z:
            z.extractall(tgt)
        disk = os.listdir(tgt)
        out["cases"]["case_collision"] = {
            "entries": 2,
            "files_on_disk": len(disk),
            "names_on_disk": disk,
            "content": open(os.path.join(tgt, disk[0]), encoding="utf-8").read() if disk else None,
        }

        # 5) 尾随点 / 前导空格（Windows 会剥掉尾随点）
        p = _under(root, "dot.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("data.txt", "normal")
            z.writestr("data.txt.", "dot")
            z.writestr(" data.txt", "space")
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        with zipfile.ZipFile(p) as z:
            z.extractall(tgt)
        disk = sorted(os.listdir(tgt))
        out["cases"]["trailing_dot"] = {
            "entries": ["data.txt", "data.txt.", " data.txt"],
            "files_on_disk": len(disk),
            "names_on_disk": disk,
            "content_data_txt": open(os.path.join(tgt, "data.txt"), encoding="utf-8").read(),
        }

        # 6) legacy GBK 名字（flag bit 11 = 0）
        p = _under(root, "legacy_gbk.zip")
        cn = "修复方案 2026.txt"
        _raw_zip(p, [(cn.encode("gbk"), "内容".encode("utf-8"))])
        with zipfile.ZipFile(p) as z:
            n = z.namelist()[0]
            flag = z.getinfo(n).flag_bits
            recovered = None
            try:
                recovered = n.encode("cp437").decode("gbk")
            except Exception as e:  # noqa: BLE001
                recovered = "ERR:%s" % type(e).__name__
        out["cases"]["legacy_gbk"] = {
            "expected": cn,
            "python_namelist": n,
            "utf8_flag_bit11": bool(flag & 0x800),
            "recovered": recovered,
        }

        # 7) mtime：zip 2 秒 + 本地时，且 extractall 不回写
        src = _under(root, "m.txt")
        with open(src, "w", encoding="utf-8") as f:
            f.write("x")
        t0 = datetime.datetime(2026, 12, 23, 13, 14, 15, 987000, tzinfo=datetime.timezone.utc)
        ts = t0.timestamp()
        os.utime(src, (ts, ts))
        p = _under(root, "mt.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.write(src, "m.txt")
        zi = zipfile.ZipFile(p).getinfo("m.txt")
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        with zipfile.ZipFile(p) as z:
            z.extractall(tgt)
        got = os.stat(os.path.join(tgt, "m.txt")).st_mtime
        out["cases"]["mtime_zip"] = {
            "source_utc": t0.isoformat(),
            "stored_date_time": list(zi.date_time),
            "extracted_utc": datetime.datetime.fromtimestamp(got, datetime.timezone.utc).isoformat(),
            "restored": abs(got - ts) < 1.5,
        }

        # 8) mtime：tar 保留到微秒
        p = _under(root, "mt.tar")
        with tarfile.open(p, "w") as tf:
            tf.add(src, "m.txt")
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        with tarfile.open(p) as tf:
            tf.extractall(tgt)
        got = os.stat(os.path.join(tgt, "m.txt")).st_mtime
        out["cases"]["mtime_tar"] = {
            "source_utc": t0.isoformat(),
            "extracted_utc": datetime.datetime.fromtimestamp(got, datetime.timezone.utc).isoformat(),
            "restored": abs(got - ts) < 0.01,
        }

        # 9) 反斜杠名字（Windows 上 os.sep 也是分隔符）
        p = _under(root, "bs.zip")
        _raw_zip(p, [(b".." + bytes([0x5C]) + b"bs.txt", b"x")])
        shutil.rmtree(tgt, ignore_errors=True); os.makedirs(tgt)
        c = {}
        try:
            with zipfile.ZipFile(p) as z:
                c["namelist"] = z.namelist()
                z.extractall(tgt)
            c["raised"] = None
        except Exception as e:  # noqa: BLE001
            c["raised"] = type(e).__name__
        c["inside"] = sorted(os.listdir(tgt))
        c["parent_escaped"] = os.path.exists(_under(root, "bs.txt"))
        out["cases"]["backslash_name"] = c
    finally:
        _rm(root)
    return out


def bomb_case(mb=64, base=None):
    root = _mkroot(base)
    try:
        n = mb * 1024 * 1024
        buf = b"\0" * n
        p = _under(root, "bomb.zip")
        t = time.time()
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("zeros.bin", buf)
        ct = time.time() - t
        size = os.path.getsize(p)
        with zipfile.ZipFile(p) as z:
            ti = z.getinfo("zeros.bin")
        t = time.time()
        with zipfile.ZipFile(p) as z:
            z.extractall(_under(root, "x"))
        xt = time.time() - t
        return {
            "python": _v(),
            "orig_bytes": n,
            "zip_bytes": size,
            "ratio": round(n / size, 1),
            "header_file_size": ti.file_size,
            "header_compress_size": ti.compress_size,
            "compress_sec": round(ct, 3),
            "extract_sec": round(xt, 3),
            "extracted_bytes": os.path.getsize(_under(root, "x", "zeros.bin")),
        }
    finally:
        _rm(root)


# ---------------------------------------------------------------- guard（可直接抄的收口写法）

class Refused(Exception):
    pass


def _zip_names_risky(name):
    """GUARD002：/ 或 \\ 分隔、去掉盘符后是否还含 .. 段。"""
    n = name.replace("\\", "/")
    if n.startswith("/") or (len(n) > 1 and n[1] == ":"):
        return True
    return any(seg == ".." for seg in n.split("/"))


def guard(path, dest, max_bytes=256 * 1024 * 1024, max_entries=20000):
    """先验包、再解包。返回 dict；ok=False 时一个文件都不写。"""
    if not os.path.exists(path):
        return {"ok": False, "findings": ["GUARD000: archive not found"], "entries": 0, "declared_bytes": 0}
    os.makedirs(dest, exist_ok=True)
    dest_abs = os.path.abspath(dest)
    findings = []
    entries = 0
    declared = 0

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            seen = {}
            for zi in infos:
                entries += 1
                declared += zi.file_size
                if _zip_names_risky(zi.filename):
                    findings.append("GUARD002: traversal/abs entry %r" % zi.filename)
                key = os.path.normcase(os.path.normpath(zi.filename.replace("/", os.sep)))
                if key in seen:
                    findings.append("GUARD006: duplicate/case-fold collision %r" % zi.filename)
                seen[key] = 1
            if entries > max_entries:
                findings.append("GUARD005: %d entries > cap %d" % (entries, max_entries))
            if declared > max_bytes:
                findings.append("GUARD004: declared %d bytes > cap %d" % (declared, max_bytes))
            if findings:
                return {"ok": False, "kind": "zip", "entries": entries,
                        "declared_bytes": declared, "findings": findings}
            for zi in infos:
                target = os.path.abspath(os.path.join(dest_abs, zi.filename.replace("/", os.sep)))
                if not (target == dest_abs or target.startswith(dest_abs + os.sep)):
                    raise Refused("resolved outside: %s" % zi.filename)
                if zi.is_dir():
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(zi) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        return {"ok": True, "kind": "zip", "entries": entries, "declared_bytes": declared, "findings": []}

    if tarfile.is_tarfile(path):
        has_filter = "filter" in tarfile.TarFile.extractall.__code__.co_varnames
        with tarfile.open(path) as tf:
            members = tf.getmembers()
            for m in members:
                entries += 1
                declared += max(m.size, 0)
                nm = m.name.replace("\\", "/")
                if nm.startswith("/") or (len(nm) > 1 and nm[1] == ":"):
                    findings.append("GUARD001: absolute member %r" % m.name)
                elif any(seg == ".." for seg in nm.split("/")):
                    findings.append("GUARD002: traversal member %r" % m.name)
                if m.issym() or m.islnk():
                    ln = os.path.abspath(os.path.join(dest_abs, os.path.dirname(nm), m.linkname))
                    if not (ln == dest_abs or ln.startswith(dest_abs + os.sep)):
                        findings.append("GUARD003: link member %r -> %r leaves dest" % (m.name, m.linkname))
                if m.ischr() or m.isblk() or m.isfifo():
                    findings.append("GUARD007: device member %r" % m.name)
            if entries > max_entries:
                findings.append("GUARD005: %d entries > cap %d" % (entries, max_entries))
            if declared > max_bytes:
                findings.append("GUARD004: declared %d bytes > cap %d" % (declared, max_bytes))
            if findings:
                return {"ok": False, "kind": "tar", "entries": entries,
                        "declared_bytes": declared, "findings": findings}
            if has_filter:
                tf.extractall(dest, filter="data")
            else:
                tf.extractall(dest)
        return {"ok": True, "kind": "tar", "entries": entries, "declared_bytes": declared, "findings": []}

    return {"ok": False, "findings": ["GUARD000: not a zip/tar this tool understands"], "entries": 0, "declared_bytes": 0}


def guard_selftest_cases():
    """给 selftest 用：返回 [(名字, 条件, 详情)]。"""
    checks = []
    root = _mkroot()
    try:
        dest = _under(root, "dest")
        # a) 恶意 tar（../）应被拒
        p = _under(root, "evil.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "../evil.txt", b"x")
        r = guard(p, dest)
        checks.append(("guard.tar_traversal_refused", r["ok"] is False and any("GUARD002" in f for f in r["findings"]), str(r)))
        # b) 硬链接越界应被拒
        p = _under(root, "link.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "l.txt", typ=tarfile.LNKTYPE, linkname="../outside.txt")
        r = guard(p, dest)
        checks.append(("guard.tar_link_refused", r["ok"] is False and any("GUARD003" in f for f in r["findings"]), str(r)))
        # c) 干净 tar 应通过
        p = _under(root, "clean.tar")
        with tarfile.open(p, "w") as tf:
            _tar_member(tf, "sub/ok.txt", b"ok")
        r = guard(p, dest)
        checks.append(("guard.tar_clean_ok", r["ok"] is True and os.path.exists(os.path.join(dest, "sub", "ok.txt")), str(r)))
        # d) zip 重名应被拒
        p = _under(root, "dup.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("a.txt", "1"); z.writestr("a.txt", "2")
        r = guard(p, dest)
        checks.append(("guard.zip_dup_refused", r["ok"] is False and any("GUARD006" in f for f in r["findings"]), str(r)))
        # e) 大小上限
        p = _under(root, "big.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("zeros.bin", b"\0" * (4 * 1024 * 1024))
        r = guard(p, dest, max_bytes=1024 * 1024)
        checks.append(("guard.zip_size_cap_refused", r["ok"] is False and any("GUARD004" in f for f in r["findings"]), str(r)))
        # f) 干净 zip 应通过
        p = _under(root, "clean.zip")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("pkg/ok.txt", "ok")
        r = guard(p, dest)
        checks.append(("guard.zip_clean_ok", r["ok"] is True and os.path.exists(os.path.join(dest, "pkg", "ok.txt")), str(r)))
    finally:
        _rm(root)
    return checks


# ---------------------------------------------------------------- selftest

def selftest(verbose=True):
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    v14 = sys.version_info >= (3, 14)
    tar = tar_battery()
    t = tar["cases"]

    # 3.11 无默认 filter → 逃；3.14 默认 filter='data' → 拒
    if v14:
        ok("tar.rel_traversal.blocked", t["rel_traversal"]["raised"] is not None and not t["rel_traversal"]["escaped"], str(t["rel_traversal"]))
        ok("tar.abs_path.blocked", t["abs_path"]["raised"] is not None and not t["abs_path"]["written_at_abs"], str(t["abs_path"]))
    else:
        ok("tar.rel_traversal.escapes", t["rel_traversal"]["escaped"] and t["rel_traversal"]["raised"] is None, str(t["rel_traversal"]))
        ok("tar.abs_path.writes_abs", t["abs_path"]["written_at_abs"] and t["abs_path"]["raised"] is None, str(t["abs_path"]))
        ok("tar.hardlink.samefile", t["hardlink_outside"]["samefile"] is True, str(t["hardlink_outside"]))
        ok("tar.hardlink.outside_mutated", t["hardlink_outside"].get("outside_content_after_write") == "CHANGED", str(t["hardlink_outside"]))
        ok("tar.nested_dotdot.escapes", t["nested_dotdot"]["escaped"] is True, str(t["nested_dotdot"]))
        ok("shutil.unpack_archive.escapes", t["unpack_archive"]["escaped"] is True, str(t["unpack_archive"]))
    ok("tar.filter_data.has_param", t["filter_data"]["has_filter_param"] is True, str(t["filter_data"]))
    ok("tar.filter_data.blocked", t["filter_data"]["raised"] is not None and not t["filter_data"]["escaped"], str(t["filter_data"]))
    if v14:
        ok("tar.hardlink.blocked", t["hardlink_outside"]["raised"] is not None, str(t["hardlink_outside"]))
        ok("tar.nested_dotdot.blocked", t["nested_dotdot"]["raised"] is not None and not t["nested_dotdot"]["escaped"], str(t["nested_dotdot"]))
        ok("shutil.unpack_archive.blocked", t["unpack_archive"]["raised"] is not None and not t["unpack_archive"]["escaped"], str(t["unpack_archive"]))

    z = zip_battery()["cases"]
    ok("zip.slash_traversal.sanitized", z["slash_traversal"]["parent_has_zslip"] is False and "zslip.txt" in z["slash_traversal"]["inside"], str(z["slash_traversal"]))
    ok("zip.manual_loop.escapes", z["manual_loop"]["parent_has_zslip"] is True, str(z["manual_loop"]))
    ok("zip.duplicate.entries2", z["duplicate_name"]["entries"] == 2, str(z["duplicate_name"]))
    ok("zip.duplicate.one_file", z["duplicate_name"]["files_on_disk"] == 1, str(z["duplicate_name"]))
    ok("zip.duplicate.read_is_last", z["duplicate_name"]["read_by_name"] == "LAST" and z["duplicate_name"]["read_by_index0"] == "LAST", str(z["duplicate_name"]))
    ok("zip.case_collision.one_file", z["case_collision"]["files_on_disk"] == 1, str(z["case_collision"]))
    ok("zip.trailing_dot.overwrites", z["trailing_dot"]["content_data_txt"] == "dot", str(z["trailing_dot"]))
    ok("zip.trailing_dot.files2", z["trailing_dot"]["files_on_disk"] == 2, str(z["trailing_dot"]))
    ok("zip.legacy_gbk.flag_clear", z["legacy_gbk"]["utf8_flag_bit11"] is False, str(z["legacy_gbk"]))
    ok("zip.legacy_gbk.mojibake", z["legacy_gbk"]["python_namelist"] != z["legacy_gbk"]["expected"], str(z["legacy_gbk"]))
    ok("zip.legacy_gbk.recoverable", z["legacy_gbk"]["recovered"] == z["legacy_gbk"]["expected"], str(z["legacy_gbk"]))
    ok("zip.mtime.not_restored", z["mtime_zip"]["restored"] is False, str(z["mtime_zip"]))
    ok("tar.mtime.restored_us", z["mtime_tar"]["restored"] is True, str(z["mtime_tar"]))
    ok("zip.mtime.stored_2s_floor", z["mtime_zip"]["stored_date_time"][5] % 2 == 0, str(z["mtime_zip"]))
    ok("zip.backslash_name.on_windows",
       (z["backslash_name"]["raised"] is not None) or (os.name == "nt" and "../bs.txt" in z["backslash_name"].get("namelist", []))
       if os.name == "nt" else True, str(z["backslash_name"]))
    ok("zip.backslash_name.no_escape", z["backslash_name"].get("parent_escaped") is False, str(z["backslash_name"]))

    for n, c, d in guard_selftest_cases():
        ok(n, c, d)

    passed = sum(1 for _, c, _ in checks if c)
    total = len(checks)
    if verbose:
        for n, c, d in checks:
            if not c:
                print("FAIL", n, "->", d)
        print("selftest: %d/%d PASS" % (passed, total))
        print("python %s, platform %s" % (_v(), platform.platform()))
    return 0 if passed == total else 1


# ---------------------------------------------------------------- main

def _print_json(obj, path=None):
    s = json.dumps(obj, ensure_ascii=False, indent=2)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
        print("wrote", path)
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description="tar/zip 解包越界与元数据探测器（纯标准库）")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("selftest")
    for name in ("tar", "zip"):
        p = sub.add_parser(name)
        p.add_argument("--dir")
        p.add_argument("--json")
    p = sub.add_parser("bomb")
    p.add_argument("--mb", type=int, default=64)
    p.add_argument("--json")
    p = sub.add_parser("guard")
    p.add_argument("archive")
    p.add_argument("dest")
    p.add_argument("--max-bytes", type=int, default=256 * 1024 * 1024)
    p.add_argument("--max-entries", type=int, default=20000)
    p.add_argument("--json")
    sub.add_parser("compare")
    a = ap.parse_args(argv)

    if not a.cmd:
        ap.print_help()
        return 2
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "tar":
        r = tar_battery(a.dir)
        _print_json(r, a.json)
        print(json.dumps(r["cases"], ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "zip":
        r = zip_battery(a.dir)
        _print_json(r, a.json)
        print(json.dumps(r["cases"], ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "bomb":
        r = bomb_case(a.mb, None)
        _print_json(r, a.json)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "guard":
        r = guard(a.archive, a.dest, a.max_bytes, a.max_entries)
        _print_json(r, a.json)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if r.get("ok") else 1
    if a.cmd == "compare":
        here = {"python": _v(), "tar": tar_battery()["cases"]}
        other_py = shutil.which("python3") or shutil.which("python3.14")
        other = {"python": None}
        if other_py:
            import subprocess
            code = (
                "import json,sys,os;sys.path.insert(0,os.path.dirname(%r));"
                "import archive_probe as m;print(json.dumps({'python':m._v(),'tar':m.tar_battery()['cases']},ensure_ascii=False))"
                % os.path.abspath(__file__)
            )
            try:
                out = subprocess.run([other_py, "-c", code], capture_output=True, text=True, timeout=120)
                if out.returncode == 0:
                    other = json.loads(out.stdout.strip().splitlines()[-1])
                else:
                    other["error"] = out.stderr[-300:]
            except Exception as e:  # noqa: BLE001
                other["error"] = repr(e)
        print(json.dumps({"this": here, "other": other}, ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
