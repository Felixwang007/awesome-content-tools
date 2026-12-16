#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""uni_probe.py — 字符串长度的五把尺与六个 Unicode 截断/比较现场（纯标准库）。

用法:
    python uni_probe.py all        # 跑全部章节
    python uni_probe.py rulers     # 五把尺
    python uni_probe.py trunc      # 截断
    python uni_probe.py compare    # 相等与归一化
    python uni_probe.py case       # 大小写
    python uni_probe.py sort       # 排序
    python uni_probe.py regex      # 正则与字符类
    python uni_probe.py width      # 终端列宽对齐
    python uni_probe.py json       # JSON 体积
    python uni_probe.py selftest   # 自检，退出码 0=全过

退出码: 0 正常/selftest 全过, 1 selftest 有失败, 2 未知子命令。
"""
import json
import re
import sys
import unicodedata

# ---------------------------------------------------------------- 五把尺

def n_bytes(s: str) -> int:
    return len(s.encode("utf-8"))

def n_utf16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2

def _is_regional(cp: int) -> bool:
    return 0x1F1E6 <= cp <= 0x1F1FF

def _is_skin(cp: int) -> bool:
    return 0x1F3FB <= cp <= 0x1F3FF

def n_graphemes(s: str) -> int:
    """近似字素簇计数：组合符/变体选择符/肤色修饰/ZWJ 连接/区域指示符成对。"""
    n = 0
    i = 0
    while i < len(s):
        ch = s[i]
        cp = ord(ch)
        # 区域指示符成对算一个
        if _is_regional(cp) and i + 1 < len(s) and _is_regional(ord(s[i + 1])):
            n += 1
            i += 2
            continue
        n += 1
        i += 1
        # 吸收后续的附加成分
        while i < len(s):
            cp2 = ord(s[i])
            cat = unicodedata.category(s[i])
            if cat in ("Mn", "Mc", "Me") or unicodedata.combining(s[i]) != 0:
                i += 1
                continue
            if cp2 in (0xFE0F, 0xFE0E) or _is_skin(cp2):
                i += 1
                continue
            if cp2 == 0x20E3:  # keycap 结束符
                i += 1
                continue
            if cp2 == 0x200D:  # ZWJ：连同下一个字符一起并入
                i += 1
                if i < len(s):
                    i += 1
                continue
            break
    return n

def n_cols(s: str) -> int:
    """近似终端显示列宽：W/F=2，组合/控制/格式=0，其余=1。"""
    w = 0
    for ch in s:
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me", "Cf", "Cc"):
            continue
        eaw = unicodedata.east_asian_width(ch)
        w += 2 if eaw in ("W", "F") else 1
    return w

RULERS = [
    ("abc", "abc"),
    ("中文", "中文"),
    ("café(NFC)", "caf\u00e9"),
    ("cafe\u0301(NFD)", "cafe\u0301"),
    ("𠮷(CJK扩展B)", "\U00020BB7"),
    ("👍", "\U0001F44D"),
    ("👍🏽", "\U0001F44D\U0001F3FD"),
    ("🇨🇳", "\U0001F1E8\U0001F1F3"),
    ("👨‍👩‍👧‍👦", "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466"),
    ("e+◌́+◌̣", "e\u0301\u0323"),
    ("ｱ(半角)", "\uFF71"),
    ("ア(全角)", "\u30A2"),
]

def sec_rulers():
    print("== 五把尺：同一串字，五个数 ==")
    print(f"{'样本':<18}{'bytes':>7}{'码点':>6}{'UTF16':>7}{'字素':>6}{'显示列':>8}")
    for label, s in RULERS:
        print(f"{label:<18}{n_bytes(s):>7}{len(s):>6}{n_utf16(s):>7}{n_graphemes(s):>6}{n_cols(s):>8}")
    fam = "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466"
    print()
    print("同一条规则（len）也能差这么多：")
    print(f"  家庭 emoji: len={len(fam)} / bytes={n_bytes(fam)} / UTF16={n_utf16(fam)} / 字素=1 / 列={n_cols(fam)}")
    print(f"  𠮷: len={len(chr(0x20BB7))} 但 JS/bcrypt/MySQL utf8mb4 按 UTF-16 数=2")
    nfd = "cafe\u0301"
    print(f"  cafe\\u0301: len={len(nfd)}（看起来 4 个字符，len 说 5）")

# ---------------------------------------------------------------- 截断

def sec_trunc():
    print("== 截断：按码点/按字节/按列，断在哪儿 ==")
    text = "订单已完成✅，共3件商品"
    n = 8
    print(f"原文: {text}  (len={len(text)}, bytes={n_bytes(text)}, cols={n_cols(text)})")
    a = text[:n]
    b = text.encode("utf-8")[:n]
    print(f"  按码点前 {n}: {a!r}  len={len(a)}")
    print(f"  按字节前 {n}: {b!r} -> 直接 decode: ", end="")
    try:
        b.decode("utf-8")
        print("成功")
    except UnicodeDecodeError as e:
        print(f"UnicodeDecodeError: {e.reason} (pos {e.start})")
        print(f"     errors='ignore' 得: {b.decode('utf-8', 'ignore')!r}")
    # 按显示列截
    out, w, budget = [], 0, 12
    for ch in text:
        cw = n_cols(ch)
        if w + cw > budget:
            break
        out.append(ch)
        w += cw
    print(f"  按显示列前 12 列: {''.join(out)!r} 实占 {w} 列")

    fam = "\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466"
    print()
    print("按码点切 emoji 序列:")
    for k in (1, 2, 3, 4, 7):
        piece = fam[:k]
        print(f"  fam[:{k}] -> {piece!r}  len={len(piece)} 列={n_cols(piece)} 字素={n_graphemes(piece)}")

    nfd = "cafe\u0301"
    cut4, cut5 = nfd[:4], nfd[:5]
    print()
    print(f"NFD 切成前 4 个: {cut4!r}  ← 重音被砍掉，'café' 变 'cafe'")
    print(f"NFD 切成前 5 个: {cut5!r}")

    s = "a\u00a0b"  # 不换行空格
    print()
    print(f"'a\\\\u00a0b' len={len(s)} split()={s.split()}  ← split() 默认按 Unicode 空白切，NBSP 也切")
    print(f"  split(' ')={s.split(' ')}  ← 显式空格不切")

# ---------------------------------------------------------------- 相等

def sec_compare():
    print("== 相等：长得一样，== 说不一样 ==")
    nfc = "caf\u00e9"
    nfd = "cafe\u0301"
    print(f"  NFC == NFD : {nfc == nfd}   (len {len(nfc)} vs {len(nfd)})")
    print(f"  NFC == NFD after normalize: {unicodedata.normalize('NFC', nfd) == nfc}")
    d = {nfc: 1}
    print(f"  dict 用 NFC 做键，拿 NFD 查: {d.get(nfd)}  (None = 查不到)")
    print(f"  NFD 的 NFC 形式: {unicodedata.normalize('NFC', nfd)!r}")

    print()
    print("全角/半角:")
    full = "ＡＢＣ１２３"
    half = "ABC123"
    print(f"  'ＡＢＣ１２３' == 'ABC123': {full == half}; NFKC 后: {unicodedata.normalize('NFKC', full) == half}")
    print(f"  int('１２３') = {int('１２３')}  ← 全角数字能被 int 吃掉，但 '12３'.isdigit 也是 True")
    print(f"  '²'.isdigit()={('²').isdigit()} '²'.isdecimal()={('²').isdecimal()}  int('²') -> ", end="")
    try:
        int("²")
    except ValueError as e:
        print("ValueError")
    print(f"  '٣'.isdecimal()={('٣').isdecimal()} int('٣')={int('٣')}  ← 阿拉伯-印度数字也是 decimal")

    print()
    invis = "admin\u200b"
    print(f"  'admin\\\\u200b' == 'admin': {invis == 'admin'}  len={len(invis)}  显示: {invis!r}")
    rtl = "\u202eabc"
    print(f"  RTL override 串: {rtl!r} len={len(rtl)}（终端里会把后面文字倒序显示）")

# ---------------------------------------------------------------- 大小写

def sec_case():
    print("== 大小写：.upper() 会改长度 ==")
    cases = ["ß", "ﬁ", "İ", "Σ", "ǅ", "straße"]
    for c in cases:
        print(f"  {c!r:<10} upper={c.upper()!r:<8} lower={c.lower()!r:<10} casefold={c.casefold()!r:<10} len {len(c)}->{len(c.upper())}")
    print()
    print(f"  'straße'.upper() == 'STRASSE': {'straße'.upper() == 'STRASSE'}  (len 6 -> 7)")
    print(f"  'STRASSE'.casefold() == 'straße'.casefold(): {'STRASSE'.casefold() == 'straße'.casefold()}")
    print(f"  'İ'.lower() len = {len('İ'.lower())}  ({'İ'.lower()!r}) ← 一个字母变两个码点")
    print("  教训: 大小写不敏感比较用 casefold()，且不要假设前后长度相等。")

# ---------------------------------------------------------------- 排序

def sec_sort():
    print("== 排序：默认按码点，不是拼音也不是字典序 ==")
    items = ["Z", "a", "B", "中", "阿", "é", "e", "😀", "10", "2"]
    print(f"  sorted(): {sorted(items)}")
    print(f"  期望人眼顺序: 2<10<...; 'B'<'a' 在 ASCII 里成立，但 'Z'(90) < 'a'(97)")
    print(f"  '中'(U+4E2D) < 'é'(U+00E9)? {'中' < 'é'}  ({ord('中')} vs {ord('é')})")
    print(f"  数字串排序: {sorted(['10','2','1'])}  ← 按字符串排不是按数值")
    print(f"  文件名补零后才可比: {sorted(['img10','img2'])} vs {sorted(['img010','img002'])}")

# ---------------------------------------------------------------- 正则

def sec_regex():
    print("== 正则：\\w \\b . 都按 Unicode 算 ==")
    s = "你好 world_1 混合abc"
    r_w = re.findall(r"\w+", s)
    r_ascii = re.findall(r"[A-Za-z]+", s)
    r_d = re.findall(r"\d+", "x１２3")
    r_d02 = re.findall(r"[0-9]+", "x１２3")
    r_dot = re.findall(r".", "中文")
    r_w2 = re.findall(r"\w", "\U00020BB7a")
    anchors = bool(re.match(r"^.+$", "a\nb"))
    trail_nl = bool(re.match(r"^.+$", "a\n"))
    wb = re.findall(r"\b\w+\b", "中文abc 你好")
    print(f"  re.findall(r'\\w+', {s!r}) = {r_w}")
    print(f"  re.findall(r'[A-Za-z]+', s)  = {r_ascii}  ← 只要 ASCII 就显式写范围")
    print(f"  re.findall(r'\\d+', 'x１２3') = {r_d}  ← \\d 匹配全角数字")
    print(f"  re.findall(r'[0-9]+', 'x１２3') = {r_d02}")
    print(f"  re.findall(r'.', '中文') = {r_dot}  ← 一个码点一个匹配，不是两个字")
    print(f"  re.match(r'^.+$', 'a\\nb') = {anchors}; 'a\\n' = {trail_nl}  ← $ 允许末尾那一个换行，严格用 \\Z")
    print(f"  re.findall(r'\\b\\w+\\b', '中文abc 你好') = {wb}  ← 中文也是 \\w，'中文abc' 之间没有词边界")
    print(f"  len(re.findall(r'\\w', '𠮷a')) = {len(r_w2)}  ← 𠮷 是非 BMP，正则仍算 1 个字符")

# ---------------------------------------------------------------- 列宽

def sec_width():
    print("== 终端对齐：ljust 按码点数，不按显示列 ==")
    rows = [("订单号", "A-001"), ("状态", "已完成✅"), ("备注", "暂无")]
    naive = [(a.ljust(10) + "|" + b) for a, b in rows]
    print("  ljust(10) 直接拼:")
    for r in naive:
        print("    " + r)
    print("  按显示列补齐(目标 12 列):")
    for a, b in rows:
        pad = max(0, 12 - n_cols(a))
        print("    " + a + " " * pad + "|" + b)
    print()
    print(f"  '订单号' len={len('订单号')} cols={n_cols('订单号')}  ← 3 个字符占 6 列")
    print(f"  '已完成✅' len={len('已完成✅')} cols={n_cols('已完成✅')}")
    ec = "e\u0301"
    print(f"  'e\\u0301' len={len(ec)} cols={n_cols(ec)}  ← 组合符 0 列")

# ---------------------------------------------------------------- JSON

def sec_json():
    print("== JSON：ensure_ascii 让中文翻 3 倍 ==")
    obj = {"标题": "人民日报评中美关系", "tags": ["中文", "测试"], "n": 3}
    a = json.dumps(obj, ensure_ascii=True)
    b = json.dumps(obj, ensure_ascii=False)
    print(f"  ensure_ascii=True  : {len(a)} 字节  {a[:60]}...")
    print(f"  ensure_ascii=False : {len(b)} 字节  {b[:60]}")
    print(f"  UTF-8 编码后: {len(a.encode())} vs {len(b.encode())} 字节")
    print(f"  往返相等: {json.loads(b) == obj}")
    sur = "\U0001F600"
    print(f"  非 BMP 经 json 往返: {json.loads(json.dumps(sur)) == sur}; ensure_ascii 形式={json.dumps(sur)}")

# ---------------------------------------------------------------- selftest

def selftest() -> int:
    fails = []
    def ck(name, cond):
        if not cond:
            fails.append(name)
    ck("ascii len", len("abc") == 3 and n_bytes("abc") == 3 and n_cols("abc") == 3)
    ck("cjk cols", len("中文") == 2 and n_bytes("中文") == 6 and n_cols("中文") == 4)
    ck("nfc nfd differ", "caf\u00e9" != "cafe\u0301")
    ck("nfc nfd len", len("caf\u00e9") == 4 and len("cafe\u0301") == 5)
    ck("normalize eq", unicodedata.normalize("NFC", "cafe\u0301") == "caf\u00e9")
    ck("non-bmp len", len("\U00020BB7") == 1 and n_utf16("\U00020BB7") == 2)
    ck("emoji utf16", n_utf16("\U0001F44D") == 2 and n_bytes("\U0001F44D") == 4)
    ck("skin tone grapheme", n_graphemes("\U0001F44D\U0001F3FD") == 1)
    ck("flag grapheme", n_graphemes("\U0001F1E8\U0001F1F3") == 1 and len("\U0001F1E8\U0001F1F3") == 2)
    ck("zwj family grapheme", n_graphemes("\U0001F468\u200D\U0001F469\u200D\U0001F467\u200D\U0001F466") == 1)
    ck("combining grapheme", n_graphemes("e\u0301\u0323") == 1 and n_cols("e\u0301\u0323") == 1)
    ck("halfwidth col", n_cols("\uFF71") == 1 and n_cols("\u30A2") == 2)
    try:
        "订单已完成✅".encode("utf-8")[:8].decode("utf-8")
        ck("byte cut raises", False)
    except UnicodeDecodeError:
        ck("byte cut raises", True)
    ck("nfd slice drops mark", "cafe\u0301"[:4] == "cafe")
    ck("nbsp split", "a\u00a0b".split() == ["a", "b"] and "a\u00a0b".split(" ") == ["a\u00a0b"])
    ck("sharp s upper", "ß".upper() == "SS" and len("ß".upper()) == 2)
    ck("dotted I lower", len("İ".lower()) == 2)
    ck("casefold strasse", "STRASSE".casefold() == "straße".casefold())
    ck("fullwidth int", int("１２３") == 123)
    ck("superscript not decimal", "²".isdigit() and not "²".isdecimal())
    ck("arabic decimal", "٣".isdecimal() and int("٣") == 3)
    ck("zwsp equality", "admin\u200b" != "admin" and len("admin\u200b") == 6)
    ck("nfkc fullwidth", unicodedata.normalize("NFKC", "ＡＢＣ１２３") == "ABC123")
    ck("regex w cjk", re.findall(r"\w+", "你好 a_1") == ["你好", "a_1"])
    ck("regex digit cjk", re.findall(r"\d+", "x１２3") == ["１２3"])
    ck("string sort", sorted(["10", "2", "1"]) == ["1", "10", "2"])
    ck("codepoint order", "Z" < "a" and not ("中" < "é"))
    ck("json ascii bigger", len(json.dumps({"标题": "中文"}, ensure_ascii=True)) > len(json.dumps({"标题": "中文"}, ensure_ascii=False)))
    ck("json roundtrip", json.loads(json.dumps({"a": "中"}, ensure_ascii=False)) == {"a": "中"})
    print(f"selftest: {len(fails)} failed / 29 assertions")
    for f in fails:
        print("  FAIL:", f)
    return 0 if not fails else 1

SECTIONS = {
    "rulers": sec_rulers,
    "trunc": sec_trunc,
    "compare": sec_compare,
    "case": sec_case,
    "sort": sec_sort,
    "regex": sec_regex,
    "width": sec_width,
    "json": sec_json,
}

def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "selftest":
        return selftest()
    if cmd == "all":
        for name, fn in SECTIONS.items():
            fn()
            print()
        return 0
    fn = SECTIONS.get(cmd)
    if not fn:
        print(f"unknown subcommand: {cmd}")
        return 2
    fn()
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv))
