#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""num_probe — 数值判等与精度探针（纯标准库，零依赖）。

给 Agent 用：当它要回答「这两个数一样吗」「这笔账对上了吗」「price 字段是
不是同一个」，先把六个层的行为测出来，再决定用什么判据。

子命令：
  accumulate  浮点累加与求和顺序
  money       金额、四舍五入、Decimal 构造
  nan         NaN / Inf 的比较、排序与 JSON
  ids         大整数与 float 转换
  text        字符串 → 数值的隐式转换
  close       容差判等（isclose 的边界）与「先取整再比」
  all         以上全部（markdown）
  selftest    对本机行为做断言，失败退出码 5

退出码：0 正常 / 3 参数非法 / 5 selftest 失败
"""
from __future__ import annotations

import json
import math
import sys
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN

HEADER = ["场景", "读数"]


def _fmt(x):
    if isinstance(x, float):
        return repr(x)
    return str(x)


def _raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


def _try(fn):
    try:
        return fn()
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def cmd_accumulate():
    rows = []

    t10 = 0.0
    for _ in range(10):
        t10 += 0.1
    rows.append(("循环 10 次 += 0.1", _fmt(t10)))

    t1e6 = 0.0
    for _ in range(1_000_000):
        t1e6 += 0.1
    rows.append(("循环 1e6 次 += 0.1，减 100000.0", _fmt(t1e6 - 100000.0)))

    builtin = sum([0.1] * 1_000_000)
    fsum = math.fsum([0.1] * 1_000_000)
    rows.append(("内置 sum([0.1]*1e6) - 1e5", _fmt(builtin - 100000.0)))
    rows.append(("math.fsum 同一份数据 - 1e5", _fmt(fsum - 100000.0)))

    thirds = sum([1 / 3] * 1000)
    rows.append(("sum([1/3]*1000) - 1000/3", _fmt(thirds - 1000 / 3)))

    cents = sum([0.01] * 100)
    rows.append(("sum([0.01]*100)", _fmt(cents)))

    rows.append(("(1e16 + 1.0) - 1e16", _fmt((1e16 + 1.0) - 1e16)))

    rows.append(("100 / 3 * 3", _fmt(100 / 3 * 3)))

    total = 0.0
    for _ in range(10_000):
        total += 0.01
    rows.append(("累加 1e4 笔 0.01，减 100.0", _fmt(total - 100.0)))
    rows.append(("同上改成「分」为单位，减 10000", _fmt(sum([1] * 10_000) - 10_000)))
    return ("## 累加与求和顺序", HEADER, rows)


def cmd_money():
    rows = []

    rows.append(("4.35 * 100", _fmt(4.35 * 100)))
    rows.append(("int(4.35 * 100)", _fmt(int(4.35 * 100))))
    rows.append(("int(round(4.35 * 100))", _fmt(int(round(4.35 * 100)))))
    rows.append(("Decimal('4.35') * 100", _fmt(Decimal("4.35") * 100)))
    rows.append(("Decimal(4.35)（从 float 构造）", str(Decimal(4.35))))
    rows.append(("Decimal('4.35')（从字符串构造）", str(Decimal("4.35"))))

    rows.append(("1.005 * 1000", _fmt(1.005 * 1000)))
    rows.append(("round(2.675, 2)", _fmt(round(2.675, 2))))
    rows.append(("round(0.125, 2)", _fmt(round(0.125, 2))))
    rows.append(("round(2.5) / round(3.5)", f"{round(2.5)} / {round(3.5)}"))
    rows.append(("Decimal('2.665') HALF_UP / HALF_EVEN",
                 f"{Decimal('2.665').quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
                 f" / {Decimal('2.665').quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN)}"))

    rows.append(("0.1 + 0.2（float）", _fmt(0.1 + 0.2)))
    rows.append(("Decimal('0.1') + Decimal('0.2')", _fmt(Decimal("0.1") + Decimal("0.2"))))

    rows.append(('f"{4.35*100:.2f}"', f"{4.35 * 100:.2f}"))
    rows.append(('f"{0.1+0.2:.17g}"', f"{0.1 + 0.2:.17g}"))

    yuan_total = sum([19.99] * 1000)
    cent_total = sum([1999] * 1000)
    rows.append(("1000 笔 19.99 按元求和", _fmt(yuan_total)))
    rows.append(("1000 笔 1999 分求和 / 100", _fmt(cent_total / 100)))
    rows.append(("两者之差（元）", _fmt(yuan_total - cent_total / 100)))
    return ("## 金额、四舍五入与 Decimal", HEADER, rows)


def cmd_nan():
    nan = float("nan")
    inf = float("inf")
    rows = []
    rows.append(("nan == nan", str(nan == nan)))
    rows.append(("nan != nan", str(nan != nan)))
    rows.append(("x = nan; x in [x]（同一对象）", str(nan in [nan])))
    other = float("nan")
    rows.append(("nan in [另一个 nan]", str(nan in [other])))
    rows.append(("1 < nan / 1 > nan", f"{1 < nan} / {1 > nan}"))
    rows.append(("sorted([3.0, nan, 1.0, 2.0])", _fmt(sorted([3.0, nan, 1.0, 2.0]))))
    rows.append(("max([1.0, nan]) / max([nan, 1.0])",
                 f"{max([1.0, nan])} / {max([nan, 1.0])}"))
    rows.append(("json.dumps({'v': nan})", json.dumps({"v": nan})))
    rows.append(("allow_nan=False 时是否抛错",
                 "raises" if _raises(lambda: json.dumps({"v": nan}, allow_nan=False)) else "no"))
    rows.append(("json.loads('NaN')", _fmt(json.loads("NaN"))))
    rows.append(("inf - inf", _fmt(inf - inf)))
    rows.append(("0 * inf", _fmt(0.0 * inf)))
    rows.append(("sum([1.0, nan, 2.0]) / 3", _fmt(sum([1.0, nan, 2.0]) / 3)))
    return ("## NaN / Inf 的比较与序列化", HEADER, rows)


def cmd_ids():
    rows = []
    big = 2 ** 53
    rows.append(("2**53", str(big)))
    rows.append(("2**53 + 1（int）", str(big + 1)))
    rows.append(("float(2**53 + 1)", _fmt(float(big + 1))))
    rows.append(("int(float(2**53 + 1))", str(int(float(big + 1)))))
    rows.append(("2**53 + 1 == float(2**53 + 1)", str(big + 1 == float(big + 1))))
    rows.append(("float('9007199254740993')", _fmt(float("9007199254740993"))))
    rows.append(("float('1234567890123456789')", _fmt(float("1234567890123456789"))))
    payload = '{"id": 1234567890123456789}'
    rows.append(("json.loads 后 id 的类型", type(json.loads(payload)["id"]).__name__))
    rows.append(("原样 json.dumps 回去", json.dumps(json.loads(payload))))
    rows.append(("round(2.5e15 + 0.4)", _fmt(round(2.5e15 + 0.4))))
    return ("## 大整数、ID 与 float", HEADER, rows)


def cmd_text():
    rows = []
    rows.append(('"1.0" == 1.0', str("1.0" == 1.0)))
    rows.append(('int(" 42 ")', _fmt(_try(lambda: int(" 42 ")))))
    rows.append(('int("42.0")', _fmt(_try(lambda: int("42.0")))))
    rows.append(('int("1,000")', _fmt(_try(lambda: int("1,000")))))
    rows.append(('float("１２３")（全角）', _fmt(_try(lambda: float("１２３")))))
    rows.append(('float("1e3")', _fmt(_try(lambda: float("1e3")))))
    rows.append(('float("nan") 再 isnan', _fmt(_try(lambda: math.isnan(float("nan"))))))
    rows.append(('int("0x10")', _fmt(_try(lambda: int("0x10")))))
    rows.append(('"0.1" + "0.2"（字符串相加）', "0.1" + "0.2"))
    nfc = "\u00e9"
    nfd = "e\u0301"
    rows.append(("NFC 'é' == NFD 'é'", str(nfc == nfd)))
    rows.append(("len(NFC) / len(NFD)", f"{len(nfc)} / {len(nfd)}"))
    rows.append(('float("  3.0\\n")', _fmt(_try(lambda: float("  3.0\n")))))
    return ("## 字符串与数值 / 等值", HEADER, rows)


def cmd_close():
    rows = []
    rows.append(("0.1 + 0.2 == 0.3", str(0.1 + 0.2 == 0.3)))
    rows.append(("0.1 + 0.2 - 0.3", _fmt(0.1 + 0.2 - 0.3)))
    rows.append(("math.isclose(0.1+0.2, 0.3)", str(math.isclose(0.1 + 0.2, 0.3))))
    rows.append(("isclose(0.1+0.2, 0.3, rel_tol=1e-9)",
                 str(math.isclose(0.1 + 0.2, 0.3, rel_tol=1e-9))))
    rows.append(("isclose(1e20, 1e20 + 1e4)", str(math.isclose(1e20, 1e20 + 1e4))))
    rows.append(("isclose(0.0, 1e-12)", str(math.isclose(0.0, 1e-12))))
    rows.append(("isclose(0.0, 1e-12, abs_tol=1e-9)",
                 str(math.isclose(0.0, 1e-12, abs_tol=1e-9))))
    a, b = 1.2349, 1.2351
    rows.append(("round(1.2349, 3) == round(1.2351, 3)",
                 f"{round(a, 3)} / {round(b, 3)} → {round(a, 3) == round(b, 3)}"))
    rows.append(("a、b 实际之差 × 1e5 件", _fmt(round((b - a) * 100_000, 2))))
    return ("## 容差判等与「先取整再比」", HEADER, rows)


def cmd_reconcile():
    """500 笔两位小数金额的合计/含税/分摊：float 路径 vs 分/Decimal 路径。"""
    import random
    from decimal import Decimal, ROUND_HALF_UP

    random.seed(20261211)
    amounts = [round(random.uniform(0.01, 999.99), 2) for _ in range(500)]
    exact_cents = sum(int(Decimal(str(a)).quantize(Decimal("0.01")) * 100) for a in amounts)
    float_sum = sum(amounts)

    rows = []
    rows.append(("500 笔两位小数求和（float）", _fmt(float_sum)))
    rows.append(("同一份数据按「分」求和 / 100", _fmt(exact_cents / 100)))
    rows.append(("float_sum == cents / 100", str(float_sum == exact_cents / 100)))
    rows.append(("round(float_sum * 100) - 分", str(round(float_sum * 100) - exact_cents)))
    rows.append(("int(float_sum * 100) - 分", str(int(float_sum * 100) - exact_cents)))
    rows.append(("abs(float_sum - cents/100) < 0.005",
                 str(abs(float_sum - exact_cents / 100) < 0.005)))

    tax_lines = sum(round(a * 1.1, 2) for a in amounts)
    tax_total = round(float_sum * 1.1, 2)
    rows.append(("逐行加 10% 税再求和（float）", _fmt(tax_lines)))
    rows.append(("先合计再乘 1.1（float）", _fmt(tax_total)))
    rows.append(("两者之差（分）", str(round((tax_lines - tax_total) * 100))))

    dec_vals = [Decimal(str(a)) for a in amounts]
    dec_lines = sum((v * Decimal("1.1")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    for v in dec_vals)
    dec_total = (sum(dec_vals) * Decimal("1.1")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rows.append(("同上，Decimal 逐行 HALF_UP 求和", _fmt(dec_lines)))
    rows.append(("Decimal 先合计再乘 1.1", _fmt(dec_total)))
    rows.append(("Decimal 两者之差（分）", str(int((dec_lines - dec_total) * 100))))

    mismatch = 0
    for a, v in zip(amounts, dec_vals):
        if Decimal(str(round(a * 1.1, 2))) != (v * Decimal("1.1")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP):
            mismatch += 1
    rows.append(("round() 与 HALF_UP 逐行结果不一致的行数", f"{mismatch} / {len(amounts)}"))

    share = (Decimal("1000.00") / 3).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rows.append(("1000.00 三等分：每份 / 三份合计 / 残差",
                 f"{share} / {share * 3} / {Decimal('1000.00') - share * 3}"))
    return ("## 对账：合计、含税、分摊", HEADER, rows)


COMMANDS = {
    "accumulate": cmd_accumulate,
    "money": cmd_money,
    "nan": cmd_nan,
    "ids": cmd_ids,
    "text": cmd_text,
    "close": cmd_close,
    "reconcile": cmd_reconcile,
}


def render(funcs):
    out = []
    for fn in funcs:
        title, header, rows = fn()
        out.append(title)
        out.append("")
        out.append("| " + " | ".join(header) + " |")
        out.append("|" + "---|" * len(header))
        for r in rows:
            out.append("| " + " | ".join(str(c) for c in r[: len(header)]) + " |")
        out.append("")
    return "\n".join(out)


def cmd_all():
    funcs = [COMMANDS[k] for k in ("accumulate", "money", "nan", "ids", "text", "close", "reconcile")]
    print(render(funcs))
    return 0


def selftest():
    checks = []

    def check(name, cond):
        checks.append((name, bool(cond)))

    t = 0.0
    for _ in range(10):
        t += 0.1
    check("循环 10 次 += 0.1 得 0.9999999999999999", repr(t) == "0.9999999999999999")
    check("sum([0.1]*10) != 1.0", sum([0.1] * 10) != 1.0)
    check("math.fsum([0.1]*10) == 1.0", math.fsum([0.1] * 10) == 1.0)
    check("int(4.35*100) == 434（少一分）", int(4.35 * 100) == 434)
    check("round(2.675, 2) == 2.67", round(2.675, 2) == 2.67)
    check("round(0.125, 2) == 0.12（半偶）", round(0.125, 2) == 0.12)
    check("round(2.5) == 2", round(2.5) == 2)
    check("Decimal('2.665') HALF_UP=2.67 / HALF_EVEN=2.66",
          Decimal("2.665").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("2.67")
          and Decimal("2.665").quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN) == Decimal("2.66"))
    check("Decimal(4.35) 带二进制尾巴", str(Decimal(4.35)).startswith("4.349999999"))
    check("nan != nan", float("nan") != float("nan"))
    x = float("nan")
    check("同一 NaN 对象 in [x] 走 identity 为真", x in [x])
    check("JSON 默认输出非标准 NaN", "NaN" in json.dumps({"v": float("nan")}))
    check("allow_nan=False 拒绝 NaN",
          _raises(lambda: json.dumps({"v": float("nan")}, allow_nan=False)))
    check("json.loads('NaN') 被接受", math.isnan(json.loads("NaN")))
    check("2**53+1 != float(2**53+1)", (2 ** 53 + 1) != float(2 ** 53 + 1))
    check("float('9007199254740993') 被舍到 ...992.0",
          repr(float("9007199254740993")) == "9007199254740992.0")
    check('"1.0" != 1.0', ("1.0" == 1.0) is False)
    check('int("42.0") 抛 ValueError', _raises(lambda: int("42.0")))
    check('float("１２３") 被接受为 123.0', _try(lambda: float("１２３")) == 123.0)
    check("NFC/NFD 字符串不相等", "\u00e9" != "e\u0301")
    check("isclose(1e20, 1e20+1e4) 为真（相对容差吞掉绝对差）",
          math.isclose(1e20, 1e20 + 1e4))
    check("isclose(0.0, 1e-12) 为假（缺 abs_tol）", not math.isclose(0.0, 1e-12))
    check("round(1.2349,3) == round(1.2351,3) 为真",
          round(1.2349, 3) == round(1.2351, 3))

    # 对账场景的可复现性：同一 seed 两次生成必须完全一致；分口径自身必须闭合
    import random as _random
    from decimal import Decimal as _D, ROUND_HALF_UP as _HU

    def _gen():
        _random.seed(20261211)
        return [round(_random.uniform(0.01, 999.99), 2) for _ in range(500)]

    a1, a2 = _gen(), _gen()
    check("seed 20261211 两次生成完全一致", a1 == a2)
    exact = sum(int(_D(str(x)).quantize(_D("0.01")) * 100) for x in a1)
    check("500 笔 float 求和用 == 比较会判「不相等」", sum(a1) != exact / 100)
    check("同一合计按「分」口径闭合", sum(int(_D(str(x)) * 100) for x in a1) == exact)
    check("1000.00 三等份残差为 0.01",
          (_D("1000.00") / 3).quantize(_D("0.01"), rounding=_HU) * 3 == _D("999.99"))
    check("逐行加税与先合计加税在分口径下不相等",
          sum((_D(str(x)) * _D("1.1")).quantize(_D("0.01"), rounding=_HU) for x in a1)
          != (sum(_D(str(x)) for x in a1) * _D("1.1")).quantize(_D("0.01"), rounding=_HU))

    for key, fn in COMMANDS.items():
        title, header, rows = fn()
        check(f"表格 {key} 有行且列数一致",
              len(rows) > 0 and all(len(r) >= 2 for r in rows))

    failed = [n for n, ok in checks if not ok]
    for n, ok in checks:
        print(("PASS " if ok else "FAIL ") + n)
    print(f"\n{len(checks) - len(failed)}/{len(checks)} 通过")
    return 0 if not failed else 5


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 3
    cmd = argv[1]
    if cmd == "selftest":
        return selftest()
    if cmd == "all":
        return cmd_all()
    fn = COMMANDS.get(cmd)
    if not fn:
        print(f"未知子命令: {cmd}", file=sys.stderr)
        return 3
    print(render([fn]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
