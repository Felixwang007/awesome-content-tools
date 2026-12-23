#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""redos_probe.py — 正则表达式灾难性回溯（ReDoS）的实测与静态体检（纯标准库）。

用法:
    python redos_probe.py bench                  # 九组模式 × 长度的耗时表（子进程隔离，不会卡死）
    python redos_probe.py probe "<pattern>"      # 单条模式：按长度测增长倍率，判 linear/poly/exponential
    python redos_probe.py scan <path> [--json f] # 扫 .py 里 re.* 的模式字面量，结构判定 REDOS001/002/003
    python redos_probe.py engines                # re / regex / 原子组 / 占有量词 对照
    python redos_probe.py selftest               # 自检：判定规则 + 探针可复算，退出码 0=全过
    python redos_probe.py all                    # bench + engines + scan(本文件所在仓库)

退出码: 0 正常 / 1 selftest 失败 / 2 未知子命令或参数错 / 3 零输入（没扫到任何文件）。
"""
import ast
import json
import os
import re
import subprocess
import sys
import time

try:  # Python 3.11+ 的内部解析器；3.14 只剩 re._parser
    from re import _parser as sp
except ImportError:  # pragma: no cover
    import sre_parse as sp  # type: ignore

MAXREP = sp.MAXREPEAT
_HEX = os.path.dirname(os.path.abspath(__file__))

# ----------------------------------------------------------- 子进程隔离测量

_CHILD = r'''
import re, sys, time, json
pat, n, ch, kind = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
s = {"a": lambda: "a" * n + "!", "num": lambda: "1" * n + "!",
     "email": lambda: "a" * n + "@" + "a" * n + ".com!",
     "comma": lambda: "a," * n + "!"}[kind]()
rx = re.compile(pat)
t = time.perf_counter()
try:
    r = rx.match(s)
    d = time.perf_counter() - t
    print(json.dumps({"ms": d * 1000, "match": bool(r)}))
except Exception as e:
    print(json.dumps({"ms": (time.perf_counter() - t) * 1000, "err": type(e).__name__}))
'''


def run_isolated(pat, n, kind="a", timeout=4.0):
    """在子进程里跑一次 match，超时就杀掉。返回 ms 或 None(超时)。"""
    t0 = time.perf_counter()
    try:
        p = subprocess.run([sys.executable, "-c", _CHILD, pat, str(n), "x", kind],
                           capture_output=True, text=True, timeout=timeout)
        out = p.stdout.strip().splitlines()
        if not out:
            return None
        ms = json.loads(out[-1])["ms"]
        return ms
    except subprocess.TimeoutExpired:
        return None


BENCH = [
    # (名字, 模式, 输入种类, 长度序列)
    ("nested (a+)+$", r"^(a+)+$", "a", [14, 16, 18, 20, 22, 24]),
    ("nested (a*)*b", r"^(a*)*b", "a", [14, 16, 18, 20, 22, 24]),
    ("nested (a+)+b", r"^(a+)+b$", "a", [14, 16, 18, 20, 22, 24]),
    ("alternation (a|aa)+$", r"^(a|aa)+$", "a", [14, 16, 18, 20, 22, 24]),
    ("sibling (a+a+)+$", r"^(a+a+)+$", "a", [14, 18, 22, 24]),
    ("word (\\w+\\s?)*$", r"^(\w+\s?)*$", "a", [14, 16, 18, 20, 22, 24]),
    ("comma (.*,)*x$", r"^(.*,)*x$", "comma", [8, 10, 12, 14, 16]),
    ("email-ish validator", r"^([a-zA-Z0-9])(([\-.]|[_]+)?([a-zA-Z0-9]+))*(@){1}[a-z0-9]+[.]{1}(([a-z]{2,3})|([a-z]{2,3}\.[a-z]{2,3}))$", "email", [20, 22, 24, 26]),
    ("possessive (a++)+b", r"^(a++)+b$", "a", [18, 20, 22, 24]),
    ("atomic (?>a+)+b", r"^(?>a+)+b$", "a", [18, 20, 22, 24]),
    ("linear a+$ (对照)", r"^a+$", "a", [14, 16, 18, 20, 22, 24]),
    ("bounded IP (对照)", r"^(\d{1,3}\.){3}\d{1,3}$", "num", [14, 20, 26]),
    ("nested-but-disjoint (a+b)+ (对照)", r"^(a+b)+$", "a", [14, 18, 22, 24]),
    ("bounded inner (a{1,2})+ (对照)", r"^(a{1,2})+$", "a", [14, 18, 22, 24]),
    ("comma-delim ([^,]+,\\s*)* (对照)", r"^([^,]+,\s*)*$", "comma", [8, 12, 16]),
]


def bench(timeout=4.0):
    rows = []
    for name, pat, kind, ns in BENCH:
        pts = []
        for n in ns:
            ms = run_isolated(pat, n, kind, timeout=timeout)
            pts.append((n, ms))
            if ms is None:
                break
        rows.append({"name": name, "pattern": pat, "kind": kind, "points": pts})
        cells = []
        for n, ms in pts:
            cells.append(f"n={n}:" + ("TIMEOUT" if ms is None else f"{ms:.1f}ms"))
        print(f"{name:<40} " + "  ".join(cells))
    return rows


def growth_factor(pts):
    """每多 1 个字符的耗时倍率（用最后两个未超时的点）。"""
    good = [(n, ms) for n, ms in pts if ms is not None and ms > 0]
    if len(good) < 2:
        return None
    (n1, m1), (n2, m2) = good[-2], good[-1]
    if n2 == n1 or m1 <= 0:
        return None
    return (m2 / m1) ** (1.0 / (n2 - n1))


def probe(pattern, timeout=3.0):
    """对一条模式按长度逐点测量，并给出每字符倍率与推断。"""
    pts = []
    for n in (14, 16, 18, 20, 22, 24, 26, 28, 30):
        s_kind = "a"
        ms = run_isolated(pattern, n, s_kind, timeout=timeout)
        pts.append((n, ms))
        if ms is None or ms > 1500:
            break
    g = growth_factor(pts)
    if g is None:
        verdict = "UNDECIDED"
    elif g > 1.5:
        verdict = "EXPONENTIAL"
    elif g > 1.15:
        verdict = "POLYNOMIAL"
    else:
        verdict = "LINEAR"
    return {"pattern": pattern, "points": pts, "factor_per_char": g, "verdict": verdict}


# ----------------------------------------------------------- 结构判定（基于 re 的内部解析树）

_ALL_ASCII = frozenset(map(chr, range(128)))


class CS:
    """字符集近似：ASCII 成员集合 + 是否含非 ASCII。"""

    __slots__ = ("s", "other")

    def __init__(self, s=frozenset(), other=False):
        self.s = frozenset(s)
        self.other = bool(other)

    def __or__(self, o):
        return CS(self.s | o.s, self.other or o.other)

    def overlap(self, o):
        return bool(self.s & o.s) or (self.other and o.other)

    def __repr__(self):
        return f"CS({sorted(self.s)[:8]}{'...' if len(self.s) > 8 else ''},other={self.other})"


EMPTY = CS()
ANY = CS(_ALL_ASCII, True)
_W = CS(frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"), True)
_D = CS(frozenset("0123456789"), False)
_S = CS(frozenset(" \t\n\r\f\v"), True)
_UNKNOWN = CS(_ALL_ASCII, True)


def _item_cs(item):
    op, av = item
    if op is sp.LITERAL:
        c = chr(av)
        return CS({c} if ord(c) < 128 else (), ord(c) >= 128)
    if op is sp.NOT_LITERAL:
        c = chr(av)
        s = _ALL_ASCII - {c} if ord(c) < 128 else set(_ALL_ASCII)
        return CS(s, True)
    if op is sp.ANY:
        return ANY
    if op is sp.IN:
        items = list(av)
        negated = bool(items) and items[0][0] is sp.NEGATE
        if negated:
            items = items[1:]
        out = EMPTY
        for sub in items:
            sop, sav = sub
            if sop is sp.LITERAL:
                out = out | CS({chr(sav)} if sav < 128 else (), sav >= 128)
            elif sop is sp.RANGE:
                lo, hi = sav
                chars = {chr(i) for i in range(lo, min(hi, 127) + 1)} if lo < 128 else set()
                out = out | CS(chars, hi >= 128)
            elif sop is sp.CATEGORY:
                out = out | {sp.CATEGORY_WORD: _W, sp.CATEGORY_DIGIT: _D,
                             sp.CATEGORY_SPACE: _S}.get(sav, _UNKNOWN)
            else:
                out = out | _UNKNOWN
        if negated:
            out = CS(_ALL_ASCII - out.s, True)
        return out
    if op is sp.CATEGORY:
        return {sp.CATEGORY_WORD: _W, sp.CATEGORY_DIGIT: _D,
                sp.CATEGORY_SPACE: _S}.get(av, _UNKNOWN)
    return _UNKNOWN


def first_cs(seq):
    """序列能匹配的首字符集合（anchor 跳过，可空元素继续往后看）。"""
    nodes = _nodes(seq)
    out = EMPTY
    for i, (op, av) in enumerate(nodes):
        if op is sp.AT:
            continue
        if op is sp.SUBPATTERN:
            return out | first_cs(av[3])
        if op is sp.BRANCH:
            alt_out = EMPTY
            for alt in av[1]:
                alt_out = alt_out | first_cs(alt)
            return out | alt_out
        if op in (sp.MAX_REPEAT, sp.MIN_REPEAT, sp.POSSESSIVE_REPEAT):
            lo, hi, body = av
            fc = first_cs(body)
            out = out | fc
            if lo >= 1:
                return out
            continue  # min==0：可能为空，继续看后面的元素
        if op is sp.GROUPREF:
            return out | _UNKNOWN
        return out | _item_cs((op, av))
    return out


def nullable(seq):
    for op, av in seq.data if hasattr(seq, "data") else seq:
        if op is sp.AT:
            continue
        if op is sp.SUBPATTERN:
            if not nullable(av[3]):
                return False
            continue
        if op is sp.BRANCH:
            if not any(nullable(alt) for alt in av[1]):
                return False
            continue
        if op in (sp.MAX_REPEAT, sp.MIN_REPEAT, sp.POSSESSIVE_REPEAT):
            if av[0] == 0:
                continue
            return False
        return False
    return True


def _is_unbounded(op, av):
    return op in (sp.MAX_REPEAT, sp.MIN_REPEAT) and av[1] is MAXREP or (
        op in (sp.MAX_REPEAT, sp.MIN_REPEAT) and av[1] == MAXREP)


def _repeat_body(av):
    if len(av) == 3 and hasattr(av[2], "data"):
        return av[2].data
    return list(av[2])


def _nodes(seq):
    return seq.data if hasattr(seq, "data") else list(seq)


def _iter_node(op, av):
    """把 SUBPATTERN 之类拆到内部序列，返回 (真正的token序列 或 None)。"""
    if op is sp.SUBPATTERN:
        return _nodes(av[3])
    if op in (sp.MAX_REPEAT, sp.MIN_REPEAT, sp.POSSESSIVE_REPEAT):
        return _nodes(av[2])
    if op is sp.BRANCH:
        return [alt for alt in av[1]]
    return None


def _rest_after(nodes, idx):
    return _Seq(nodes[idx + 1:])


class _Seq:
    """把 token 列表包成解析树的一层，复用 first_cs / nullable。"""

    def __init__(self, data):
        self.data = list(data)


def _unwrap(nodes):
    """若这一层只是「一个分组」，就剥进去，直到露出真正的 token 序列。"""
    nodes = _nodes(nodes)
    while len(nodes) == 1 and nodes[0][0] is sp.SUBPATTERN:
        nodes = _nodes(nodes[0][1][3])
    return nodes


def _check_body(body_nodes, findings, depth):
    """body_nodes：某个「无界重复」体内部的 token 序列（已 unwrap）。"""
    body_first = first_cs(_Seq(body_nodes))
    for j, (bop, bav) in enumerate(body_nodes):
        if bop in (sp.MAX_REPEAT, sp.MIN_REPEAT) and bav[1] == MAXREP:
            inner_first = first_cs(_Seq(_unwrap(_nodes(bav[2]))))
            after = _Seq(body_nodes[j + 1:])
            hit = first_cs(after).overlap(inner_first) or (
                nullable(after) and body_first.overlap(inner_first))
            if hit:
                findings.append(("REDOS001", "nested quantifier overlap", depth))
        elif bop is sp.BRANCH:
            alts = [_unwrap(_nodes(a)) for a in bav[1]]
            after = _Seq(body_nodes[j + 1:])
            follow = first_cs(after) | body_first if nullable(after) else first_cs(after)
            nonempty = [a for a in alts if len(a) > 0]
            if len(nonempty) < len(alts):  # 有空分支 → 迭代边界可前可后
                for a in nonempty:
                    if follow.overlap(first_cs(_Seq(a))):
                        findings.append(("REDOS002", "alternation with empty branch", depth))
                        break
            else:
                sets = [first_cs(_Seq(a)) for a in nonempty]
                for x in range(len(sets)):
                    for y in range(x + 1, len(sets)):
                        if sets[x].overlap(sets[y]):
                            findings.append(("REDOS002", "alternation overlap", depth))


def _find_ambiguity(nodes, outer_unbounded, findings, depth=0):
    """在 token 序列中查找歧义构造。外层是「无界重复」时才计为指数级。"""
    nodes = _unwrap(nodes)
    for op, av in nodes:
        if op in (sp.MAX_REPEAT, sp.MIN_REPEAT, sp.POSSESSIVE_REPEAT):
            lo, hi, body = av
            unb = hi == MAXREP and op is not sp.POSSESSIVE_REPEAT
            inner_seq = _unwrap(_nodes(body))
            if unb or outer_unbounded:
                _check_body(inner_seq, findings, depth)
            _find_ambiguity(inner_seq, unb or outer_unbounded, findings, depth + 1)
        elif op is sp.SUBPATTERN:
            _find_ambiguity(av[3], outer_unbounded, findings, depth + 1)
        elif op is sp.BRANCH:
            for alt in av[1]:
                _find_ambiguity(alt, outer_unbounded, findings, depth + 1)


def analyze_pattern(pattern):
    """返回 (findings, parse_error)。findings = [(rule, why, depth)] 去重排序。"""
    import warnings
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            parsed = sp.parse(pattern, 0)
    except Exception as e:  # 语法不合法
        return [], f"{type(e).__name__}: {e}"
    findings = []
    _find_ambiguity(_nodes(parsed), False, findings, 0)
    uniq = sorted(set(findings))
    return uniq, None


# ----------------------------------------------------------- 源码扫描

RE_FUNCS = {"compile", "match", "search", "fullmatch", "findall", "finditer", "sub", "subn", "split"}


class _Collector(ast.NodeVisitor):
    def __init__(self):
        self.patterns = []  # (lineno, pattern, api)

    def visit_Call(self, node):
        f = node.func
        api = None
        if isinstance(f, ast.Attribute) and f.attr in RE_FUNCS:
            base = f.value
            if isinstance(base, ast.Name) and base.id in ("re", "regex"):
                api = f"{base.id}.{f.attr}"
            elif isinstance(base, ast.Call) and isinstance(base.func, ast.Attribute) \
                    and base.func.attr == "compile":
                api = f"{f.attr}(compiled)"
        elif isinstance(f, ast.Name) and f.id == "compile" and False:
            api = None
        if api and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str):
            self.patterns.append((node.lineno, node.args[0].value, api))
        self.generic_visit(node)


def scan_path(path, skip_tests=False):
    files = []
    if os.path.isfile(path) and path.endswith(".py"):
        files = [path]
    else:
        for root, dirs, names in os.walk(path):
            if skip_tests:
                dirs[:] = [d for d in dirs if d not in ("tests", "test", "testing")]
            for nm in names:
                if nm.endswith(".py"):
                    files.append(os.path.join(root, nm))
    n_files = len(files)
    n_parsed = 0
    n_patterns = 0
    findings = []
    for fp in files:
        try:
            src = open(fp, encoding="utf-8", errors="replace").read()
            tree = ast.parse(src)
            n_parsed += 1
            col = _Collector()
            col.visit(tree)
        except Exception:
            continue
        for lineno, pat, api in col.patterns:
            n_patterns += 1
            hits, err = analyze_pattern(pat)
            for rule, why, _ in hits:
                findings.append({"file": fp, "line": lineno, "rule": rule, "why": why,
                                 "api": api, "pattern": pat[:160]})
    return {"root": path, "files": n_files, "parsed": n_parsed,
            "patterns": n_patterns, "findings": findings}


# ----------------------------------------------------------- 引擎对照

ENGINE_CASES = ["^(a+)+$", "^(a*)*b", "^(\\w+\\s?)*$", "^(a|aa)+$", "^(\\w|\\w\\w)+$"]


def engines():
    out = []
    try:
        import regex as _regex  # type: ignore
    except Exception:
        _regex = None
    print("标准库 re vs 第三方 regex（同一输入 a*22 + '!'）：")
    for pat in ENGINE_CASES:
        s = "a" * 22 + "!"
        rx = re.compile(pat)
        t = time.perf_counter()
        re.compile(pat).match(s)
        d_re = (time.perf_counter() - t) * 1000
        row = {"pattern": pat, "re_ms": d_re}
        if _regex is not None:
            rr = _regex.compile(pat)
            t = time.perf_counter()
            try:
                rr.match(s, timeout=1.0)
                row["regex_ms"] = (time.perf_counter() - t) * 1000
            except TimeoutError:
                row["regex_ms"] = None
            t = time.perf_counter()
            try:
                _regex.match(pat, "a" * 40 + "!", timeout=0.2)
                row["regex40"] = "done"
            except TimeoutError:
                row["regex40"] = "TimeoutError@200ms"
        out.append(row)
        extra = ""
        if _regex is not None:
            extra = f" regex={row['regex_ms']:.1f}ms" if row["regex_ms"] is not None else " regex=TIMEOUT"
            extra += f" n40={row.get('regex40')}"
        print(f"  {pat:<22} re={d_re:8.1f}ms{extra}")
    # 3.11+ 语法修复项
    for pat in ["^(a++)+b$", "^(?>a+)+b$"]:
        t = time.perf_counter()
        try:
            re.compile(pat).match("a" * 40 + "!")
            ok = f"{(time.perf_counter() - t) * 1000:.2f}ms"
        except Exception as e:
            ok = f"{type(e).__name__}"
        print(f"  fix {pat:<16} 40 chars -> {ok}")
    # 超时手段可用性
    import signal
    print(f"  signal.SIGALRM 可用: {hasattr(signal, 'SIGALRM')}")
    print(f"  regex 模块: {'有' if _regex is not None else '无'}{(' ' + _regex.__version__) if _regex is not None else ''}")
    return out


# ----------------------------------------------------------- selftest

FIXTURES = [
    # (pattern, expected rules)
    (r"^(a+)+$", {"REDOS001"}),
    (r"^(a*)*b", {"REDOS001"}),
    (r"^(a+)+b$", {"REDOS001"}),
    (r"^(\w+\s?)*$", {"REDOS001"}),
    (r"^(.*,)*x$", {"REDOS001"}),
    (r"^(a+a+)+$", {"REDOS001"}),
    (r"^(\d+\.?)+$", {"REDOS001"}),
    (r"^(.*)*x", {"REDOS001"}),
    (r"^(a|aa)+$", {"REDOS002"}),
    (r"^(\w|\w\w)+$", {"REDOS002"}),
    (r"^(a|a?)+$", {"REDOS002"}),
    (r"^([^,]+,\s*)*$", {"REDOS001"}),  # 只对 "a, a, " 这类带空格的输入爆炸，规则仍判危险
    # 对照组：必须零发现
    (r"^a+$", set()),
    (r"^(ab)+$", set()),
    (r"^(\d{1,3}\.){3}\d{1,3}$", set()),
    (r"^(a+b)+$", set()),
    (r"^(a{1,2})+$", set()),
    (r"^[a-z]+@[a-z]+\.[a-z]{2,3}$", set()),
    (r"^(?:ab|cd)+$", set()),
    (r"^(ab|a)+$", set()),
    (r"^\w+$", set()),
]


def selftest():
    fails = []
    for pat, want in FIXTURES:
        hits, err = analyze_pattern(pat)
        got = {h[0] for h in hits}
        if err:
            fails.append((pat, f"parse error {err}"))
            continue
        if got != want:
            fails.append((pat, f"want {sorted(want)} got {sorted(got)} {hits}"))
    # 探针可复算：指数 vs 线性
    p1 = probe(r"^(a+)+$")
    p2 = probe(r"^a+$")
    if p1["verdict"] != "EXPONENTIAL":
        fails.append(("probe exp", str(p1)))
    if p2["verdict"] != "LINEAR":
        fails.append(("probe linear", str(p2)))
    # 隔离超时：必须按时返回 None 而不是挂住
    t = time.perf_counter()
    ms = run_isolated(r"^(a+)+$", 34, "a", timeout=1.0)
    el = time.perf_counter() - t
    if ms is not None or el > 6.0:
        fails.append(("isolation timeout", f"ms={ms} elapsed={el:.2f}"))
    # 零输入：空目录必须 files=0（由调用方判 3）
    import tempfile
    d = tempfile.mkdtemp(prefix="redos_empty_")
    r = scan_path(d)
    if r["files"] != 0:
        fails.append(("empty dir", str(r)))
    total = len(FIXTURES) + 4
    ok = len(fails) == 0
    print(f"selftest: {total - len(fails)}/{total} " + ("PASS" if ok else "FAIL"))
    for f in fails:
        print("  FAIL", f)
    return 0 if ok else 1


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "bench":
        bench()
        return 0
    if cmd == "probe":
        if len(argv) < 3:
            return 2
        r = probe(argv[2])
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0
    if cmd == "engines":
        engines()
        return 0
    if cmd == "scan":
        if len(argv) < 3:
            return 2
        skip = "--skip-tests" in argv
        r = scan_path(argv[2], skip_tests=skip)
        if r["files"] == 0:
            print(f"NO_INPUT: {argv[2]} 下没有 .py 文件")
            return 3
        by = {}
        for f in r["findings"]:
            by.setdefault(f["rule"], []).append(f)
        print(f"root={r['root']} files={r['files']} parsed={r['parsed']} patterns={r['patterns']} findings={len(r['findings'])}")
        for rule in sorted(by):
            for f in by[rule][:15]:
                print(f"  {rule} {f['file']}:{f['line']} [{f['api']}] {f['why']} :: {f['pattern']}")
            if len(by[rule]) > 15:
                print(f"  {rule} ... 共 {len(by[rule])} 条")
        if "--json" in argv:
            jp = argv[argv.index("--json") + 1]
            with open(jp, "w", encoding="utf-8") as fh:
                json.dump(r, fh, ensure_ascii=False, indent=1)
            print("json ->", jp)
        return 0
    if cmd == "selftest":
        return selftest()
    if cmd == "all":
        bench()
        print()
        engines()
        print()
        return scan_path(os.path.dirname(_HEX))["findings"] and 0
    print(f"未知子命令: {cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
