#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""repro_probe.py — 可复现性探针：同一段程序跑 N 次，到底几次结果一样？

两条独立通道：
  probe  — 动态：以不同 PYTHONHASHSEED 反复执行一个脚本，对 stdout 取 sha256，
           数「不同结果」的个数，并给出首个分歧字节位置。
  audit  — 静态：AST 扫描源码里的非确定性来源（集合迭代顺序、目录列举顺序、
           内建 hash()、进程内随机、挂钟时间进产物）。

退出码：0 一致/无发现  2 有分歧/有发现  3 零输入（没东西可测，不是「干净」）
纯 stdlib，不需要第三方依赖。

用法：
  python repro_probe.py probe samples/nondet_pipeline.py --runs 20
  python repro_probe.py ablate samples/nondet_pipeline.py --runs 20
  python repro_probe.py audit <dir_or_file> [--json out.json]
  python repro_probe.py selftest
"""
import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- probe (动态)

def run_once(script, seed, extra_env=None, timeout=60):
    """在指定 PYTHONHASHSEED 下跑一次脚本，返回 (returncode, stdout_bytes, stderr_bytes)。"""
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = str(seed)
    env.pop("PYTHONPATH", None)  # 别让调用方的 import 路径混进来
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    script_abs = os.path.abspath(script)
    p = subprocess.run([sys.executable, script_abs], capture_output=True,
                       env=env, timeout=timeout, cwd=os.path.dirname(script_abs) or None)
    return p.returncode, p.stdout, p.stderr


def probe(script, runs=20, fixed_seed=None, extra_env=None):
    """跑 runs 次，返回统计字典。fixed_seed 不为 None 时所有次都用同一个 seed。"""
    records = []
    for i in range(runs):
        seed = fixed_seed if fixed_seed is not None else i + 1
        rc, out, err = run_once(script, seed, extra_env=extra_env)
        records.append({"run": i + 1, "seed": seed, "rc": rc,
                        "sha": sha(out), "bytes": len(out), "stdout": out,
                        "stderr": err.decode("utf-8", "replace")[:800]})
    digests = [r["sha"] for r in records]
    uniq = []
    for d in digests:
        if d not in uniq:
            uniq.append(d)
    bad_rc = [r["run"] for r in records if r["rc"] != 0]
    return {
        "script": os.path.basename(script),
        "runs": runs,
        "seed_mode": "fixed=%s" % fixed_seed if fixed_seed is not None else "vary(1..N)",
        "distinct": len(uniq),
        "distinct_ratio": round(len(uniq) / runs, 4),
        "nonzero_rc_runs": bad_rc,
        "first_error": records[0]["stderr"] if bad_rc else "",
        "records": records,
    }


def first_divergence(a, b):
    """两份 stdout 的最早分歧位置（字节偏移，-1 表示无分歧）。"""
    n = min(len(a), len(b))
    for i in range(n):
        if a[i] != b[i]:
            return i
    return -1 if len(a) == len(b) else n


def show_probe(res, show_text=False):
    print("脚本 %s | %s | 跑 %d 次" % (res["script"], res["seed_mode"], res["runs"]))
    print("不同结果数: %d/%d (%.0f%%)" % (res["distinct"], res["runs"], 100 * res["distinct_ratio"]))
    if res["nonzero_rc_runs"]:
        print("!! 非零退出码的轮次: %d/%d" % (len(res["nonzero_rc_runs"]), res["runs"]))
        if res["first_error"]:
            print("!! 首次报错: %s" % res["first_error"].strip().splitlines()[-1][:200])
        if len(res["nonzero_rc_runs"]) == res["runs"]:
            print("!! 全部轮次都失败了 —— 此时的「一致」是空输出的一致，不是可复现")
    # 唯一输出样本
    seen = {}
    for r in res["records"]:
        seen.setdefault(r["sha"], r["run"])
    print("首次出现的轮次: %s" % list(seen.values()))
    if res["distinct"] > 1:
        a = res["records"][0]["stdout"]
        b = next(r["stdout"] for r in res["records"] if r["sha"] != res["records"][0]["sha"])
        off = first_divergence(a, b)
        print("首个分歧字节偏移: %d" % off)
        if off >= 0:
            lo = max(0, off - 40)
            print("  第1轮: ...%r" % a[lo:off + 60].decode("utf-8", "replace"))
            print("  第N轮: ...%r" % b[lo:off + 60].decode("utf-8", "replace"))
    if show_text:
        print("--- 第 1 轮 stdout ---")
        print(res["records"][0]["stdout"].decode("utf-8", "replace"))
    return res["distinct"]


def verdict(res):
    """把探针结果翻成退出码：0 一致 / 2 有分歧 / 4 全跑失败（无有效产物）。"""
    if res["nonzero_rc_runs"] and len(res["nonzero_rc_runs"]) == res["runs"]:
        return 4, "INVALID（全部轮次失败，没有可比的产物）"
    if res["nonzero_rc_runs"]:
        return 2, "PARTIAL（部分轮次失败，分歧不能全算在非确定性头上）"
    if res["distinct"] == 1:
        return 0, "REPRODUCIBLE"
    return 2, "NONDETERMINISTIC"


ABLATIONS = [
    ("baseline（一根不修）", {}),
    ("+DIR", {"DET_DIR": "1"}),
    ("+DIR+SET", {"DET_DIR": "1", "DET_SET": "1"}),
    ("+DIR+SET+SHA", {"DET_DIR": "1", "DET_SET": "1", "DET_SHA": "1"}),
    ("+DIR+SET+SHA+CLOCK", {"DET_DIR": "1", "DET_SET": "1", "DET_SHA": "1", "DET_CLOCK": "1"}),
    ("all_fixed（五根全修）", {"DET_DIR": "1", "DET_SET": "1", "DET_SHA": "1",
                            "DET_CLOCK": "1", "DET_RAND": "1"}),
]
ALL_FIXES = {"DET_DIR": "1", "DET_SET": "1", "DET_SHA": "1", "DET_CLOCK": "1", "DET_RAND": "1"}
AXES = ("DET_DIR", "DET_SET", "DET_SHA", "DET_CLOCK", "DET_RAND")


def ablate(script, runs=20):
    """两段测量：
    A 累加修复 —— 一根一根关，看要关到第几根才第一次出现「1 个结果」；
    B 留一法   —— 五根里只留一根不修，看单根是否足以独力毁掉可复现性。
    这两段回答的是不同问题：A 回答「要修几处」，B 回答「是不是每根都算数」。
    """
    print("A. 累加修复（每关掉一根就重测）")
    rows = []
    for name, env in ABLATIONS:
        res = probe(script, runs=runs, extra_env=env)
        rows.append((name, res["distinct"], res["distinct_ratio"]))
        print("   %-26s 不同结果 %2d/%d" % (name, res["distinct"], runs))
    print()
    print("B. 留一法（五根里只留一根不修，其余全修）")
    for axis in AXES:
        env = {k: v for k, v in ALL_FIXES.items() if k != axis}
        res = probe(script, runs=runs, extra_env=env)
        print("   只留 %-10s 不修 -> 不同结果 %2d/%d" % (axis, res["distinct"], runs))
    return rows


# ---------------------------------------------------------------- audit (静态)

def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _name(node.value) + "." + node.attr
    return ""


SET_CTORS = {"set", "frozenset", "setdefault"}
LISTY = {"list", "tuple", "sorted"}
SINK_FUNCS = {"print", "write", "writelines", "join", "dumps", "dump", "hexdigest",
              "update", "sha256", "md5", "sha1", "blake2b", "return"}


_SEG_LAST = [None, None]  # (source 对象, 已切好的行) —— 一次文件只切一次


def _seg(src, node):
    """等价于 ast.get_source_segment，但不在每次调用时重切整个文件。

    CPython 的 get_source_segment 内部每次都 splitlines() 一整个源文件。对
    「一个函数包着几千条语句」的生成式代码（例如 setuptools 里那块 347 KB 的
    fastjsonschema 校验表），每个节点都重切一遍 → 单文件可以把扫描拖成分钟级。
    这里按 source 对象做一层缓存：只有换文件时才重新切。
    """
    if _SEG_LAST[0] is not src:
        _SEG_LAST[0] = src
        _SEG_LAST[1] = src.splitlines(keepends=True)
    lines = _SEG_LAST[1]
    try:
        lineno = node.lineno - 1
        end_lineno = node.end_lineno - 1
        col = node.col_offset
        end_col = node.end_col_offset
    except AttributeError:
        return None
    if lineno < 0 or end_lineno < 0 or end_col is None:
        return None
    if lineno == end_lineno:
        return lines[lineno][col:end_col]
    first = lines[lineno][col:]
    last = lines[end_lineno][:end_col]
    return "".join([first] + lines[lineno + 1:end_lineno] + [last])


def _stmt_text(src, node):
    """取节点所在的整条语句源码，用来判断外面有没有包 sorted()。"""
    seg = _seg(src, node) or ""
    return seg


def _sink_wrapped(src, node, names):
    """set(...)/listdir(...) 的结果是否被直接塞进输出类调用或 return。"""
    target = _seg(src, node) or ""
    # 用原文做一次保守判断：只要同一表达式里出现了 join/list/tuple/dumps/print/write/return
    return any(("(" + n + "(") in target or (n + "(" in target) for n in names)


def _walk_skip_nested(fn):
    """遍历函数体内的节点，但不进入嵌套 def / lambda（那是另一个作用域）。"""
    nested = set()
    for n in ast.walk(fn):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and n is not fn:
            for m in ast.walk(n):
                nested.add(id(m))
    for n in ast.walk(fn):
        if id(n) not in nested:
            yield n


UNORDERED_SRC = ("os.listdir", "os.scandir", "glob.glob", ".iterdir")
SINK_STMTS = ("print(", "write(", "writelines(", "dumps(", "join(", "dump(")


def _unordered_kind(val):
    """看一眼赋值右侧的来源，判断这个值是不是「顺序不由代码决定」。"""
    if val is None:  # 只有注解没有值的 AnnAssign
        return None
    if isinstance(val, ast.Set):
        return "RP002", "集合字面量"
    for n in ast.walk(val):
        if isinstance(n, ast.Call):
            nm = _name(n.func)
            if nm in ("os.listdir", "os.scandir", "glob.glob") or nm.endswith(".iterdir"):
                return "RP001", "文件系统列举"
            if nm in ("set", "frozenset"):
                return "RP002", "set()"
    return None


def taint_findings(src, fn, path):
    """轻量数据流：无序来源赋值给变量 -> 变量被转成序列/字符串进产物，就算一条。

    静态扫描看不见条件分支里哪条是默认路径，所以这门规则只回答
    「这个函数的产物里有没有一列顺序不由代码决定的东西」。
    刻意不报 «return 一个 set» 这种写法：集合本身无序，没人指望它有顺序。
    """
    out = []
    taints = []  # (name, rule, node, human)
    for n in _walk_skip_nested(fn):
        if not isinstance(n, (ast.Assign, ast.AnnAssign)):
            continue
        val = n.value
        if "sorted(" in (_seg(src, val) or ""):
            continue
        kind = _unordered_kind(val)
        if not kind:
            continue
        rule, human = kind
        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
        for t in targets:
            if isinstance(t, ast.Name):
                taints.append((t.id, rule, n, human))
    if not taints:
        return out

    for n in _walk_skip_nested(fn):
        stmt_src = _seg(src, n) or ""
        is_output = isinstance(n, ast.Return) or any(s in stmt_src for s in SINK_STMTS)
        if not is_output:
            continue
        converts = any(s in stmt_src for s in ("list(", "tuple(", "join(", "dumps(", "dump(",
                                               "print(", "write(", "format(", "f\""))
        for name, rule, tnode, human in taints:
            if not re.search(r"(?<![\w.])" + re.escape(name) + r"(?![\w.])", stmt_src):
                continue
            if re.search(r"sorted\(\s*" + re.escape(name) + r"\b", stmt_src):
                continue  # 输出前已经排过序
            if rule == "RP002" and not converts:
                continue  # 只是把 set 原样返回/传递，顺序没人依赖
            out.append(_f(path, tnode, rule, "MEDIUM",
                          "%s 赋给变量后没排序就进产物：迭代/列举顺序不由代码决定（变量 %s）"
                          % (human, name)))
    return out


HASH_SINKS = ("print", "write", "writelines", "dumps", "dump", "join", "format", "hexdigest")
# __hash__ 是进程内的哈希协议实现：值只需要在一个进程的一次运行里自洽，
# 26 万次里没有一次会跨进程比对它。所以在 __hash__ 里调用内建 hash() 不是缺陷。
HASH_PROTOCOL_FUNCS = ("__hash__",)


def _hash_into_sink(src, node, stmt):
    """hash(...) 的返回值是否真的流进产物（return 值 / 序列化/写入/拼接的实参）。

    只看一条语句：静态分析不知道变量后面去哪，所以这里刻意保守——
    拿不到「直接流进产物」的证据就不给 HIGH。
    """
    if isinstance(stmt, ast.Return) and stmt.value is not None:
        for n in ast.walk(stmt.value):
            if n is node:
                return True
    for n in ast.walk(stmt):
        if not isinstance(n, ast.Call):
            continue
        if _name(n.func).split(".")[-1] not in HASH_SINKS:
            continue
        for a in list(n.args) + [k.value for k in n.keywords]:
            for m in ast.walk(a):
                if m is node:
                    return True
    return False


def audit_file(path, stats=None):
    """返回 findings 列表。规则前缀 RP。stats 用于记「记账豁免」的条数。"""
    try:
        src = open(path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    out = []
    has_seed = ("random.seed(" in src) or ("Random(" in src) or ("default_rng(" in src)
    parent = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent[child] = node

    def enclosing_stmt(n):
        cur = n
        while cur is not None and not isinstance(cur, (ast.Assign, ast.Return, ast.Expr,
                                                      ast.If, ast.With, ast.AnnAssign,
                                                      ast.AugAssign, ast.FormattedValue)):
            cur = parent.get(cur)
        return cur or n

    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        fsrc = _seg(src, fn) or ""
        for node in ast.walk(fn):
            if not isinstance(node, ast.Call):
                continue
            nm = _name(node.func)
            stmt = enclosing_stmt(node)
            stmt_src = _seg(src, stmt) or ""

            # RP004: 内建 hash() 的结果被写进产物 —— 进程间必然不同
            if nm == "hash" and node.args:
                a0 = node.args[0]
                if isinstance(a0, ast.Constant) and isinstance(getattr(a0, "value", None), int):
                    pass  # hash(整数) == 整数，跨进程稳定
                elif getattr(fn, "name", "") in HASH_PROTOCOL_FUNCS:
                    # 记账豁免：不是「没看见」，是「看见了且判定为合法」
                    if stats is not None:
                        stats["suppressed_hash_protocol"] = stats.get("suppressed_hash_protocol", 0) + 1
                elif _hash_into_sink(src, node, stmt):
                    out.append(_f(path, node, "RP004", "HIGH",
                                  "内建 hash() 的结果直接流进产物：每个进程 PYTHONHASHSEED 不同，值就不同"))
                else:
                    out.append(_f(path, node, "RP004", "MEDIUM",
                                  "内建 hash() 只进了内存对象：进程内自洽，但一旦被落盘/跨进程比对就不可复现"))

            # RP001: 目录列举顺序没被 sorted，且结果直接进输出/返回
            if nm in ("os.listdir", "os.scandir", "glob.glob") or nm.endswith(".iterdir"):
                if "sorted(" not in stmt_src and ("return" in stmt_src or
                                                  _sink_wrapped(src, node, ("join", "list", "tuple", "print", "dumps", "write"))):
                    out.append(_f(path, node, "RP001", "MEDIUM",
                                  "%s 的顺序由文件系统给，没排序就进产物：换文件系统/换创建顺序就变" % nm))

            # RP002: set() 被转成有序序列且没排序 —— 只有 list()/tuple()/join()/print/dumps
            # 这类「把顺序固定下来」的用法才算数；直接 return set(...) 不报（集合本身就是无序的）
            if nm in ("set", "frozenset") and "sorted(" not in stmt_src:
                sinky = _sink_wrapped(src, node, ("list", "tuple", "join", "print", "dumps", "write"))
                if sinky:
                    out.append(_f(path, node, "RP002", "MEDIUM",
                                  "%s() 的迭代顺序依赖字符串哈希种子，被转成序列进产物却没 sorted" % nm))

            # RP003: 进程级随机没 seed
            if nm.endswith("random.choice") or nm.endswith("random.sample") or \
                    nm.endswith("random.shuffle") or nm == "random.random" or nm.endswith("random.uniform"):
                if not has_seed:
                    out.append(_f(path, node, "RP003", "MEDIUM",
                                  "用了进程级随机但文件内没有 seed：每次跑结果都不同"))

            # RP005: 挂钟/uuid 直接进返回值或直接打印/写入文件（线索级）
            if nm.startswith("datetime.datetime.now") or nm in ("time.time", "time.strftime",
                                                               "time.localtime", "time.gmtime",
                                                               "time.ctime", "datetime.utcnow") or \
                    nm.endswith("datetime.now") or nm.endswith("date.today") or nm.endswith("uuid4"):
                if isinstance(stmt, ast.Return) or (
                        isinstance(stmt, (ast.Assign, ast.Expr)) and
                        any(k in stmt_src for k in ("print", "dumps", "write", "str(", "format("))):
                    out.append(_f(path, node, "RP005", "LOW",
                                  "%s 的挂钟/uuid 值进入产物：两次运行无法逐字节比对" % nm))
        out.extend(taint_findings(src, fn, path))
    # 去重：同文件同规则同行只留第一条（直接调用规则和污点规则会重叠）
    seen = set()
    dedup = []
    for f in out:
        key = (f["file"], f["rule"], f["line"])
        if key in seen:
            continue
        seen.add(key)
        dedup.append(f)
    return dedup


def _f(path, node, rule, level, msg):
    return {"file": os.path.relpath(path, os.getcwd()).replace("\\", "/"),
            "line": getattr(node, "lineno", 0), "rule": rule, "level": level, "msg": msg}


def collect(targets, max_bytes=0, skipped=None):
    files = []
    for t in targets:
        if os.path.isdir(t):
            for root, dirs, names in os.walk(t):
                dirs[:] = sorted(d for d in dirs if d not in
                                 {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build"})
                for n in sorted(names):
                    if n.endswith(".py"):
                        p = os.path.join(root, n)
                        try:
                            sz = os.path.getsize(p)
                        except OSError:
                            sz = 0
                        if max_bytes and sz > max_bytes:
                            if skipped is not None:
                                skipped.append({"file": os.path.relpath(p, os.getcwd()).replace("\\", "/"),
                                                "bytes": sz})
                            continue
                        files.append(p)
        elif os.path.isfile(t) and t.endswith(".py"):
            files.append(t)
    return files


def run_audit(targets, fail_on="any", max_bytes=1000000):
    skipped = []
    files = collect(targets, max_bytes=max_bytes, skipped=skipped)
    if not files:
        print("零输入：没有找到任何 .py 文件（这不等于「干净」）", file=sys.stderr)
        return 3, {"files_scanned": 0, "findings": [], "skipped_large": skipped}
    findings = []
    stats = {}
    for f in files:
        findings.extend(audit_file(f, stats=stats))
    by_rule = {}
    for f in findings:
        by_rule.setdefault((f["rule"], f["level"]), 0)
        by_rule[(f["rule"], f["level"])] += 1
    print("扫描 %d 个文件，发现 %d 条" % (len(files), len(findings)))
    for (rule, level), n in sorted(by_rule.items()):
        print("  %-6s %-6s %d" % (rule, level, n))
    if stats.get("suppressed_hash_protocol"):
        print("  记账豁免：__hash__ 协议内的 hash() %d 处（合法的进程内哈希，不是缺陷）"
              % stats["suppressed_hash_protocol"])
    if skipped:
        print("  超大文件未扫描 %d 个（>%d 字节，记账不是「干净」）：%s"
              % (len(skipped), max_bytes, ", ".join(os.path.basename(s["file"]) for s in skipped[:3])))
    highs = sum(n for (rule, lvl), n in by_rule.items() if lvl == "HIGH")
    if fail_on == "none":
        rc = 0
    elif fail_on == "high":
        rc = 2 if highs else 0
    else:  # any
        rc = 2 if findings else 0
    print("门禁(fail-on=%s): %s  [HIGH=%d 全部=%d]"
          % (fail_on, "FAIL" if rc == 2 else "PASS", highs, len(findings)))
    return rc, {"files_scanned": len(files), "findings": findings,
                "suppressed": stats, "fail_on": fail_on, "high": highs,
                "skipped_large": skipped}


# ---------------------------------------------------------------- selftest

def selftest():
    ok = fail = 0

    def check(cond, label):
        nonlocal ok, fail
        if cond:
            ok += 1
        else:
            fail += 1
            print("FAIL: %s" % label)

    tmp = tempfile.mkdtemp(prefix="repro_selftest_")

    def w(name, body):
        p = os.path.join(tmp, name)
        open(p, "w", encoding="utf-8").write(body)
        return p

    # 1. 确定性脚本：20 次只应有一个结果
    det = w("det.py", "import json\nxs={'b','a','c'}\nprint(json.dumps({'t':sorted(xs)}))\n")
    r = probe(det, runs=8)
    check(r["distinct"] == 1, "确定性脚本应只有 1 个不同结果，实得 %d" % r["distinct"])

    # 2. 集合顺序进产物：不同 seed 必分歧（Python 3 字符串 set 顺序受 hash 影响）
    nd1 = w("nd1.py", "print('|'.join({'alpha','beta','gamma','delta','epsilon','zeta','eta','theta'}))\n")
    r = probe(nd1, runs=12)
    check(r["distinct"] > 1, "集合迭代顺序应随种子变化，实得 %d 个不同结果" % r["distinct"])

    # 3. 内建 hash() 进产物
    nd2 = w("nd2.py", "print(hash('agent-tools-report'))\n")
    r = probe(nd2, runs=10)
    check(r["distinct"] == 10, "内建 hash() 应 10/10 全不同，实得 %d" % r["distinct"])

    # 4. 固定 seed 时集合脚本也应一致（证明分歧来源就是哈希种子）
    r = probe(nd1, runs=6, fixed_seed=7)
    check(r["distinct"] == 1, "固定 PYTHONHASHSEED 后集合脚本应一致，实得 %d" % r["distinct"])

    # 5. 非零退出码要被记出来，而不是当成「不一致」
    bad = w("bad.py", "import sys\nprint('x')\nsys.exit(7)\n")
    r = probe(bad, runs=3)
    check(r["nonzero_rc_runs"] == [1, 2, 3], "非零退出码应被记录，实得 %s" % r["nonzero_rc_runs"])

    # 5b. 全轮失败时 verdict 不能判 REPRODUCIBLE（这正是我自己踩过的假绿：
    #     脚本路径没找到 -> 每轮都 rc=2 -> 空输出 sha 全同 -> 看着像「20/20 一致」）
    check(verdict(r)[0] == 4, "全轮失败应判 INVALID(4)，实得 %s" % (verdict(r),))
    missing = probe(os.path.join(tmp, "does_not_exist.py"), runs=3)
    check(verdict(missing)[0] == 4, "脚本不存在时必须判 INVALID 而不是一致")
    check(missing["distinct"] == 1 and "No such file" in (missing["first_error"] + "can't open file").replace("Errno", ""),
          "脚本不存在时应把真实错误带出来，实得 %r" % missing["first_error"][:120])
    # 5c. 部分失败 -> PARTIAL，不能把失败当成分歧
    partial = w("partial.py", "import sys,os\nif os.environ.get('PYTHONHASHSEED')=='2': sys.exit(9)\nprint('ok')\n")
    r = probe(partial, runs=4)
    check(verdict(r)[0] == 2 and len(r["nonzero_rc_runs"]) == 1,
          "部分失败应判 PARTIAL，实得 %s / %s" % (verdict(r)[0], r["nonzero_rc_runs"]))

    # 6. audit: 目录列举未排序
    f1 = w("f1.py", "import os\ndef names():\n    return os.listdir('.')\n")
    check(any(x["rule"] == "RP001" for x in audit_file(f1)), "audit 应报 RP001")

    # 7. audit: 已 sorted 的目录列举不应报
    f2 = w("f2.py", "import os\ndef names():\n    return sorted(os.listdir('.'))\n")
    check(not any(x["rule"] == "RP001" for x in audit_file(f2)), "已排序的 listdir 不该报 RP001")

    # 8. audit: 内建 hash() 进 return 报 HIGH
    f3 = w("f3.py", "def k(s):\n    return hash(s)\n")
    hits = [x for x in audit_file(f3) if x["rule"] == "RP004"]
    check(len(hits) == 1 and hits[0]["level"] == "HIGH", "hash() 应报 RP004 HIGH")

    # 9. audit: 整数常量 hash 不是问题（Python 里 hash(7)==7，跨进程稳定）
    f4 = w("f4.py", "def k():\n    return hash(7)\n")
    check(not any(x["rule"] == "RP004" for x in audit_file(f4)), "hash(整数) 不该报 RP004")

    # 9b. audit: __hash__ 协议里的内建 hash() 不是缺陷（pip 上 24/29 条 HIGH 全是这一类）
    f4b = w("f4b.py", "class T:\n    def __init__(self, v):\n        self.v = v\n"
                      "    def __hash__(self):\n        return hash(self.v)\n")
    st = {}
    check(not any(x["rule"] == "RP004" for x in audit_file(f4b, stats=st)),
          "__hash__ 里的 hash() 不该报 RP004")
    check(st.get("suppressed_hash_protocol") == 1,
          "豁免要记账（suppressed_hash_protocol=1），实得 %r" % (st,))

    # 9c. audit: hash() 只进内存对象 -> MEDIUM，不冒充 HIGH
    f4c = w("f4c.py", "def k(s):\n    v = hash(s)\n    d = {}\n    d[v] = 1\n    return d\n")
    hits = [x for x in audit_file(f4c) if x["rule"] == "RP004"]
    check(len(hits) == 1 and hits[0]["level"] == "MEDIUM",
          "hash 只进内存对象应为 MEDIUM，实得 %s" % [(h["rule"], h["level"]) for h in hits])

    # 9d. audit: hash() 作为序列化参数/打印参数 -> HIGH（真的会落盘）
    f4d = w("f4d.py", "import json\ndef k(s):\n    return json.dumps({'fp': hash(s)})\n")
    hits = [x for x in audit_file(f4d) if x["rule"] == "RP004"]
    check(len(hits) == 1 and hits[0]["level"] == "HIGH",
          "hash 进 json.dumps 应为 HIGH，实得 %s" % [(h["rule"], h["level"]) for h in hits])

    # 10. audit: random 无 seed 报 MEDIUM；有 seed 不报
    f5 = w("f5.py", "import random\ndef pick(xs):\n    return random.choice(xs)\n")
    check(any(x["rule"] == "RP003" for x in audit_file(f5)), "random 无 seed 应报 RP003")
    f6 = w("f6.py", "import random\nrandom.seed(1)\ndef pick(xs):\n    return random.choice(xs)\n")
    check(not any(x["rule"] == "RP003" for x in audit_file(f6)), "有 seed 不该报 RP003")

    # 11. audit: 挂钟进产物报 RP005 LOW
    f7 = w("f7.py", "import time\ndef stamp():\n    return str(time.time())\n")
    check(any(x["rule"] == "RP005" for x in audit_file(f7)), "time.time 进产物应报 RP005")

    # 12. 零输入 -> 退出码 3 且 files_scanned=0
    empty = os.path.join(tmp, "empty_dir")
    os.makedirs(empty, exist_ok=True)
    rc, rep = run_audit([empty])
    check(rc == 3 and rep["files_scanned"] == 0, "零输入应返回 3 且 files_scanned=0，实得 %s/%s" % (rc, rep["files_scanned"]))

    # 12b. 门禁阈值：只在 MEDIUM 的语料上 fail-on=high 应放行，fail-on=any 应拦下
    gdir = os.path.join(tmp, "gate_dir")
    os.makedirs(gdir, exist_ok=True)
    open(os.path.join(gdir, "m.py"), "w", encoding="utf-8").write(
        "def k(s):\n    v = hash(s)\n    return {'n': v}\n")
    rc_high, rep_h = run_audit([gdir], fail_on="high")
    rc_any, _ = run_audit([gdir], fail_on="any")
    rc_none, _ = run_audit([gdir], fail_on="none")
    check(rep_h["high"] == 0 and rc_high == 0, "只有 MEDIUM 时 fail-on=high 应放行，实得 rc=%s high=%s" % (rc_high, rep_h["high"]))
    check(rc_any == 2, "只有 MEDIUM 时 fail-on=any 应拦下，实得 rc=%s" % rc_any)
    check(rc_none == 0, "fail-on=none 应只报告不拦，实得 rc=%s" % rc_none)

    # 12c. 超大文件必须被「记账跳过」，不能既不算扫描也不算干净
    big_dir = os.path.join(tmp, "big_dir")
    os.makedirs(big_dir, exist_ok=True)
    open(os.path.join(big_dir, "small.py"), "w", encoding="utf-8").write("x = 1\n")
    open(os.path.join(big_dir, "huge.py"), "w", encoding="utf-8").write("# pad\n" * 5000)
    rc_big, rep_big = run_audit([big_dir], fail_on="high", max_bytes=1000)
    check(rep_big["files_scanned"] == 1 and len(rep_big["skipped_large"]) == 1,
          "超大文件应被记账跳过（扫 1 跳 1），实得 scan=%s skip=%s"
          % (rep_big["files_scanned"], len(rep_big["skipped_large"])))
    rc_all, rep_all = run_audit([big_dir], fail_on="high", max_bytes=0)
    check(rep_all["files_scanned"] == 2 and not rep_all["skipped_large"],
          "--max-bytes 0 应不设上限，实得 scan=%s skip=%s"
          % (rep_all["files_scanned"], len(rep_all["skipped_large"])))

    # 13. first_divergence 边界
    check(first_divergence(b"abc", b"abc") == -1, "相同内容分歧位应为 -1")
    check(first_divergence(b"abc", b"abd") == 2, "第三个字节分歧应为 2")
    check(first_divergence(b"ab", b"abc") == 2, "前缀相同应返回较短长度")

    # 14. 语法错误的文件不能让 audit 崩
    f8 = w("f8.py", "def broken(:\n")
    check(audit_file(f8) == [], "语法错误文件应返回空而不是抛异常")

    # 15. probe 结果自洽：distinct 不超过 runs，records 长度等于 runs
    r = probe(det, runs=5)
    check(r["distinct"] <= r["runs"] == len(r["records"]), "probe 计数自洽")

    # 16. 金标样本：仓库自带的阳性/阴性样本必须给出固定结论（改规则后回归用）
    smp = os.path.join(HERE, "samples")
    pos = os.path.join(smp, "unguarded_pipeline.py")
    neg = os.path.join(smp, "deterministic_pipeline.py")
    if os.path.isfile(pos) and os.path.isfile(neg):
        rules_pos = {f["rule"] for f in audit_file(pos)}
        rules_neg = {f["rule"] for f in audit_file(neg)}
        check(rules_pos == {"RP001", "RP002", "RP003", "RP004", "RP005"},
              "阳性样本应命中五条规则，实得 %s" % sorted(rules_pos))
        check(rules_neg == set(), "阴性样本应为 0 条，实得 %s" % sorted(rules_neg))
        rp = probe(pos, runs=10)
        rn = probe(neg, runs=10)
        check(rp["distinct"] > 1, "阳性样本应不可复现，实得 %d/10" % rp["distinct"])
        check(rn["distinct"] == 1, "阴性样本应可复现，实得 %d/10" % rn["distinct"])
    else:
        check(False, "缺少金标样本 samples/unguarded_pipeline.py 或 deterministic_pipeline.py")

    print("selftest: %d passed, %d failed" % (ok, fail))
    return 0 if fail == 0 else 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("script")
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--fixed-seed", type=int, default=None)
    p.add_argument("--text", action="store_true")
    a = sub.add_parser("ablate")
    a.add_argument("script")
    a.add_argument("--runs", type=int, default=20)
    au = sub.add_parser("audit")
    au.add_argument("targets", nargs="*")
    au.add_argument("--json", default=None)
    au.add_argument("--fail-on", choices=("high", "any", "none"), default="any",
                    help="门禁阈值：high=只在 HIGH 上失败（成熟库用这个）；any=任何发现都失败；none=只报告")
    au.add_argument("--max-bytes", type=int, default=1000000,
                    help="单文件字节上限，超过就跳过并记账（0=不设上限）；默认 1 MB")
    sub.add_parser("selftest")
    args = ap.parse_args()

    if args.cmd == "probe":
        res = probe(args.script, runs=args.runs, fixed_seed=args.fixed_seed)
        show_probe(res, show_text=args.text)
        code, label = verdict(res)
        print("判定: %s" % label)
        return code
    if args.cmd == "ablate":
        ablate(args.script, runs=args.runs)
        return 0
    if args.cmd == "audit":
        rc, rep = run_audit(args.targets, fail_on=args.fail_on, max_bytes=args.max_bytes)
        if args.json:
            open(args.json, "w", encoding="utf-8").write(json.dumps(rep, ensure_ascii=False, indent=1))
        return rc
    if args.cmd == "selftest":
        return selftest()
    return 3


if __name__ == "__main__":
    sys.exit(main())
