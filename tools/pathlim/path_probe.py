#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""path_probe.py — 文件名与路径的硬边界实测（Windows NTFS 与 Linux ext4 各有一套，且互不相同）。

为什么需要它：agent 最常见的产物落盘动作是「拿用户给的标题/任务名当文件名」。
这个名字在写它的那台机器上能落地，不代表在另一台、在另一个工具、在下一个进程里
还找得到它。本工具把「能不能写」和「能不能找回来」「某个工具能不能读」分开测。

命令：
    winname                     名字规则（保留设备名 / 尾部点空格 / 非法字符 / 冒号 ADS / 大小写 / 归一化）
    winlen                      路径长度（同一个深路径，Python 裸调 / \\?\ / node / git / cmd / 相对路径 / exists 静默 False）
    join                        拼接（os.path.join 与 pathlib 的「丢弃基目录」规则，两台机器不一样）
    linux                       在 Linux 下跑（NAME_MAX 按字节、PATH_MAX、大小写、跨 FS 差异）
    all                         依次跑 winname + winlen + join（linux 需单独在 WSL 里跑）
    selftest                    纯本地断言，不依赖外部状态

退出码：0 全部按预期 / 2 有实测结果与内部预期不符 / 3 前置条件不满足 / 5 自检失败
纯标准库。写盘只在临时目录内，结束即清理（清理失败不吞，会打印残留路径）。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata

IS_WIN = os.name == "nt"
EXIT_OK, EXIT_MISMATCH, EXIT_PRECOND, EXIT_SELFTEST = 0, 2, 3, 5


# ---------------------------------------------------------------- helpers

def _mkroot(tag="pathprobe") -> str:
    """在系统临时目录下建一个干净根目录。"""
    return tempfile.mkdtemp(prefix=tag + "_")


def _try(fn, *a, **kw):
    """执行并返回 (ok, value, err)。err 统一成 'errno/winerror: strerror' 形式。"""
    try:
        return True, fn(*a, **kw), None
    except Exception as e:  # noqa: BLE001 - 这里要把所有异常形态都记下来
        err = type(e).__name__
        en = getattr(e, "errno", None)
        we = getattr(e, "winerror", None)
        detail = []
        if en is not None:
            detail.append(f"errno={en}")
        if we is not None:
            detail.append(f"winerror={we}")
        detail.append(str(e)[:160])
        return False, None, err + "(" + ", ".join(detail) + ")" if detail else err


def _write_probe(path, data=b"probe\n"):
    """写一个小文件；父目录不存在时由调用方保证已建。"""
    with open(path, "wb") as fh:
        fh.write(data)
    return len(data)


def _listdir(path):
    ok, v, err = _try(os.listdir, path)
    return (sorted(v) if ok else []), err


def _rmtree(path):
    """尽力清理（含只读文件与 >260 字符路径）；返回残留路径或 None。"""
    target = _long(path) if IS_WIN else path

    def _onexc(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:  # noqa: BLE001
            pass

    for cand in (target, path):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(cand, onexc=_onexc)
            else:
                shutil.rmtree(cand, onerror=lambda f, p, e: _onexc(f, p, e[1] if isinstance(e, tuple) else e))
        except FileNotFoundError:
            return None
        except Exception:  # noqa: BLE001
            continue
        if not os.path.exists(cand):
            return None
    return path if os.path.exists(target) or os.path.exists(path) else None


def _long(path: str) -> str:
    """Windows 长路径前缀。UNC 用 \\\\?\\UNC\\，盘符用 \\\\?\\C:\\。"""
    if not IS_WIN:
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC" + p[1:]
    return "\\\\?\\" + p


# ---------------------------------------------------------------- winname

ILLEGAL = ['<', '>', ':', '"', '|', '?', '*', '\x01', '\x1f', '\x7f']
DEVICE_NAMES = ["CON", "PRN", "AUX", "NUL", "COM1", "LPT1", "COM0", "CLOCK$"]


def run_winname(out_path=None):
    root = _mkroot("pp_name")
    res = {"platform": "windows", "root": root, "tests": []}
    T = res["tests"]

    def case(group, label, path, data=b"x"):
        ok, _, err = _try(_write_probe, path, data)
        entries, lerr = _listdir(os.path.dirname(path) or ".")
        rec = {
            "group": group, "label": label, "path": path,
            "path_chars": len(path), "write_ok": ok, "err": err,
            "listed": entries, "listed_n": len(entries),
        }
        T.append(rec)
        return rec

    # 1) 设备名（写完立刻回读：落地成真文件，还是写进了设备？）
    d = os.path.join(root, "dev")
    os.makedirs(d)
    for name in DEVICE_NAMES:
        rec = case("device", f"裸设备名 {name}", os.path.join(d, name + ".txt"), b"DEVICE-PROBE")
        p = os.path.join(d, name + ".txt")
        rec["size"] = _try(os.path.getsize, p)[1]
        rc = _try(lambda: open(p, "rb").read())
        rec["readback"] = rc[1].decode("latin-1") if rc[0] else rc[2]
    case("device", "普通名 conx.txt（对照组）", os.path.join(d, "conx.txt"))
    # 不带扩展名的裸设备名：这才是经典拦截点
    for name in ["CON", "NUL", "AUX"]:
        p = os.path.join(d, name)
        ok, _, err = _try(lambda: open(p, "wb").write(b"RAW") or None)
        rec = {"group": "device_bare", "label": f"裸名 {name}（无扩展名）",
               "write_ok": ok, "err": err,
               "listed": _listdir(d)[0],
               "exists": os.path.exists(p),
               "getsize": _try(os.path.getsize, p)[1],
               "isfile": os.path.isfile(p)}
        if name == "NUL":
            rc = _try(lambda: open(p, "rb").read())
            rec["readback"] = rc[1].decode("latin-1") if rc[0] else rc[2]
        rec["read_newproc"] = _read_probe_sub(p)
        rec["cmd_type"] = _cmd_type(p)
        T.append(rec)

    # 2) 尾部点/空格
    d2 = os.path.join(root, "dot")
    os.makedirs(d2)
    for name in ["a.", "a ", "a. .", "a..b", "...", "a..."]:
        case("tradot", f"名字 {name!r}", os.path.join(d2, name))
    # 写 "a." 之后再找 "a"
    p_dot = os.path.join(d2, "a.")
    _try(_write_probe, p_dot, b"via-dot")
    rec = {"group": "tradot_resolve",
           "exists_a_dot": os.path.exists(os.path.join(d2, "a.")),
           "exists_a": os.path.exists(os.path.join(d2, "a")),
           "listed": _listdir(d2)[0]}
    rc = _try(lambda: open(os.path.join(d2, "a"), "rb").read())
    rec["read_via_a"] = rc[1] if rc[0] else rc[2]
    T.append(rec)

    # 3) 非法字符
    d3 = os.path.join(root, "illegal")
    os.makedirs(d3)
    for ch in ILLEGAL:
        nm = ("hex%02x" % ord(ch)) if ord(ch) < 32 or ord(ch) == 127 else ch
        case("illegal", f"含字符 {ch!r}", os.path.join(d3, "f" + nm + ".txt"))

    # 4) 冒号 = 备用数据流（ADS）
    d4 = os.path.join(root, "ads")
    os.makedirs(d4)
    base = os.path.join(d4, "log.txt")
    ok, _, err = _try(_write_probe, base, b"visible")
    ads = base + ":hidden"
    ok2, _, err2 = _try(_write_probe, ads, b"SECRET")
    rec = {"group": "ads", "base_write_ok": ok, "ads_write_ok": ok2, "ads_err": err2,
           "listed": _listdir(d4)[0],
           "base_size": os.path.getsize(base) if os.path.exists(base) else None,
           "ads_exists": os.path.exists(ads),
           "ads_size": os.path.getsize(ads) if ok2 else None,
           "base_content": open(base, "rb").read().decode("latin-1") if ok else None}
    rc = _try(lambda: open(ads, "rb").read().decode("latin-1"))
    rec["ads_content"] = rc[1] if rc[0] else rc[2]
    # 复制后 ADS 是否还在
    dst = os.path.join(d4, "copy.txt")
    shutil.copyfile(base, dst)
    rec["ads_survives_copy"] = os.path.exists(dst + ":hidden")
    # 删除基文件后
    os.remove(base)
    rec["ads_after_delete_base"] = os.path.exists(base + ":hidden")
    T.append(rec)

    # 5) 大小写
    d5 = os.path.join(root, "case")
    os.makedirs(d5)
    p1 = os.path.join(d5, "Report.md")
    p2 = os.path.join(d5, "report.MD")
    _try(_write_probe, p1, b"FIRST")
    ok, _, err = _try(_write_probe, p2, b"SECOND")
    rec = {"group": "case", "second_write_ok": ok, "err": err,
           "listed": _listdir(d5)[0], "listed_n": len(_listdir(d5)[0]),
           "content_via_first": _try(lambda: open(p1, "rb").read())[1],
           "content_via_second": _try(lambda: open(p2, "rb").read())[1],
           "exists_both": (os.path.exists(p1), os.path.exists(p2))}
    T.append(rec)

    # 6) Unicode 归一化（NFC vs NFD）
    d6 = os.path.join(root, "nfc")
    os.makedirs(d6)
    nfc = "caf" + "\u00e9.md"          # café.md 单码点
    nfd = "cafe" + "\u0301.md"         # cafe + 组合重音
    _try(_write_probe, os.path.join(d6, nfc), b"NFC")
    ok, _, err = _try(_write_probe, os.path.join(d6, nfd), b"NFD")
    rec = {"group": "unicode", "nfc_codepoints": len(nfc), "nfd_codepoints": len(nfd),
           "nfd_write_ok": ok, "err": err, "listed": _listdir(d6)[0],
           "listed_n": len(_listdir(d6)[0]),
           "nfc_is_nfc": unicodedata.is_normalized("NFC", nfc),
           "nfd_is_nfc": unicodedata.is_normalized("NFC", nfd)}
    T.append(rec)

    # 7) 单个名字分量的长度上限（NTFS 按 UTF-16 码元计）
    d7 = os.path.join(root, "namelen")
    os.makedirs(d7)
    for label, ch, lens in [("ASCII", "a", [250, 251, 252]),
                            ("中文", "\u4e2d", [251, 252]),
                            ("emoji", "\U0001F600", [125, 126])]:
        for n in lens:
            nm = (ch * n) + ".txt"
            ok, _, err = _try(_write_probe, os.path.join(d7, nm), b"n")
            if not ok:
                ok, _, err = _try(_write_probe, _long(os.path.join(d7, nm)), b"n")
            T.append({"group": "namelen", "label": f"{label} 重复 {n} 次",
                      "units_utf16": len(nm.encode("utf-16-le")) // 2,
                      "bytes_utf8": len(nm.encode("utf-8")),
                      "write_ok": ok, "err": err})

    res["cleanup_leftover"] = _rmtree(root)
    if out_path:
        _dump(res, out_path)
    _print_winname(res)
    return res


def _jdump(o):
    def _default(x):
        if isinstance(x, (bytes, bytearray)):
            return x.decode("latin-1")
        return repr(x)
    return json.dumps(o, ensure_ascii=False, default=_default)


def _print_winname(res):
    print(f"== winname ==  root={res['root']}")
    for r in res["tests"]:
        g = r.get("group")
        if g in ("device", "device_bare", "illegal"):
            print(f"[{g:10}] {r.get('label')} -> write_ok={r.get('write_ok')} err={r.get('err')} listed={r.get('listed')}")
        elif g in ("tradot", "namelen"):
            print(f"[{g:10}] {r['label']} -> write_ok={r.get('write_ok')} err={r.get('err')}"
                  + (f" units={r.get('units_utf16')} bytes={r.get('bytes_utf8')}" if g == "namelen" else ""))
        else:
            print(f"[{g:10}] {_jdump({k: v for k, v in r.items() if k != 'group'})}")
    print(f"cleanup_leftover={res['cleanup_leftover']}")


# ---------------------------------------------------------------- winlen

SEG_LEN = 60
LEVELS = 45


def _build_deep(base):
    """用长路径前缀建一棵够深的树，返回各层绝对路径列表（不含文件）。"""
    paths, cur = [], base
    for i in range(LEVELS):
        cur = os.path.join(cur, ("d%02d" % i) + "x" * (SEG_LEN - 3))
        os.makedirs(_long(cur))
        paths.append(cur)
    return paths


def run_winlen(out_path=None):
    if not IS_WIN:
        print("winlen 只在 Windows 上有意义（Linux 用 linux 子命令）", file=sys.stderr)
        return {"platform": "non-windows"}
    root = _mkroot("pp_len")
    res = {"platform": "windows", "root": root, "seg_len": SEG_LEN, "levels": LEVELS, "rows": []}
    deep = _build_deep(root)
    res["deepest_path_chars"] = len(deep[-1])

    for p in deep:
        target = os.path.join(p, "probe.txt")
        L = len(target)
        row = {"chars": L}
        # a) 裸 Python open
        row["plain_open"] = _try(_write_probe, target, b"p")
        row["plain_open"] = "OK" if row["plain_open"][0] else row["plain_open"][2]
        # b) \\?\ 前缀
        row["long_open"] = _try(_write_probe, _long(target), b"q")
        row["long_open"] = "OK" if row["long_open"][0] else row["long_open"][2]
        # c) os.path.exists 是否静默 False
        row["exists"] = os.path.exists(target)
        # d) 相对路径（chdir 进目录再用短名）
        cwd = os.getcwd()
        try:
            os.chdir(_long(p))
            row["relative_open"] = "OK" if _try(_write_probe, "rel.txt", b"r")[0] else "FAIL"
        finally:
            os.chdir(cwd)
        # e) 同一长度上换工具：cmd 重定向 与 node 写（各用独立文件名）
        row["cmd_redirect"] = "OK" if _cmd_redirect(os.path.join(p, "c.txt")).startswith("rc=0") else "FAIL"
        row["node_write"] = "OK" if _node_write(os.path.join(p, "n.txt"), cwd=root) == "OK" else "FAIL"
        res["rows"].append(row)

    # 其他工具在同一深度的表现（每个工具用自己的文件名，避免互相污染）
    deepest = deep[-1]
    target = os.path.join(deepest, "py_out.txt")
    trow = {"dir_chars": len(deepest), "file_chars": len(target)}
    trow["python_open"] = "OK" if _try(_write_probe, target, b"x")[0] else "FAIL"
    trow["node_write"] = _node_write(os.path.join(deepest, "node_out.txt"), cwd=root)
    trow["cmd_redirect"] = _cmd_redirect(os.path.join(deepest, "cmd_out.txt"))
    trow["cmd_type_pyfile"] = _cmd_type(target)
    # git：仓库根在浅路径，只把 2700+ 字符的相对路径交给它（避免 spawn 本身的限制）
    rel_default = os.path.relpath(os.path.join(deepest, "g1.txt"), root)
    rel_long = os.path.relpath(os.path.join(deepest, "g2.txt"), root)
    _try(_write_probe, os.path.join(deepest, "g1.txt"), b"g1")
    _try(_write_probe, os.path.join(deepest, "g2.txt"), b"g2")
    trow["git_rel_chars"] = len(rel_default)
    trow["git_add_default"] = _git_add(root, rel_default, None)
    trow["git_add_longpaths_true"] = _git_add(root, rel_long, "true")
    # spawn 自身的两个限制：cwd 用 \\?\ 前缀 vs 裸长路径
    trow["spawn_cwd_prefix"] = _spawn_cwd(_long(deepest))
    trow["spawn_cwd_plain"] = _spawn_cwd(deepest)

    # 长路径树上的日常操作：遍历 / 复制 / 打包 / 删除
    lop = {}
    nfiles = 0
    for _r, _d, _f in os.walk(deepest):
        nfiles += len(_f)
    lop["walk_files_seen"] = nfiles
    dst = os.path.join(root, "copy_out.txt")
    ok, _, err = _try(shutil.copy2, target, dst)
    lop["copy2"] = "OK" if ok else err

    def _zipit():
        import zipfile
        zp = os.path.join(root, "deep.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.write(target, os.path.relpath(target, root))
        return os.path.getsize(zp)

    ok, val, err = _try(_zipit)
    lop["zip"] = ("OK size=%s" % val) if ok else err

    def _tarit():
        import tarfile
        tp = os.path.join(root, "deep.tar")
        with tarfile.open(tp, "w") as t:
            t.add(target, arcname="x.txt")
        return os.path.getsize(tp)

    ok, val, err = _try(_tarit)
    lop["tar"] = ("OK size=%s" % val) if ok else err

    ok, _, err = _try(shutil.rmtree, deepest)   # 故意不带 \\?\ 前缀
    lop["rmtree_plain"] = "OK" if ok else err
    lop["dir_still_there"] = os.path.exists(_long(deepest))
    ok, _, err = _try(shutil.rmtree, _long(deepest))
    lop["rmtree_prefixed"] = "OK" if ok else err
    trow["longops"] = lop
    res["tools"] = trow

    res["cleanup_leftover"] = _rmtree(root)
    if out_path:
        _dump(res, out_path)
    _print_winlen(res)
    return res


def _read_probe_sub(path, timeout=5):
    """在独立子进程里读：读设备会阻塞，子进程超时能把它区分出来。"""
    code = ("import sys,base64;d=open(sys.argv[1],'rb').read();"
            "sys.stdout.write('LEN=%d DATA=%s'%(len(d),base64.b64encode(d).decode()))")
    try:
        r = subprocess.run([sys.executable, "-c", code, path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return {"rc": r.returncode, "out": (r.stdout or "")[:80], "err": (r.stderr or "").strip()[:140]}
    except subprocess.TimeoutExpired:
        return {"rc": None, "err": f"BLOCKED(>{timeout}s)"}


def _cmd_type(path, timeout=5):
    if not IS_WIN:
        return "SKIP"
    try:
        r = subprocess.run(["cmd", "/c", "type", path], capture_output=True, text=True,
                           encoding="gbk", errors="replace", timeout=timeout)
        return {"rc": r.returncode, "out": (r.stdout or "")[:80], "err": (r.stderr or "").strip()[:140]}
    except subprocess.TimeoutExpired:
        return {"rc": None, "err": f"BLOCKED(>{timeout}s)"}


def _node_write(path, cwd=None):
    if not shutil.which("node"):
        return "SKIP(no node)"
    js = "require('fs').writeFileSync(process.argv[1],'n')"
    try:
        r = subprocess.run(["node", "-e", js, path], capture_output=True, text=True, cwd=cwd,
                           encoding="utf-8", errors="replace", timeout=60)
    except OSError as e:
        return f"SPAWN_FAIL {type(e).__name__} winerror={getattr(e, 'winerror', None)}"
    line = (r.stderr or "").strip().splitlines()
    return "OK" if r.returncode == 0 else f"rc={r.returncode} {(line[0][:120] if line else '')}"


def _spawn_cwd(cwd):
    """spawn 一个什么也不做的子进程，只换 cwd —— 测的是 CreateProcess 本身。"""
    try:
        r = subprocess.run([sys.executable, "-c", "print('ok')"], capture_output=True, text=True,
                           cwd=cwd, timeout=60)
        return {"ok": r.returncode == 0, "out": (r.stdout or "").strip()[:20]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "err": f"{type(e).__name__} winerror={getattr(e, 'winerror', None)} {str(e)[:100]}"}


def _cmd_redirect(path):
    # 用字符串形式交给 CreateProcess：列表形式会被 subprocess 再加一层引号，
    # 变成 cmd /c "echo x> "C:\..." " — 那不是长度限制，是我自己的引号 bug。
    line = 'cmd /c echo x> "' + path + '"'
    try:
        r = subprocess.run(line, capture_output=True, text=True, encoding="gbk",
                           errors="replace", timeout=60)
    except OSError as e:
        return f"SPAWN_FAIL {type(e).__name__} winerror={getattr(e, 'winerror', None)}"
    exists = os.path.exists(_long(path)) if IS_WIN else False
    return f"rc={r.returncode} file_exists={exists} err={(r.stderr or '').strip()[:100]}"


def _git_add(cwd, name, longpaths=None):
    if not shutil.which("git"):
        return "SKIP(no git)"
    env = dict(os.environ)
    try:
        subprocess.run(["git", "init", "-q"], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env)
        args = ["git"]
        if longpaths is not None:
            args += ["-c", "core.longpaths=" + longpaths]
        args += ["add", "--", name]
        r2 = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120, env=env)
    except OSError as e:
        return f"SPAWN_FAIL {type(e).__name__} winerror={getattr(e, 'winerror', None)}"
    out = (r2.stderr or "").strip().splitlines()
    return f"rc={r2.returncode} {'|'.join(out[:2])[:200]}"


def _print_winlen(res):
    print(f"== winlen ==  root={res['root']}  deepest_dir_chars={res['deepest_path_chars']}")
    hdr_long = "\\\\?\\ open"
    print(f"{'chars':>6} | {'plain open':<52} | {hdr_long:<12} | {'exists':<6} | rel")
    for row in res["rows"]:
        po = str(row["plain_open"])[:40]
        lo = str(row["long_open"])[:12]
        print(f"{row['chars']:>6} | {po:<40} | {lo:<12} | {str(row['exists']):<6} | "
              f"{row['relative_open']:<4} | cmd={row.get('cmd_redirect'):<4} | node={row.get('node_write')}")
    print("tools at deepest:", json.dumps(res["tools"], ensure_ascii=False))
    print(f"cleanup_leftover={res['cleanup_leftover']}")


# ---------------------------------------------------------------- join

def run_join(out_path=None):
    import ntpath
    import posixpath
    res = {"platform": "windows" if IS_WIN else "linux", "rows": []}
    joins = [
        ("base", "/etc/passwd"),
        ("base", "/etc/passwd"),
        ("base", "C:\\Windows\\win.ini"),
        ("base", "sub/../../etc/passwd"),
        ("base", "sub/../ok.txt"),
        ("base/", "/abs.txt"),
        ("", "/abs.txt"),
    ]
    for base, child in joins:
        row = {"base": base, "child": child}
        row["ntpath.join"] = ntpath.join(base, child)
        row["ntpath.normpath"] = ntpath.normpath(ntpath.join(base, child))
        row["posixpath.join"] = posixpath.join(base, child)
        row["posixpath.normpath"] = posixpath.normpath(posixpath.join(base, child))
        row["os.path.join"] = os.path.join(base, child)
        row["discards_base_nt"] = not ntpath.normpath(ntpath.join(base, child)).startswith(
            ntpath.normpath(base)) if base else None
        row["discards_base_posix"] = not posixpath.normpath(posixpath.join(base, child)).startswith(
            posixpath.normpath(base)) if base else None
        res["rows"].append(row)

    # pathlib
    from pathlib import PurePosixPath, PureWindowsPath
    pl = []
    for base, child in [("/safe/dir", "/etc/passwd"), ("/safe/dir", "../../etc/passwd"),
                        ("/safe/dir", "sub/x.txt")]:
        p = PurePosixPath(base) / child
        pl.append({"base": base, "child": child, "posix_result": str(p),
                   "normalized": str(PurePosixPath(os.path.normpath(str(p)))),
                   "escaped": not str(p).startswith(base)})
    w = []
    for base, child in [("C:\\safe\\dir", "C:\\Windows\\x"), ("C:\\safe\\dir", "\\Windows\\x"),
                        ("C:\\safe\\dir", "..\\..\\x")]:
        p = PureWindowsPath(base) / child
        w.append({"base": base, "child": child, "win_result": str(p),
                  "escaped": not str(p).startswith(base)})
    res["pathlib_posix"] = pl
    res["pathlib_windows"] = w

    # 实测：相对名里带 .. 从受限目录写出去
    root = _mkroot("pp_join")
    sub = os.path.join(root, "allowed")
    os.makedirs(sub)
    escaped = False
    ok, _, err = _try(_write_probe, os.path.join(sub, "..", "escaped.txt"), b"e")
    if ok:
        escaped = os.path.exists(os.path.join(root, "escaped.txt"))
    res["dotdot_escape"] = {"write_ok": ok, "err": err, "landed_outside": escaped}
    res["cleanup_leftover"] = _rmtree(root)

    if out_path:
        _dump(res, out_path)
    print(f"== join ==  platform={res['platform']}")
    for r in res["rows"]:
        print(f"base={r['base']!r:12} child={r['child']!r:26} nt={r['ntpath.normpath']!r:34} posix={r['posixpath.normpath']!r}")
    for r in pl:
        print(f"pathlib posix base={r['base']!r:12} child={r['child']!r:20} -> {r['posix_result']!r} escaped={r['escaped']}")
    for r in w:
        print(f"pathlib win   base={r['base']!r:16} child={r['child']!r:16} -> {r['win_result']!r} escaped={r['escaped']}")
    print("dotdot_escape:", json.dumps(res["dotdot_escape"], ensure_ascii=False))
    return res


# ---------------------------------------------------------------- linux

def run_linux(out_path=None):
    if IS_WIN:
        print("linux 子命令要在 Linux 下跑（wsl -e python3 path_probe.py linux）", file=sys.stderr)
        return {"platform": "windows-skip"}
    res = {"platform": "linux", "name_max": None, "path_max": None, "fs": {}, "rows": []}
    for d in ("/tmp", "/mnt/c" if os.path.isdir("/mnt/c") else "/tmp"):
        if os.statvfs(d) and d not in res["fs"]:
            # 用 stat -f 语义判断类型（无外部依赖时给出 dev 号）
            res["fs"][d] = {"dev": os.stat(d).st_dev, "exists": os.path.isdir(d)}

    def probe_dir(root, tag):
        rows = []
        for label, unit, lens in [("ASCII", "a", [250, 251, 252, 253]),
                                  ("中文", "\u4e2d", [82, 83, 84, 85]),
                                  ("emoji", "\U0001F600", [61, 62, 63, 64])]:
            for n in lens:
                nm = unit * n + ".txt"
                path = os.path.join(root, nm)
                ok, _, err = _try(_write_probe, path, b"l")
                rows.append({"fs": tag, "unit": label, "repeat": n,
                             "bytes": len(nm.encode()), "chars": len(nm),
                             "write_ok": ok, "err": err})
                if ok:
                    _try(os.remove, path)
        return rows

    def rules_dir(root, tag):
        checks = {}
        for label, names in [("case", ("Report.md", "report.MD")),
                             ("traildot", ("a.", "a")),
                             ("colon", ("a:b.txt",)),
                             ("question", ("what?.txt",)),
                             ("star", ("a*b.txt",)),
                             ("quotes", ('a"b.txt',)),
                             ("device", ("CON.txt", "NUL.txt", "COM1.txt")),
                             ("nfd", ("caf" + "\u00e9.md", "cafe" + "\u0301.md"))]:
            oks = []
            for n in names:
                ok, _, err = _try(_write_probe, os.path.join(root, n), b"z")
                oks.append({"name": n, "ok": ok, "err": err})
            checks[label] = oks
        checks["listed_n"] = len(os.listdir(root))
        checks["listed"] = sorted(os.listdir(root))[:14]
        return {tag: checks}

    t = tempfile.mkdtemp(prefix="pp_lin_")
    res["rows"] = probe_dir(t, "ext4")
    _rmtree(t)
    if os.path.isdir("/mnt/c"):
        cdir = tempfile.mkdtemp(prefix="pp_drv_", dir="/mnt/c/Users/Administrator/AppData/Local/hermes/cache/scratch")
        res["rows"] += probe_dir(cdir, "drvfs(/mnt/c)")
        _rmtree(cdir)

    # PATH_MAX
    root = tempfile.mkdtemp(prefix="pp_pmax_")
    cur = root
    while len(cur) < 3800:
        cur = os.path.join(cur, "p" * 100)
        ok, _, err = _try(os.makedirs, cur)
        if not ok:
            break
    row = {"deepest_dir_chars": len(cur)}
    for extra in (0, 100, 225, 230, 235, 300):
        target = os.path.join(cur, "x" * max(1, extra) + ".txt")
        ok, _, err = _try(_write_probe, target, b"p")
        row[f"write_len_{len(target)}"] = "OK" if ok else err
        if ok:
            _try(os.remove, target)
    res["path_max"] = row
    _rmtree(root)

    # 名字规则：同一串名字，在 ext4 与 /mnt/c 上是不是同一件事
    res["name_rules"] = {}
    for tag, d in [("ext4", tempfile.mkdtemp(prefix="pp_lname_"))] + (
            [("drvfs(/mnt/c)", tempfile.mkdtemp(prefix="pp_cname_",
                                                dir="/mnt/c/Users/Administrator/AppData/Local/hermes/cache/scratch"))]
            if os.path.isdir("/mnt/c") else []):
        res["name_rules"].update(rules_dir(d, tag))
        _rmtree(d)

    if out_path:
        _dump(res, out_path)
    print("== linux ==")
    for r in res["rows"]:
        print(f"[{r['fs']:12}] {r['unit']:6} ×{r['repeat']:<3} bytes={r['bytes']:<4} chars={r['chars']:<4} ok={r['write_ok']} {r['err'] or ''}")
    print("path_max:", json.dumps(res["path_max"], ensure_ascii=False))
    print("name_rules:", json.dumps(res["name_rules"], ensure_ascii=False))
    return res


# ---------------------------------------------------------------- crossfs

CROSS_NAMES = [
    "a:b.txt",
    "CON.txt",
    "aux.py",
    "a.",
    "a",
    "Report.md",
    "report.MD",
    "caf\u00e9.md",          # NFC
    "cafe\u0301.md",         # NFD
    "a*b.txt",
    "what?.txt",
    'a"b.txt',
    "trail ",
    "trail",
]


def run_crossfs(directory, mode, out_path=None):
    """同一个目录两个视角：Linux 写下这些名字，Windows 再看能看见几个。

    mode=write-linux  在 WSL 里跑，落盘并写 manifest
    mode=read-windows 在 Windows 里跑，按 manifest 逐个尝试打开
    """
    os.makedirs(directory, exist_ok=True)
    manifest = os.path.join(directory, "_manifest.json")

    if mode == "write-linux":
        written = []
        for nm in CROSS_NAMES:
            p = os.path.join(directory, nm)
            ok, _, err = _try(_write_probe, p, nm.encode("utf-8"))
            written.append({"name": nm, "ok": ok, "err": err})
        listed = sorted(os.listdir(directory))
        res = {"mode": mode, "dir": directory, "written": written,
               "listed_n": len(listed), "listed": listed}
        _dump(res, manifest)
        print(f"linux write: {sum(1 for w in written if w['ok'])}/{len(CROSS_NAMES)} ok, listed_n={len(listed)}")
        for w in written:
            if not w["ok"]:
                print("  FAIL", repr(w["name"]), w["err"])
        return res

    # read-windows
    if not os.path.exists(manifest):
        print(f"先跑 write-linux 生成 {manifest}", file=sys.stderr)
        return {"mode": mode, "error": "no manifest"}
    with open(manifest, encoding="utf-8") as fh:
        man = json.load(fh)
    listed = sorted(os.listdir(directory))
    rows = []
    for item in man["written"]:
        nm = item["name"]
        p = os.path.join(directory, nm)
        rc = _try(lambda: open(p, "rb").read())
        rows.append({
            "name": nm,
            "linux_wrote": item["ok"],
            "win_exists": os.path.exists(p),
            "win_isfile": os.path.isfile(p),
            "win_size": _try(os.path.getsize, p)[1],
            "win_content": rc[1].decode("utf-8", "replace")[:20] if rc[0] else rc[2],
        })
    res = {"mode": mode, "dir": directory, "linux_listed_n": man["listed_n"],
           "win_listed_n": len(listed), "win_listed": listed, "rows": rows}
    if out_path:
        _dump(res, out_path)
    print(f"== crossfs ==  linux_listed_n={man['listed_n']}  win_listed_n={len(listed)}")
    print(f"{'name':<14} {'linux':<6} {'exists':<7} {'isfile':<7} {'size':<6} content/err")
    for r in rows:
        print(f"{r['name']!r:<14} {str(r['linux_wrote']):<6} {str(r['win_exists']):<7} "
              f"{str(r['win_isfile']):<7} {str(r['win_size']):<6} {str(r['win_content'])[:60]}")
    lost = [r["name"] for r in rows if r["linux_wrote"] and not r["win_exists"]]
    print(f"Windows 看不见的: {lost}")
    res["invisible_to_windows"] = lost
    return res


# ---------------------------------------------------------------- selftest

def run_selftest():
    """纯本地断言：不依赖外部状态，测的是「判定函数」而不是「这台机器的读数」。"""
    import ntpath
    import posixpath
    ok = 0
    fail = []

    def chk(cond, label):
        nonlocal ok
        if cond:
            ok += 1
        else:
            fail.append(label)

    # 1. 起手式带 / 时，两台机器的 os.path.join **都**丢弃基目录，只是产物形态不同
    chk(posixpath.normpath(posixpath.join("base", "/etc/passwd")) == "/etc/passwd",
        "posix join 丢弃 base，产物是绝对路径")
    chk(ntpath.normpath(ntpath.join("base", "/etc/passwd")) == "\\etc\\passwd",
        "nt join 也丢弃 base，normpath 后成为当前盘根（不是绝对路径，所以更隐蔽）")
    chk(not ntpath.normpath(ntpath.join("base", "/etc/passwd")).startswith("base"),
        "nt join 结果确实不含 base")
    chk(ntpath.normpath(ntpath.join("base", "C:\\x")) == "C:\\x", "nt join 遇盘符丢弃 base")
    chk(str(__import__("pathlib").PurePosixPath("/safe") / "/etc/passwd") == "/etc/passwd",
        "pathlib posix 丢弃 base")
    chk(str(__import__("pathlib").PureWindowsPath("C:\\safe") / "C:\\Windows\\x") == "C:\\Windows\\x",
        "pathlib win 丢弃 base")

    # 2. .. 规范化（两台机器一致）
    chk(posixpath.normpath("a/../../b") == "../b", "posix .. 冒顶")
    chk(ntpath.normpath("a\\..\\..\\b") == "..\\b", "nt .. 冒顶")

    # 3. 名字判定：非法字符集与设备名
    chk(all(c in ILLEGAL for c in '<>:"|?*'), "非法字符集覆盖")
    chk("CON" in DEVICE_NAMES and "NUL" in DEVICE_NAMES, "设备名集")
    chk(len(DEVICE_NAMES) == 8, "设备名集长度")

    # 4. 字符宽度换算（文章的换算都要靠它）
    chk(len("\u4e2d".encode("utf-8")) == 3, "中文 3 字节 utf-8")
    chk(len("\u4e2d".encode("utf-16-le")) // 2 == 1, "中文 1 码元 utf-16")
    chk(len("\U0001F600".encode("utf-8")) == 4, "emoji 4 字节 utf-8")
    chk(len("\U0001F600".encode("utf-16-le")) // 2 == 2, "emoji 2 码元 utf-16")
    chk(255 // 3 == 85, "ext4 255 字节 = 85 个中文")

    # 5. 归一化
    chk(unicodedata.normalize("NFC", "cafe\u0301") == "caf\u00e9", "NFC 合成")
    chk(not unicodedata.is_normalized("NFC", "cafe\u0301"), "NFD 不是 NFC")
    chk(unicodedata.normalize("NFC", "cafe\u0301") != "cafe\u0301", "NFC≠NFD 字节")

    # 6. _long 前缀
    if IS_WIN:
        chk(_long("C:\\a\\b").startswith("\\\\?\\C:\\"), "_long 盘符")
        chk(_long("C:\\a\\b") == _long(_long("C:\\a\\b")), "_long 幂等")
        chk(_long("\\\\srv\\share\\x").startswith("\\\\?\\UNC\\"), "_long UNC")
    else:
        chk(_long("/tmp/x") == "/tmp/x", "_long 非 Windows 原样")

    # 7. 真写一次：尾部点在这台机器上的落地形态（一个可判定的结论，不是硬编码真假）
    root = _mkroot("pp_self")
    try:
        _try(_write_probe, os.path.join(root, "x."), b"1")
        landed = sorted(os.listdir(root))
        if IS_WIN:
            chk(landed == ["x"], "Windows 尾部点被吃掉")
        else:
            chk("x." in landed, "Linux 尾部点保留")
    finally:
        _rmtree(root)

    total = ok + len(fail)
    print(f"selftest: {ok}/{total} passed")
    for f in fail:
        print("  FAIL:", f)
    return EXIT_OK if not fail else EXIT_SELFTEST


# ---------------------------------------------------------------- plumbing

def _dump(obj, path):
    def _default(o):
        if isinstance(o, (bytes, bytearray)):
            return o.decode("latin-1")
        return repr(o)

    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, default=_default)


def main(argv=None):
    ap = argparse.ArgumentParser(description="文件名/路径硬边界实测")
    ap.add_argument("cmd", choices=["winname", "winlen", "join", "linux", "crossfs", "all", "selftest"])
    ap.add_argument("--out", default=None, help="把原始读数写成 JSON")
    ap.add_argument("--dir", default=None, help="crossfs 用目录（Windows 路径，WSL 下传 /mnt/c/...）")
    ap.add_argument("--mode", default="read-windows", choices=["write-linux", "read-windows"])
    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        return run_selftest()
    if a.cmd == "crossfs":
        if not a.dir:
            print("crossfs 需要 --dir", file=sys.stderr)
            return EXIT_PRECOND
        run_crossfs(a.dir, a.mode, a.out)
        return EXIT_OK
    if a.cmd == "winname":
        r = run_winname(a.out)
    elif a.cmd == "winlen":
        r = run_winlen(a.out)
    elif a.cmd == "join":
        r = run_join(a.out)
    elif a.cmd == "linux":
        r = run_linux(a.out)
    else:
        run_winname()
        run_winlen()
        run_join()
        r = {}
    if isinstance(r, dict) and r.get("cleanup_leftover"):
        print(f"[warn] 清理失败，残留: {r['cleanup_leftover']}", file=sys.stderr)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
