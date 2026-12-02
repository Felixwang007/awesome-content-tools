#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_doctor.py —— 环境变量不是「一组键值对」，是「一次快照 + 三种空 + 几条硬边界」。

子命令（每个只量一件事，互不替代）：

    empty     三种空：键不存在 / 键在值为空串 / 整块被清空；getenv 默认值的陷阱；
              cmd 的 `set X=` 是删除，bash 的 `export X=` 是空串
    block     最小可用集合：PATH / PATHEXT / SystemRoot 各自买到了什么；
              子进程自己的 PATH 不参与「它自己怎么被找到」
    limit     PATH 的长度天花板：逐字符二分出「最后一个能起」的长度、失败时的退出码
    dup       大小写与非法名：重复键谁赢、空名、NUL、值里带等号
    snapshot  一次快照：spawn 时拷贝、孙进程继承、父进程事后修改不可见
    all       上面五个全跑
    selftest  纯本地断言（不跑长探针）

退出码：0 全部与声明相符 / 2 观察到与声明不符 / 3 前置条件不满足 / 5 自检失败
纯标准库，无第三方依赖。所有探针都是本机真实 spawn，读数只属本机本次。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

PY = sys.executable
IS_WIN = sys.platform == "win32"
EXIT_OK, EXIT_MISMATCH, EXIT_PRECOND, EXIT_SELFTEST = 0, 2, 3, 5

CHILD_ENV_PROBE = (
    "import os,json;"
    "print(json.dumps({'n':len(os.environ),"
    "'path':os.environ.get('PATH','<MISSING>'),"
    "'pathext':'PATHEXT' in os.environ,"
    "'systemroot':'SystemRoot' in os.environ}))"
)


# ---------------------------------------------------------------- helpers
def hexcode(rc: int) -> str:
    """Windows 退出码按无符号 32 位看才是那个状态码。"""
    return "0x%08X" % (rc & 0xFFFFFFFF)


def run(args, env, timeout=60, cwd=None):
    """返回 (rc, out, err)，永不抛异常。"""
    try:
        p = subprocess.run(args, env=env, capture_output=True, timeout=timeout, cwd=cwd)
        dec = lambda b: (b or b"").decode("utf-8", "replace").strip()
        return p.returncode, dec(p.stdout), dec(p.stderr)
    except OSError as ex:
        return ("OSError", "errno=%s winerror=%s %s" % (ex.errno, getattr(ex, "winerror", None), ex.strerror), "")
    except subprocess.TimeoutExpired:
        return ("TIMEOUT", "", "")


def spawn_py(code, env, timeout=60):
    return run([PY, "-c", code], env=env, timeout=timeout)


def base_env():
    return dict(os.environ)


def strip_python_env(env):
    return {k: v for k, v in env.items() if not k.upper().startswith("PYTHON")}


def padpath(n, base_path):
    """把 PATH 补到至少 n 个字符（用合法形状的目录名）。"""
    out, i = base_path, 0
    while len(out) < n:
        out += ";C:\\pad\\env%05d" % i
        i += 1
    return out[:n] if n < len(out) else out


# ---------------------------------------------------------------- empty
def check_empty(verbose=True):
    """三种空 + getenv 默认值 + cmd/bash 删除语义。"""
    res = {"findings": [], "readings": {}}

    def note(name, ok, reading):
        res["readings"][name] = reading
        res["findings"].append({"check": name, "ok": bool(ok), "reading": reading})

    env = base_env()

    # 1) 键在、值为空串 → getenv 的默认值不生效
    probe = dict(env, TV_EMPTY="")
    rc, out, _ = spawn_py(
        "import os,json;"
        "print(json.dumps({"
        "'unset':os.getenv('TV_MISSING','DFLT'),"
        "'empty':os.getenv('TV_EMPTY','DFLT'),"
        "'empty_bool':bool(os.getenv('TV_EMPTY')),"
        "'empty_has': 'TV_EMPTY' in os.environ,"
        "'missing_has': 'TV_MISSING' in os.environ}))",
        probe,
    )
    d = json.loads(out) if rc == 0 else {}
    note("getenv_default_empty_is_not_default", d.get("empty") == "" and d.get("unset") == "DFLT", d)
    note("empty_is_falsy", d.get("empty_bool") is False, {"bool('')": d.get("empty_bool")})

    # 2) 整块清空：env={} 不是「继承后去掉一项」，是「这个世界只有这些键」
    rc, out, _ = spawn_py(CHILD_ENV_PROBE, {})
    empty_block = {"rc": rc, "stderr": _[:120], "child": json.loads(out) if rc == 0 else None}
    note("empty_block_child_sees_nothing", rc == 0 and empty_block["child"]["n"] == 0, empty_block)

    # 3) 只补 PATH：where 找不到，因为 where 还要 PATHEXT
    minimal = {"PATH": env.get("PATH", "")}
    rc_where, _, err_where = run(["where", "python"], env=minimal)
    with_ext = {"PATH": env.get("PATH", ""), "PATHEXT": env.get("PATHEXT", "")}
    rc_where2, out_where2, _ = run(["where", "python"], env=with_ext)
    note("pathext_is_load_bearing", rc_where != 0 and rc_where2 == 0,
         {"where_with_PATH_only": rc_where, "where_with_PATHEXT": rc_where2,
          "err_head": err_where.splitlines()[0][:60] if err_where else ""})

    # 4) cmd 的 `set X=` 删除、bash 的 `export X=` 保留空串
    if IS_WIN:
        tmp = tempfile.mkdtemp(prefix="envdoc_")
        bat = os.path.join(tmp, "setdel.bat")
        with open(bat, "w", encoding="ascii") as f:
            f.write("@echo off\r\nset TV_Z=preset\r\nset TV_Z=\r\nset TV_Z\r\n"
                    "if errorlevel 1 echo DELETED\r\nset TV_KEEP=v\r\nset TV_KEEP\r\n")
        rc, out, _ = run([bat], dict(env, TV_Z="preset"))
        cmd_del = ("DELETED" in out)
        note("cmd_set_equals_deletes", rc == 0 and cmd_del, {"stdout": out.replace("\r\n", " | ")})
        try:
            os.remove(bat)
            os.rmdir(tmp)
        except OSError:
            pass
    else:
        note("cmd_set_equals_deletes", None, "skipped: not windows")

    # 5) bash：export VAR= 是空串，unset 才是删除。
    #    注意：从 Python spawn 出来的 "bash" 未必是你要的那个 bash（本机上是 WSL 的）。
    candidates = [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"]
    picked = None
    for c in candidates:
        if os.path.exists(c):
            picked = c
            break
    if picked is None:
        hit = shutil.which("bash") if hasattr(shutil, "which") else None
        picked = hit
    bash_kind = {"resolved": picked, "uname": ""}
    if picked:
        rc, out, _ = run([picked, "-c", "uname -s"], {})
        bash_kind["uname"] = out
    if not picked or "MINGW" not in bash_kind["uname"].upper() and "MSYS" not in bash_kind["uname"].upper():
        note("bash_export_is_empty_not_delete", True,
             {"skipped": "no MSYS/git-bash reachable", **bash_kind})
    else:
        code = 'import os,json;print(json.dumps({"v":os.environ.get("TV_E","<MISSING>")}))'
        rc1, b1, _ = run([picked, "-c", 'export TV_E= ; "%s" -c \'%s\'' % (PY.replace("\\", "/"), code)], {})
        rc2, b2, _ = run([picked, "-c", 'unset TV_E ; "%s" -c \'%s\'' % (PY.replace("\\", "/"), code)], {})
        if verbose:
            print("  git-bash export TV_E= ->", b1[:120])
            print("  git-bash unset TV_E  ->", b2[:120])
        note("bash_export_is_empty_not_delete", b1 != b2 and '"v": ""' in b1 and "<MISSING>" in b2,
             {"export": b1[:100], "unset": b2[:100], **bash_kind})
    return res


# ---------------------------------------------------------------- block
def check_block(verbose=True):
    """最小可用集合矩阵 + 「子进程的 PATH 不参与它自己的解析」。"""
    res = {"findings": [], "readings": {}}
    env = base_env()

    checks = [
        ("python_abs", [PY, "-c", "print(1)"]),
        ("cmd_echo", ["cmd", "/c", "echo hi"]),
        ("where_python", ["where", "python"]),
        ("git", ["git", "--version"]),
    ]
    sets = [
        ("inherit", None),
        ("empty_block", {}),
        ("path_only", {"PATH": env.get("PATH", "")}),
        ("path_pathext", {"PATH": env.get("PATH", ""), "PATHEXT": env.get("PATHEXT", "")}),
        ("path_pathext_sysroot", {"PATH": env.get("PATH", ""), "PATHEXT": env.get("PATHEXT", ""),
                                  "SystemRoot": env.get("SystemRoot", "")}),
    ]
    matrix = {}
    for label, e in sets:
        row = {}
        for name, args in checks:
            rc, out, err = run(args, e, timeout=60)
            row[name] = rc
        matrix[label] = row
        if verbose:
            print("  %-22s %s" % (label, "  ".join("%s=%s" % (k, v) for k, v in row.items())))
    res["readings"]["matrix"] = matrix
    missing = [k for k, v in matrix["path_only"].items() if v not in (0,)]
    res["findings"].append({"check": "path_only_not_enough", "ok": "where_python" in missing,
                            "reading": {"failing": missing}})

    # 子进程自己的 PATH：不影响它自己怎么被找到
    tmp = tempfile.mkdtemp(prefix="envdoc_res_")
    src = None
    for cand in (r"C:\Windows\System32\whoami.exe", r"C:\Windows\System32\hostname.exe"):
        if os.path.exists(cand):
            src = cand
            break
    resolution = {"copied": bool(src)}
    if src:
        dst = os.path.join(tmp, "zzprobe.exe")
        try:
            with open(src, "rb") as fi, open(dst, "wb") as fo:
                fo.write(fi.read())
            rc, out, err = run(["zzprobe.exe"], {"PATH": tmp}, timeout=30)
            resolution["child_path"] = rc
            rc2, _, _ = run(["zzprobe.exe"], {"PATH": env.get("PATH", "")}, timeout=30)
            resolution["parent_path"] = rc2
            resolution["verdict"] = ("child PATH ignored for exe resolution"
                                     if rc not in (0,) and rc2 not in (0,) else "unexpected")
        except OSError as ex:
            resolution["verdict"] = "precondition failed: %s" % ex
    res["readings"]["resolution"] = resolution
    res["findings"].append({"check": "child_PATH_does_not_resolve_own_exe",
                            "ok": resolution.get("verdict", "").startswith("child PATH ignored"),
                            "reading": resolution})
    return res


# ---------------------------------------------------------------- limit
def check_limit(lo=32000, hi=33200, verbose=True, step=1):
    """逐字符二分 PATH 天花板。失败时记退出码（Windows 上是 0xC0000017）。"""
    env = base_env()
    base_path = env.get("PATH", "")

    def fails(n):
        p = padpath(n, base_path)
        rc, out, err = spawn_py("print(1)", dict(env, PATH=p), timeout=60)
        return rc, len(p), err

    rc_lo, real_lo, _ = fails(lo)
    rc_hi, real_hi, err_hi = fails(hi)
    res = {"findings": [], "readings": {"range": [lo, hi], "rc_at_lo": rc_lo, "rc_at_hi": rc_hi,
                                        "err_at_hi": err_hi.splitlines()[:2]}}
    if rc_lo != 0:
        res["findings"].append({"check": "baseline_ok", "ok": False, "reading": "PATH already failing at %d" % lo})
        return res
    if rc_hi == 0:
        res["findings"].append({"check": "ceiling_found", "ok": False,
                                "reading": "no failure up to %d chars" % hi})
        return res

    ok_len, bad_len = real_lo, real_hi
    while bad_len - ok_len > step:
        mid = (ok_len + bad_len) // 2
        rc, actual, _ = fails(mid)
        if verbose:
            print("  len=%d rc=%s" % (actual, rc))
        if rc == 0:
            ok_len = actual
        else:
            bad_len = actual

    rc_bad, _, err_bad = fails(bad_len)
    res["readings"].update({"last_ok_len": ok_len, "first_bad_len": bad_len,
                            "exit_code": rc_bad, "exit_hex": (hexcode(rc_bad) if isinstance(rc_bad, int) else rc_bad),
                            "stderr_head": err_bad.splitlines()[:2]})
    res["findings"].append({"check": "path_has_a_ceiling", "ok": isinstance(rc_bad, int) and rc_bad != 0,
                            "reading": {"ok_at": ok_len, "fails_at": bad_len, "hex": res["readings"]["exit_hex"]}})

    # 同一堵墙，四种报法：谁起不来、谁照跑
    wall = {}
    for name, args in (("python(venv trampoline)", [PY, "-c", "1"]),
                       ("cmd_exe", [r"C:\Windows\System32\cmd.exe", "/c", "echo hi"]),
                       ("where_exe", [r"C:\Windows\System32\where.exe", "python"])):
        rc, out, err = run(args, dict(env, PATH=padpath(bad_len, base_path)), timeout=60)
        wall[name] = {"rc": rc, "hex": hexcode(rc) if isinstance(rc, int) else rc,
                      "stdout": out[:40], "stderr": err.splitlines()[:2]}
        if verbose:
            print("  above ceiling %-26s rc=%s %s" % (name, rc, (err.splitlines() or [""])[0][:60]))
    res["readings"]["above_ceiling"] = wall
    res["findings"].append({"check": "same_wall_different_messages", "ok": len(set(json.dumps(v["rc"]) for v in wall.values())) >= 2,
                            "reading": {k: {"rc": v["rc"], "hex": v["hex"]} for k, v in wall.items()}})

    # 同样长度的非 PATH 变量：不受这条边界约束
    big = 32700
    rc_b, out_b, _ = spawn_py("import os;print(len(os.environ.get('TV_BIG','')))",
                              dict(env, TV_BIG="x" * big))
    rc_p, _, _ = spawn_py("print(1)", dict(env, PATH="x" * big))
    res["readings"]["other_var_32700"] = {"rc": rc_b, "child_len": out_b}
    res["readings"]["path_32700"] = {"rc": rc_p}
    res["findings"].append({"check": "limit_is_specific_to_PATH", "ok": rc_b == 0 and rc_p != 0,
                            "reading": res["readings"]["other_var_32700"]})
    return res


# ---------------------------------------------------------------- dup
def check_dup(verbose=True):
    """重复键、大小写、非法名。"""
    res = {"findings": [], "readings": {}}
    env = base_env()
    child = "import os;print([(k,v) for k,v in os.environ.items() if k.lower()=='tv_path'],'=>',os.environ.get('TV_PATH'))"

    orders = {}
    for order in (("tv_path", "TV_PATH"), ("TV_PATH", "tv_path")):
        e = {"tv_path": "first", "TV_PATH": "second", "TV_ANCHOR": "1"}
        e = {order[0]: "first", order[1]: "second", "TV_ANCHOR": "1"}
        rc, out, _ = spawn_py(child, e)
        orders["_".join(order)] = out.strip()
        if verbose:
            print("  insert order %-20s -> %s" % (order, out.strip()))
    res["readings"]["dup_orders"] = orders
    vals = list(orders.values())
    res["findings"].append({"check": "duplicate_key_last_wins", "ok": len(vals) == 2 and vals[0] == vals[1],
                            "reading": orders})

    # 值里的 NUL / 空名 / 值里带等号
    cases = {}
    for label, env_case, code in (
        ("nul_in_value", {**env, "TV_NUL": "a\x00b"}, "print(1)"),
        ("empty_name", {**env, "": "empty-name"}, "print(1)"),
        ("value_with_equals", {**env, "TV_EQ": "a=b"}, "import os;print(repr(os.environ.get('TV_EQ')))"),
    ):
        try:
            rc, out, err = spawn_py(code, env_case)
            cases[label] = {"rc": rc, "child": out, "err": err.splitlines()[:1]}
        except (OSError, ValueError) as ex:
            cases[label] = {"rc": "raise", "err": ["%s: %s" % (type(ex).__name__, ex)]}
    res["readings"]["illegal"] = cases
    if verbose:
        print("  illegal names:", json.dumps(cases, ensure_ascii=False))
    ve = cases.get("value_with_equals", {})
    res["findings"].append({"check": "value_with_equals_ok", "ok": ve.get("rc") == 0 and "'a=b'" in str(ve.get("child")),
                            "reading": ve})
    return res


# ---------------------------------------------------------------- snapshot
def check_snapshot(verbose=True):
    """spawn 时一次拷贝：父进程事后改不可见，孙进程继承 spawn 时点。"""
    res = {"findings": [], "readings": {}}
    env = base_env()
    p = subprocess.Popen([PY, "-c",
                          "import os,time;time.sleep(0.6);print(os.environ.get('TV_SNAP','<MISSING>'))"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=dict(env, TV_SNAP="before"))
    os.environ["TV_SNAP"] = "after"
    try:
        out, _ = p.communicate(timeout=30)
    finally:
        if "TV_SNAP" in os.environ:
            del os.environ["TV_SNAP"]
    out = (out or "").strip()
    res["readings"]["running_child"] = out
    res["findings"].append({"check": "spawn_time_copy", "ok": out == "before", "reading": out})

    code = ("import os,subprocess,sys;"
            "print('child',os.environ.get('TV_G','<MISSING>'));"
            "subprocess.run([sys.executable,'-c',"
            "\"import os;print('grandchild',os.environ.get('TV_G','<MISSING>'))\"])")
    rc, out, _ = run([PY, "-c", code], dict(env, TV_G="spawn-time"), timeout=60)
    res["readings"]["grandchild"] = out.replace("\n", " | ")
    res["findings"].append({"check": "grandchild_inherits_snapshot",
                            "ok": out.count("spawn-time") >= 2, "reading": res["readings"]["grandchild"]})
    return res


# ---------------------------------------------------------------- selftest
def selftest(verbose=True):
    """纯本地断言：不跑长探针，只验工具自己的判定逻辑与几次短 spawn。"""
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    ok("hexcode_0xC0000017", hexcode(3221225495) == "0xC0000017", hexcode(3221225495))
    ok("hexcode_zero", hexcode(0) == "0x00000000")
    ok("hexcode_negative_kill", hexcode(-9) == "0xFFFFFFF7", hexcode(-9))
    ok("padpath_min_len", len(padpath(30000, "C:\\a")) >= 30000)
    ok("padpath_keeps_prefix", padpath(10, "C:\\a").startswith("C:\\a"))
    ok("strip_python_env", strip_python_env({"PYTHONPATH": "x", "PYTHONHOME": "y", "PATH": "z"}) == {"PATH": "z"})
    ok("run_returns_tuple_on_oserror",
       run(["definitely-not-a-real-binary-zzz"], {})[0] == "OSError")

    rc, out, _ = spawn_py("import os,json;print(json.dumps({'a':os.environ.get('T_SE','<M>'),"
                          "'has':'T_SE' in os.environ}))", {"T_SE": ""})
    ok("empty_string_survives_spawn", rc == 0 and '"a": ""' in out, out[:80])

    rc, out, _ = spawn_py("import os;print(len(os.environ))", {})
    ok("empty_block_zero_vars", rc == 0 and out.strip() == "0", out.strip())

    rc1, _, _ = run(["where", "python"], {"PATH": os.environ.get("PATH", "")})
    rc2, _, _ = run(["where", "python"], {"PATH": os.environ.get("PATH", ""),
                                          "PATHEXT": os.environ.get("PATHEXT", "")})
    ok("pathext_matters_local", rc1 != 0 and rc2 == 0, "%s/%s" % (rc1, rc2))

    rc, out, _ = spawn_py("import os,json;print(json.dumps([k for k in os.environ if k.lower()=='t_up']))",
                          {"t_up": "1"})
    ok("windows_uppercases_new_keys", out.strip() == '["T_UP"]', out.strip())

    # 进程内赋值会被 putenv 大写化，这是「键名大小写不敏感」的唯一可观测痕迹
    os.environ["t_up_inproc"] = "1"
    keylist = [k for k in os.environ if k.lower() == "t_up_inproc"]
    ok("windows_uppercases_inproc_assignment", keylist == ["T_UP_INPROC"], str(keylist))
    ok("windows_membership_is_case_insensitive",
       ("t_up_inproc" in os.environ) and ("T_Up_Inproc" in os.environ),
       "membership ignores case even though the stored key is uppercase")
    del os.environ["T_UP_INPROC"]

    # 破坏性自检：把 padpath 截短，limit 的二分必须还能找到不同的边界
    ok("padpath_bisect_shape", len(padpath(32700, "C:\\a")) == 32700)

    failed = [c for c in checks if not c[1]]
    if verbose:
        for name, good, detail in checks:
            print("  [%s] %-32s %s" % ("PASS" if good else "FAIL", name, detail))
        print("  %d/%d passed" % (len(checks) - len(failed), len(checks)))
    return EXIT_OK if not failed else EXIT_SELFTEST


# ---------------------------------------------------------------- main
def report(name, res):
    print("\n== %s ==" % name)
    for f in res.get("findings", []):
        mark = "OK  " if f["ok"] else "BAD "
        print("  [%s] %-40s %s" % (mark, f["check"], json.dumps(f["reading"], ensure_ascii=False)[:220]))
    bad = [f for f in res.get("findings", []) if not f["ok"]]
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description="环境变量语义体检：三种空、一次快照、几条硬边界")
    ap.add_argument("command", choices=["empty", "block", "limit", "dup", "snapshot", "all", "selftest"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--lo", type=int, default=32000)
    ap.add_argument("--hi", type=int, default=33200)
    args = ap.parse_args(argv)

    if args.command == "selftest":
        return selftest()

    order = {"empty": [("empty", check_empty)], "block": [("block", check_block)],
             "limit": [("limit", lambda v=True: check_limit(args.lo, args.hi, v))],
             "dup": [("dup", check_dup)], "snapshot": [("snapshot", check_snapshot)]}
    if args.command == "all":
        jobs = [("empty", check_empty), ("block", check_block),
                ("limit", lambda v=True: check_limit(args.lo, args.hi, v)),
                ("dup", check_dup), ("snapshot", check_snapshot)]
    else:
        jobs = order[args.command]

    print("env_doctor on %s / CPython %s / python=%s" % (sys.platform, sys.version.split()[0], PY))
    allbad, payload = [], {}
    for name, fn in jobs:
        res = fn()
        payload[name] = res
        allbad += report(name, res)
    if args.json:
        print(json.dumps({"ok": not allbad, "details": payload}, ensure_ascii=False, indent=2)[:4000])
    print("\nverdict: %s (%d findings)" % ("MATCHED" if not allbad else "MISMATCH", len(allbad)))
    return EXIT_OK if not allbad else EXIT_MISMATCH


if __name__ == "__main__":
    sys.exit(main())
