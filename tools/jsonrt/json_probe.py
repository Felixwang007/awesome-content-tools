#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""json_probe.py — JSON 往返（dumps -> loads）到底丢了什么，哪些「合法 JSON」其实只有 Python 认。

纯标准库。子命令：

    selftest                     断言本机这一份 CPython 的 json 行为（退出码 0=全过 / 1=有失败）
    roundtrip                    12 个值过一遍 dumps->loads，看谁回来已经不是原来那个
    tokens                       Python 接受但 RFC 8259 不接受的 token 清单（NaN / Infinity / 1e400 ...）
    scan <path> [<path>...]      体检目录里的 *.json：JSN001-006
                                    JSN001 HIGH    裸 NaN / Infinity / -Infinity 字面量
                                    JSN002 HIGH    UTF-8 BOM（json.load(encoding="utf-8") 直接抛）
                                    JSN003 HIGH    解析失败（注释 / 尾随逗号 / 截断 / Extra data / 控制字符）
                                    JSN004 MEDIUM  重复 key 且两次值不同（静默取最后一个）
                                    JSN005 LOW     \\uXXXX 转义出来的非 ASCII（ensure_ascii 默认值的体积税）
                                    JSN006 HIGH    字节不是 UTF-8（GBK / UTF-16 落盘）

退出码：0 无 HIGH，2 有 HIGH，3 输入为空（没有 .json 文件），1 用法错误。
每个数字都是「本机本次」，换 CPython 版本 / 换 locale（PYTHONUTF8）都要重跑。
"""

import argparse
import io
import json
import os
import platform
import re
import shutil
import sys
import tempfile


# ---------------------------------------------------------------- 基础设施

def _v():
    return "%d.%d.%d" % sys.version_info[:3]


class _Ap(argparse.ArgumentParser):
    """用法错误统一 exit 1：argparse 默认 exit 2 会和「扫到 HIGH」同码（exit-code-doctor XCT002）。"""

    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(1, "%s: error: %s\n" % (self.prog, message))


# 一组「看着像 JSON、其实不是」的输入，逐个看 Python 认不认
_RFC_CASES = [
    ("NaN", "常量 NaN", "json.loads('NaN')"),
    ("Infinity", "常量 Infinity", "json.loads('Infinity')"),
    ("-Infinity", "常量 -Infinity", "json.loads('-Infinity')"),
    ("1e400", "语法合法、数值溢出 -> inf", "json.loads('1e400')"),
    ('{"a":1,}', "尾随逗号", "json.loads('{\"a\":1,}')"),
    ('{"a":1} // x', "注释", "json.loads('{\"a\":1} // x')"),
    ("{'a':1}", "单引号", "json.loads(\"{'a':1}\")"),
    ("01", "前导零", "json.loads('01')"),
    ('{"a":"x\ny"}', "字符串里的裸控制字符（字符串内含真实换行）", "json.loads(带换行的字符串)"),
    ('{"a":1,"a":2}', "重复 key", "json.loads('{\"a\":1,\"a\":2}')"),
    ("[1,2]", "正常数组（反例）", "json.loads('[1,2]')"),
]

# 12 个值：dumps 之后 loads 回来还是不是原来那个
_ROUNDTRIP_VALUES = [
    ("nan", float("nan")),
    ("inf", float("inf")),
    ("tuple", (1, (2, 3))),
    ("int_keys", {1: "a"}),
    ("mixed_keys", {1: "a", "1": "b"}),
    ("list", [1, 2]),
    ("neg_zero", -0.0),
    ("big_int_2^53+1", 9007199254740993),
    ("float_1.0", 1.0),
    ("none", None),
    ("surrogate", "a\ud83db"),
    ("nested", {"a": {"x": 1}}),
]


def _try(fn):
    try:
        return True, fn()
    except Exception as e:  # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, e)


# ---------------------------------------------------------------- 电池

def roundtrip_battery():
    out = []
    for name, val in _ROUNDTRIP_VALUES:
        ok1, dumped = _try(lambda v=val: json.dumps(v))
        if not ok1:
            out.append({"name": name, "dumps": dumped, "equal": None})
            continue
        ok2, back = _try(lambda d=dumped: json.loads(d))
        if not ok2:
            out.append({"name": name, "dump": dumped, "loads": back, "equal": None})
            continue
        try:
            equal = bool(back == val)
        except Exception:  # noqa: BLE001
            equal = False
        out.append({
            "name": name,
            "dump": dumped,
            "back_repr": repr(back),
            "back_type": type(back).__name__,
            "equal": equal,
        })
    return out


def tokens_battery():
    out = []
    for literal, label, expr in _RFC_CASES:
        ok, val = _try(lambda s=literal: json.loads(s))
        out.append({
            "label": label,
            "literal": literal,
            "expr": expr,
            "python_accepts": ok,
            "result": repr(val) if ok else str(val)[:90],
        })
    return out


def extra_battery():
    """几条只能靠试出来的写法级读数。"""
    r = {}
    r["sort_keys_mixed"] = _try(lambda: json.dumps({1: "a", "b": 2}, sort_keys=True))
    r["skipkeys"] = _try(lambda: json.dumps({(1, 2): "v", "ok": 1}, skipkeys=True))
    r["tuple_key"] = _try(lambda: json.dumps({(1, 2): "a"}))
    r["decimal_default_str"] = _try(
        lambda: json.dumps({"x": __import__("decimal").Decimal("1.10")}, default=str))
    circ = {}
    circ["self"] = circ
    r["circular"] = _try(lambda: json.dumps(circ))
    r["bool_int_key_collapse"] = _try(lambda: (len({1: "a", True: "b"}), {1: "a", True: "b"}))
    r["parse_float_decimal"] = _try(
        lambda: json.dumps(json.loads('{"p":1.10}', parse_float=__import__("decimal").Decimal),
                           default=str))
    r["loads_bom"] = _try(lambda: json.loads('\ufeff{"a":1}'))
    r["loads_bom_file_utf8"] = None  # 在文件层面实测（见 scan）
    r["surrogate_ensure_ascii_false"] = _try(
        lambda: json.dumps("\ud83d", ensure_ascii=False).encode("utf-8"))
    r["nested_tuple_back"] = _try(lambda: json.loads(json.dumps((1, (2, 3)))))
    r["dup_key_output"] = _try(lambda: json.dumps({1: "a", "1": "b"}))
    r["dumps_1000_cjk_ascii_bytes"] = len(json.dumps({"t": "中文测试" * 250},
                                                      ensure_ascii=True).encode("utf-8"))
    r["dumps_1000_cjk_raw_bytes"] = len(json.dumps({"t": "中文测试" * 250},
                                                    ensure_ascii=False).encode("utf-8"))
    return r


def depth_probe(limit=20000):
    """递归上限：loads / dumps 各探一次，返回 (loads 是否炸, dumps 是否炸, 错误文案)。"""
    s = "[" * limit + "1" + "]" * limit
    ok_l, err_l = _try(lambda: json.loads(s))
    obj = 1
    for _ in range(limit):
        obj = [obj]
    ok_d, err_d = _try(lambda: json.dumps(obj))
    return {"depth": limit, "loads_ok": ok_l, "loads_err": None if ok_l else err_l,
            "dumps_ok": ok_d, "dumps_err": None if ok_d else err_d}


# ---------------------------------------------------------------- 扫描

_ESC_RE = re.compile(r"\\u[0-9a-fA-F]{4}")


def _classify_error(msg):
    m = msg.split(":")[0]
    low = msg.lower()
    if "trailing comma" in low:
        return "trailing_comma"
    if "unterminated string" in low:
        return "truncated"
    if "extra data" in low:
        return "extra_data"
    if "invalid control character" in low:
        return "control_char"
    if "expecting property name" in low or "expecting value" in low:
        return "comment_or_bad_syntax"
    return "other"


def scan_bytes(raw):
    """对一份字节做全部读数，返回 findings 列表（rule, level, detail）。"""
    findings = []
    text = None
    if raw[:3] == b"\xef\xbb\xbf":
        findings.append(("JSN002", "HIGH", "UTF-8 BOM（前 3 字节 ef bb bf）"))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        findings.append(("JSN006", "HIGH", "非 UTF-8 字节：%s" % str(e)[:80]))
        for enc in ("gbk", "utf-16"):
            try:
                text = raw.decode(enc)
                findings.append(("JSN006", "HIGH", "但能用 %s 解码（落盘时用的不是 UTF-8）" % enc))
                break
            except Exception:  # noqa: BLE001
                continue
        return findings

    body = text[1:] if text.startswith("\ufeff") else text
    consts, dups = [], []

    def _pc(x):
        consts.append(x)
        return float("nan") if x == "NaN" else (float("inf") if not x.startswith("-") else float("-inf"))

    def _pairs(pairs):
        seen = {}
        for k, v in pairs:
            if k in seen and seen[k] != v:
                dups.append(k)
            seen[k] = v
        return seen

    try:
        json.loads(body, parse_constant=_pc, object_pairs_hook=_pairs)
    except json.JSONDecodeError as e:
        findings.append(("JSN003", "HIGH", "解析失败[%s]：%s" % (_classify_error(str(e)), str(e)[:100])))
        return findings
    except RecursionError as e:
        findings.append(("JSN003", "HIGH", "解析失败[too_deep]：%s" % str(e)[:80]))
        return findings

    if consts:
        findings.append(("JSN001", "HIGH", "裸常量 %s（RFC 8259 不允许，node JSON.parse 直接 SyntaxError）" % sorted(set(consts))))
    if dups:
        findings.append(("JSN004", "MEDIUM", "重复 key %s（loads 静默取最后一个）" % sorted(set(dups))[:5]))
    n_esc = len(_ESC_RE.findall(body))
    if n_esc:
        findings.append(("JSN005", "LOW", "%d 个 \\uXXXX 转义（ensure_ascii 默认值）" % n_esc))
    return findings


def collect(paths, skip_dirs, max_bytes):
    files = []
    for p in paths:
        if os.path.isfile(p):
            files.append(p)
            continue
        for dp, dn, fn in os.walk(p):
            dn[:] = [d for d in dn if d not in skip_dirs]
            for f in fn:
                if f.lower().endswith(".json"):
                    fp = os.path.join(dp, f)
                    try:
                        if 0 < os.path.getsize(fp) <= max_bytes:
                            files.append(fp)
                    except OSError:
                        pass
    return sorted(files)


def scan(paths, skip_dirs=("node_modules", ".git", "__pycache__", ".venv", "venv"),
         max_bytes=5_000_000):
    files = collect(paths, set(skip_dirs), max_bytes)
    res = [{"file": f, "findings": scan_bytes(open(f, "rb").read())} for f in files]
    flat = []
    for r in res:
        for rule, level, detail in r["findings"]:
            flat.append({"rule": rule, "level": level, "file": r["file"], "detail": detail})
    return {"files_scanned": len(files), "findings": flat, "per_file": res}


# ---------------------------------------------------------------- selftest

def _write(root, name, data):
    p = os.path.join(root, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    kw = {} if isinstance(data, bytes) else {"encoding": "utf-8"}
    with open(p, mode, **kw) as f:
        f.write(data)
    return p


def selftest(verbose=True):
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    # --- 1. 往返电池：谁回来已经不是原来那个
    rt = {r["name"]: r for r in roundtrip_battery()}
    ok("rt.nan.equal_false", rt["nan"]["equal"] is False, str(rt["nan"]))
    ok("rt.inf.equal_true", rt["inf"]["equal"] is True, str(rt["inf"]))
    ok("rt.tuple.becomes_list", rt["tuple"]["back_type"] == "list", str(rt["tuple"]))
    ok("rt.tuple.not_equal", rt["tuple"]["equal"] is False, str(rt["tuple"]))
    ok("rt.int_keys.become_str", rt["int_keys"]["equal"] is False, str(rt["int_keys"]))
    ok("rt.mixed_keys.collapse", rt["mixed_keys"]["equal"] is False, str(rt["mixed_keys"]))
    ok("rt.list.roundtrip", rt["list"]["equal"] is True, str(rt["list"]))
    ok("rt.neg_zero.roundtrip", rt["neg_zero"]["equal"] is True, str(rt["neg_zero"]))
    ok("rt.bigint.roundtrip", rt["big_int_2^53+1"]["equal"] is True, str(rt["big_int_2^53+1"]))
    ok("rt.float1.type_float", rt["float_1.0"]["back_type"] == "float", str(rt["float_1.0"]))
    ok("rt.surrogate.roundtrip", rt["surrogate"]["equal"] is True, str(rt["surrogate"]))

    # --- 2. tokens：Python 认 / RFC 不认
    tk = {t["literal"]: t for t in tokens_battery()}
    ok("tok.nan_accepted", tk["NaN"]["python_accepts"] is True)
    ok("tok.inf_accepted", tk["Infinity"]["python_accepts"] is True)
    ok("tok.1e400_is_inf", tk["1e400"]["result"] == "inf", tk["1e400"]["result"])
    ok("tok.trailing_comma_rejected", tk['{"a":1,}']["python_accepts"] is False)
    ok("tok.comment_rejected", tk['{"a":1} // x']["python_accepts"] is False)
    ok("tok.single_quote_rejected", tk["{'a':1}"]["python_accepts"] is False)
    ok("tok.leading_zero_rejected", tk["01"]["python_accepts"] is False)
    ok("tok.ctrl_rejected", tk['{"a":"x\ny"}']["python_accepts"] is False, tk['{"a":"x\ny"}']["result"])
    ok("tok.dup_last_wins", tk['{"a":1,"a":2}']["result"] == "{'a': 2}",
       tk['{"a":1,"a":2}']["result"])

    ex = extra_battery()
    ok("ex.sort_keys_mixed_raises", ex["sort_keys_mixed"][0] is False and "TypeError" in ex["sort_keys_mixed"][1],
       str(ex["sort_keys_mixed"]))
    ok("ex.skipkeys_silent_drop", ex["skipkeys"][0] and ex["skipkeys"][1] == '{"ok": 1}', str(ex["skipkeys"]))
    ok("ex.tuple_key_raises", ex["tuple_key"][0] is False)
    ok("ex.default_str_turns_number_into_string",
       ex["decimal_default_str"][0] and ex["decimal_default_str"][1] == '{"x": "1.10"}',
       str(ex["decimal_default_str"]))
    ok("ex.circular_raises", ex["circular"][0] is False and "Circular" in ex["circular"][1])
    ok("ex.bool_int_key_collapse", ex["bool_int_key_collapse"][1][0] == 1, str(ex["bool_int_key_collapse"]))
    ok("ex.parse_float_decimal_keeps_text",
       ex["parse_float_decimal"][1] == '{"p": "1.10"}', str(ex["parse_float_decimal"]))
    ok("ex.lone_surrogate_raw_crashes_encode",
       ex["surrogate_ensure_ascii_false"][0] is False,
       str(ex["surrogate_ensure_ascii_false"]))
    ok("ex.dup_key_output_has_two", ex["dup_key_output"][0] and ex["dup_key_output"][1].count('"1"') == 2,
       str(ex["dup_key_output"]))
    ok("ex.ascii_escape_doubles_bytes",
       ex["dumps_1000_cjk_ascii_bytes"] == 6009 and ex["dumps_1000_cjk_raw_bytes"] == 3009,
       "%s vs %s" % (ex["dumps_1000_cjk_ascii_bytes"], ex["dumps_1000_cjk_raw_bytes"]))

    # --- 3. 递归上限：20000 层必炸，且报的是 Stack overflow
    dp = depth_probe(20000)
    ok("depth.20000_loads_raises", dp["loads_ok"] is False and "RecursionError" in str(dp["loads_err"]),
       str(dp["loads_err"]))
    ok("depth.20000_dumps_raises", dp["dumps_ok"] is False and "RecursionError" in str(dp["dumps_err"]),
       str(dp["dumps_err"]))

    # --- 4. 夹具：六条规则各有一个该报的、一个不该报的
    root = tempfile.mkdtemp(prefix="jsonprobe_")
    try:
        _write(root, "clean/good.json", '{"a":1,"b":[1,2],"c":"中文"}')
        _write(root, "clean/empty_obj.json", "{}")
        _write(root, "bad/nan.json", '{"v": NaN}')
        _write(root, "bad/inf.json", '{"v": Infinity}')
        _write(root, "bad/bom.json", b'\xef\xbb\xbf{"a":1}')
        _write(root, "bad/comment.json", '{\n  // comment\n  "a": 1\n}')
        _write(root, "bad/trailing.json", '{"a":1,}')
        _write(root, "bad/truncated.json", '{"a":"unterminated')
        _write(root, "bad/extra.json", '{"a":1} tail')
        _write(root, "bad/ctrl.json", '{"a":"line\nbreak"}')
        _write(root, "bad/dup.json", '{"a":1,"a":2}')
        _write(root, "bad/dup_same.json", '{"a":1,"a":1}')
        _write(root, "bad/gbk.json", '{"t":"中文"}'.encode("gbk"))
        _write(root, "bad/escaped.json", '{"t":"\\u4e2d\\u6587"}')

        r = scan([root])
        got = {}
        for f in r["findings"]:
            name = os.path.relpath(f["file"], root).replace("\\", "/")
            got.setdefault(name, set()).add(f["rule"])

        ok("scan.files_scanned_gt0", r["files_scanned"] == 14, str(r["files_scanned"]))
        ok("scan.clean_zero", got.get("clean/good.json", set()) == set(), str(got.get("clean/good.json")))
        ok("scan.clean_empty_obj_zero", got.get("clean/empty_obj.json", set()) == set(),
           str(got.get("clean/empty_obj.json")))
        ok("scan.nan_JSN001", got.get("bad/nan.json") == {"JSN001"}, str(got.get("bad/nan.json")))
        ok("scan.inf_JSN001", got.get("bad/inf.json") == {"JSN001"}, str(got.get("bad/inf.json")))
        ok("scan.bom_JSN002", got.get("bad/bom.json") == {"JSN002"}, str(got.get("bad/bom.json")))
        ok("scan.comment_JSN003", "JSN003" in got.get("bad/comment.json", set()),
           str(got.get("bad/comment.json")))
        ok("scan.trailing_JSN003", "JSN003" in got.get("bad/trailing.json", set()),
           str(got.get("bad/trailing.json")))
        ok("scan.truncated_JSN003", "JSN003" in got.get("bad/truncated.json", set()))
        ok("scan.extra_JSN003", "JSN003" in got.get("bad/extra.json", set()))
        ok("scan.ctrl_JSN003", "JSN003" in got.get("bad/ctrl.json", set()))
        ok("scan.dup_JSN004", "JSN004" in got.get("bad/dup.json", set()), str(got.get("bad/dup.json")))
        ok("scan.dup_same_no_finding", got.get("bad/dup_same.json", set()) == set(),
           str(got.get("bad/dup_same.json")))
        ok("scan.gbk_JSN006", "JSN006" in got.get("bad/gbk.json", set()), str(got.get("bad/gbk.json")))
        ok("scan.escaped_JSN005", "JSN005" in got.get("bad/escaped.json", set()),
           str(got.get("bad/escaped.json")))

        # 零输入必须是独立退出码：一个 .json 都没有 -> 3（不是 0）
        empty = tempfile.mkdtemp(prefix="jsonprobe_empty_")
        try:
            re_ = scan([empty])
            ok("scan.empty_input_zero_files", re_["files_scanned"] == 0, str(re_["files_scanned"]))
        finally:
            shutil.rmtree(empty, ignore_errors=True)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    passed = sum(1 for _, c, _ in checks if c)
    total = len(checks)
    if verbose:
        for n, c, d in checks:
            if not c:
                print("FAIL", n, "->", d)
        print("selftest: %d/%d PASS" % (passed, total))
        print("python %s, platform %s, preferred_encoding %s, PYTHONUTF8=%s"
              % (_v(), platform.platform(), __import__("locale").getpreferredencoding(False),
                 os.environ.get("PYTHONUTF8")))
    return 0 if passed == total else 1


# ---------------------------------------------------------------- main

def _out(obj, path=None):
    s = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(s)
        print("wrote", path)
    return s


def main(argv=None):
    ap = _Ap(description="JSON 往返保真度与 token 合规性探测器（纯标准库）")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("selftest")
    sub.add_parser("roundtrip")
    sub.add_parser("tokens")
    p = sub.add_parser("scan")
    p.add_argument("paths", nargs="+")
    p.add_argument("--skip", default="node_modules,.git,__pycache__,.venv,venv")
    p.add_argument("--max-bytes", type=int, default=5_000_000)
    p.add_argument("--json")
    a = ap.parse_args(argv)

    if not a.cmd:
        ap.print_help()
        return 1
    if a.cmd == "selftest":
        return selftest()
    if a.cmd == "roundtrip":
        print(_out({"python": _v(), "rows": roundtrip_battery()}))
        return 0
    if a.cmd == "tokens":
        print(_out({"python": _v(), "rows": tokens_battery(), "extra": {
            k: (v if not isinstance(v, tuple) else list(v)) for k, v in extra_battery().items()}}))
        return 0
    if a.cmd == "scan":
        r = scan(a.paths, skip_dirs=tuple(x for x in a.skip.split(",") if x), max_bytes=a.max_bytes)
        if a.json:
            _out(r, a.json)
        by_rule = {}
        for f in r["findings"]:
            by_rule.setdefault(f["rule"], []).append(f)
        print("files_scanned=%d  findings=%d  HIGH=%d"
              % (r["files_scanned"], len(r["findings"]),
                 sum(1 for f in r["findings"] if f["level"] == "HIGH")))
        for rule in sorted(by_rule):
            rows = by_rule[rule]
            print("\n%s (%s) x %d" % (rule, rows[0]["level"], len(rows)))
            for f in rows[:15]:
                print("   %s" % f["file"][-95:])
                print("      %s" % f["detail"][:150])
            if len(rows) > 15:
                print("   ... 其余 %d 条见 --json" % (len(rows) - 15))
        if r["files_scanned"] == 0:
            return 3
        return 2 if any(f["level"] == "HIGH" for f in r["findings"]) else 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
