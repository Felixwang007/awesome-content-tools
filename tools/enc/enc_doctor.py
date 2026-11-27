#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""enc_doctor.py — 文本编码损坏体检（零依赖，纯 stdlib）

  python enc_doctor.py scan <目录或文件> [--max-files N] [--json]
  python enc_doctor.py selftest

退出码: 0 = 无发现 / 2 = 有发现 / 3 = 零输入（没东西可查，不等于干净）

判定口径:
  * HIGH   = 已经错了的字节（非法 UTF-8 / 已烧进 U+FFFD / BOM 破坏可执行性 / 已 mojibake）
  * MEDIUM = 会咬人的可疑点（零宽字符 / 混用换行 / 编码声明与字节不符 / C0 控制字符）
  * LOW    = 跨平台比对陷阱（NFD）
  * mojibake 不能只看「往回解码能出中文」——正常中文往回解也是中文。
    必须比常用字率：mojibake 那一侧是生僻字堆，还原出来的一侧是常用字。
"""
import sys, os, re, json, unicodedata, codecs

RULES = {
    "ENC001": ("HIGH",   "文件不是合法 UTF-8（GBK/CP1252 遗留编码）"),
    "ENC002": ("HIGH",   "BOM：破坏 shebang、json.load、首行标记"),
    "ENC003": ("HIGH",   "已出现 U+FFFD —— 损坏已落盘，不可逆"),
    "ENC004": ("HIGH",   "疑似 mojibake：生僻字堆往回解码得到常用中文"),
    "ENC005": ("MEDIUM", "零宽/双向/不可见控制字符"),
    "ENC006": ("MEDIUM", "同一文件内混用换行符"),
    "ENC007": ("MEDIUM", "编码声明与实际字节不符"),
    "ENC008": ("MEDIUM", "文本含 C0 控制字符（\\t \\n \\r 之外）"),
    "ENC009": ("LOW",    "NFD 分解形式（组合附加符，跨平台字符串比对会不等）"),
}

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
BOM_LEN = {"utf-8": 3, "utf-16": 2}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz",
              ".tar", ".7z", ".exe", ".dll", ".pyd", ".so", ".woff", ".woff2", ".ttf",
              ".mp3", ".mp4", ".wav", ".onnx", ".safetensors", ".gguf", ".bin", ".pyc"}
INVISIBLE = {
    0x200B: "ZWSP", 0x200C: "ZWNJ", 0x200D: "ZWJ", 0x200E: "LRM", 0x200F: "RLM",
    0x202A: "LRE", 0x202B: "RLE", 0x202C: "PDF", 0x202D: "LRO", 0x202E: "RLO",
    0x2060: "WJ", 0x2066: "LRI", 0x2067: "RLI", 0x2068: "FSI", 0x2069: "PDI",
    0x00AD: "SHY", 0xFEFF: "BOM-in-body",
}
MAX_BYTES = 4 * 1024 * 1024
TOKEN = re.compile(r"[^ \t\r\n\f\v]{2,40}")     # 只按 ASCII 空白切；NBSP 不能切断 token

# 常用字表：本机 956 篇中文 md / 1,287,794 个汉字 的字符频率前 800（覆盖 91.70%）
COMMON_CHARS = frozenset("的一不是用文数个有标号可字时分在条成题本人写能件同出自行读对动到发结中要式全上作点后据第实了为定日只段表评三回这新必度单图明天名现方前体复内最剧量论万接与面开年说两下次口过会没选部大无类词正证工重多里格法我认或值来句者生入目型和看比测问存合查先色页进二间把模金报录线具给须理视你被取位篇原价务已容户确高主情算事提子反完每头就示节当关等规化项真直通么判场小调期信收参则热任地建得改构手景都以性区验公列加检整码否按保路需台解元例置未心命级片果代账业配集态返指家换变应流如话更平版角常长于转程清径展差核档样国并月源息网物钱失层再交计机案引率索做照但向语别传布断错制从推填产注试今什意放记搜落连技空带告功见续排招老权求还阅创令含输风修感限那议四系去尾章它知道默起白打而库步立形所持也设少处效歌端留增使约好款误利盘器包总边装因观经该才板相键播资述品何影统非执榜门己底预安超画首市站且服身析除编学准几链外低即让份败识强电种跑张质材音历描优额政支其水费特走力之义密声十导象载删投组块频秒商套登言哪适找序细状零史降互决补架爆批掉基策禁演买素仍局稿操窗称由百符术近占红然逐均深获五界拆请黄仅运争车退轮询民拿响止书管致花缺他着达脚属域环速替池扫背活封双短签快升独员根社维破翻硬半际豆荐涨消故谁东瓣笔造律截省房想专范光恢考赞亿钟像各觉受女股帖归黑山共镜微始牌美海怎备触答西移束依们追志境至突众险切城科显云易终客精冲唱满医绪承银采远周官财付离拉住战停星料围假跌卡免队倍唯纯详审盖靠侧辑极广充旧疑悬享乐框跟异骨飞曲藏露联思越爱挂览习启粉吗南顶刻略儿压稳击供插拍册克顺待普此齐跨串购简死缩六许教候校释太覆及干栏火将静绝很千末缓控眼些养距避抓偏智味念另却随华锁附男韵漏友企择仓北负足跳票若左讲八楼势遍划领贴坑晚估钩气授送卖绩某够闻销圈英余奏脸灯米宽群办幅世固净副锚混征右益印健营九古院阶望腾尺夹横岁央又讯灰铁往署助浏派透塞骤绕责赖")
CMN_TOKEN_MAX = 0.20      # mojibake 侧常用字率上限
CMN_BACK_MIN = 0.60       # 还原侧常用字率下限


def commonness(s):
    cjk = [ch for ch in s if CJK.match(ch)]
    if not cjk:
        return 0.0
    return sum(1 for ch in cjk if ch in COMMON_CHARS) / len(cjk)


def sniff_legacy(raw):
    for enc in ("gbk", "gb18030", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        n = len(CJK.findall(text))
        if n >= 3:
            return enc, n, text
    return None, 0, None


LATIN_RUN = re.compile(
    "[\u0080-\u00ff\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\u017d"
    "\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122\u0161\u203a\u0153\u017e\u0178]{2,}")
CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]{3,}")


def _try_latin_run(run):
    """UTF-8 字节被单字节读者（cp1252 / latin-1）解码的那一族。"""
    if sum(1 for ch in run if 0xC0 <= ord(ch) <= 0xFF) < 2:
        return None                       # 纯排版标点不算
    for enc in ("cp1252", "latin-1"):
        try:
            back = run.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if len(CJK.findall(back)) >= 2 and commonness(back) >= CMN_BACK_MIN and back != run:
            return "utf8->%s" % enc, back
    return None


def _try_cjk_run(run):
    """UTF-8 字节被 GBK 读者解码的那一族：生僻字堆，还原出来才是常用中文。"""
    if commonness(run) > CMN_TOKEN_MAX:
        return None
    try:
        back = run.encode("gbk").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    if len(CJK.findall(back)) >= 2 and commonness(back) >= CMN_BACK_MIN and back != run:
        return "utf8->gbk", back
    return None


def find_mojibake(text):
    """返回 [(族, 原文片段, 还原结果)]，按出现顺序。"""
    hits = []
    for m in LATIN_RUN.finditer(text):
        h = _try_latin_run(m.group(0))
        if h:
            hits.append((h[0], m.group(0), h[1]))
    for m in CJK_RUN.finditer(text):
        h = _try_cjk_run(m.group(0))
        if h:
            hits.append((h[0], m.group(0), h[1]))
    return hits


def undamage(token):
    """单 token 版：返回 (来源族, 还原结果) 或 None。"""
    hits = find_mojibake(token)
    return (hits[0][0], hits[0][2]) if hits else None


def add(findings, rule, path, line, evidence):
    findings.append({"rule": rule, "level": RULES[rule][0], "file": path,
                     "line": line, "evidence": evidence})


def check_text(text, relpath, findings):
    for i, line in enumerate(text.splitlines(), 1):
        if i > 40000:
            break
        # mojibake 优先：整块错位的行不再报零宽/控制字符这类征状，避免一个病根刷三条
        broken = find_mojibake(line)
        if broken:
            for fam, raw, fixed in broken[:3]:
                add(findings, "ENC004", relpath, i, "%s: %r -> %r" % (fam, raw[:40], fixed[:40]))
            continue
        if "\ufffd" in line:
            add(findings, "ENC003", relpath, i, "%d×U+FFFD: %s" % (line.count("\ufffd"), line.strip()[:80]))
            continue
        for ch in line:
            cp = ord(ch)
            if cp in INVISIBLE:
                add(findings, "ENC005", relpath, i, "%s U+%04X: %s" % (INVISIBLE[cp], cp, line.strip()[:70]))
                break
            if cp < 0x20 and ch not in "\t\r\f\v":
                add(findings, "ENC008", relpath, i, "U+%04X: %r" % (cp, line.strip()[:70]))
                break
    combining = re.findall(r"[\u0300-\u036f]", text)
    if combining and unicodedata.normalize("NFC", text) != text:
        add(findings, "ENC009", relpath, 0, "组合附加符 %d 个（NFD）" % len(combining))


def check_eol(text, relpath, findings):
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    kinds = [k for k, v in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if v]
    if len(kinds) > 1:
        add(findings, "ENC006", relpath, 0,
            "混用 %s (CRLF=%d LF=%d CR=%d)" % ("/".join(kinds), crlf, lf, cr))


DECL_PY = re.compile(r"^#.*coding[:=]\s*([-\w.]+)")
DECL_HTML = re.compile(rb"charset=[\"']?([-\w]+)", re.I)
DECL_XML = re.compile(rb"<\?xml[^>]*encoding=[\"']([-\w]+)", re.I)
LEGACY = ("gbk", "gb2312", "gb18030", "big5", "latin-1", "iso-8859-1", "cp1252")


def check_decl(raw, text, relpath, findings):
    cand = []
    if relpath.endswith(".py"):
        for line in text.splitlines()[:2]:
            m = DECL_PY.match(line)
            if m:
                cand.append(m.group(1))
    if relpath.endswith((".html", ".htm", ".md")):
        m = DECL_HTML.search(raw[:4096])
        if m:
            cand.append(m.group(1).decode("ascii", "replace"))
    m = DECL_XML.search(raw[:4096])
    if m:
        cand.append(m.group(1).decode("ascii", "replace"))
    for enc in cand:
        norm = enc.lower().replace("_", "-")
        if norm in ("utf-8", "utf8"):
            continue
        if norm in LEGACY:
            try:
                utf8_text = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            n = len(CJK.findall(utf8_text))
            if n >= 3:
                add(findings, "ENC007", relpath, 0, "声明 %s，实际是合法 UTF-8（%d 个汉字）" % (enc, n))
            continue
        try:
            raw.decode(norm)
        except (UnicodeDecodeError, LookupError):
            add(findings, "ENC007", relpath, 0, "声明 %s，字节按 %s 解不开" % (enc, enc))


def scan_file(path, relpath, findings):
    try:
        raw = open(path, "rb").read(MAX_BYTES)
    except OSError:
        return None
    if b"\x00" in raw[:4096] and raw[:2] not in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        return None                     # 真二进制
    bom = None
    if raw.startswith(codecs.BOM_UTF8):
        bom = "utf-8"
    elif raw[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        bom = "utf-16"
    body = raw[BOM_LEN.get(bom, 0):] if bom else raw

    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as e:
        enc, n, decoded = sniff_legacy(body)
        lineno = raw[:e.start].count(b"\n") + 1
        if enc:
            add(findings, "ENC001", relpath, lineno,
                "第 %d 字节起非法 UTF-8；按 %s 可解出 %d 个汉字" % (e.start, enc, n))
            text = decoded
        else:
            add(findings, "ENC001", relpath, lineno,
                "第 %d 字节非法 UTF-8，GBK/CP1252 也解不出汉字：%r" % (e.start, body[e.start:e.start + 24]))
            return {"bom": bom, "chars": 0}

    if bom == "utf-8":
        hint = ("破坏 shebang：解释器看到的是 \\ufeff#!，报 `No such file or directory`"
                if body.startswith(b"#!") else
                ("json.load 抛 `Unexpected UTF-8 BOM (decode using utf-8-sig)`"
                 if relpath.endswith(".json") else "多数工具会把它当正文内容"))
        add(findings, "ENC002", relpath, 1, "UTF-8 BOM + " + hint)
    elif bom == "utf-16":
        add(findings, "ENC002", relpath, 1,
            "UTF-16 BOM（PowerShell 5.1 的 `>` 重定向默认产物，UTF-8 读者第 0 字节就炸）")

    check_text(text, relpath, findings)
    check_eol(text, relpath, findings)
    check_decl(raw, text, relpath, findings)
    return {"bom": bom, "chars": len(text)}


def iter_targets(root, max_files):
    if os.path.isfile(root):
        yield root, os.path.basename(root)
        return
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in
                       (".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
                        "build", "site-packages", ".mypy_cache", ".pytest_cache")]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in BINARY_EXT:
                continue
            p = os.path.join(dirpath, fn)
            try:
                if os.path.getsize(p) > MAX_BYTES:
                    continue
            except OSError:
                continue
            yield p, os.path.relpath(p, root)
            n += 1
            if n >= max_files:
                return


def cmd_scan(root, max_files=20000, as_json=False):
    findings, files = [], 0
    for path, rel in iter_targets(root, max_files):
        files += 1
        scan_file(path, rel, findings)
    if files == 0:
        print("ERROR: 零输入——%r 下没有可检查的文本文件（这不等于干净）" % root, file=sys.stderr)
        return 3
    by_rule = {}
    for f in findings:
        by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
    if as_json:
        print(json.dumps({"root": root, "files_scanned": files, "findings": findings,
                          "by_rule": by_rule}, ensure_ascii=False, indent=2))
        return 2 if findings else 0
    print("root=%s  files_scanned=%d  findings=%d" % (root, files, len(findings)))
    print()
    print("%-7s %-6s %-5s %s" % ("rule", "level", "count", "说明"))
    print("-" * 78)
    for r in RULES:
        if r in by_rule:
            print("%-7s %-6s %-5d %s" % (r, RULES[r][0], by_rule[r], RULES[r][1]))
    if findings:
        print()
        for f in findings[:60]:
            print("%-7s %-6s %s:%s  %s" % (f["rule"], f["level"], f["file"], f["line"], f["evidence"][:110]))
        if len(findings) > 60:
            print("... 另有 %d 条（--json 取全量）" % (len(findings) - 60))
    print()
    hi = sum(1 for f in findings if f["level"] == "HIGH")
    md = sum(1 for f in findings if f["level"] == "MEDIUM")
    lo = sum(1 for f in findings if f["level"] == "LOW")
    print("HIGH=%d MEDIUM=%d LOW=%d  files_scanned=%d" % (hi, md, lo, files))
    return 2 if findings else 0


# ---------------------------------------------------------------- selftest
def _fixtures():
    return {
        "ok_utf8.md": ("# 中文标题\n正文一行，全部合法。\n".encode("utf-8"), set()),
        "ok_ascii.py": (b"#!/usr/bin/env python\nprint('hi')\n", set()),
        # 正常中文不能报成 mojibake：往回解也会出中文，只能靠常用字率挡住
        "ok_common_cn.md": ("实战指南 中文标题 数据处理\n".encode("utf-8"), set()),
        "legacy_gbk.md": ("# 中文标题\n这是 GBK 文件\n".encode("gbk"), {"ENC001"}),
        "bom_shebang.sh": (codecs.BOM_UTF8 + b"#!/bin/sh\necho hi\n", {"ENC002"}),
        "bom.json": (codecs.BOM_UTF8 + '{"t":"中文"}'.encode(), {"ENC002"}),
        "fffd.md": ("这行已经坏了：\ufffd\ufffd\ufffd 后面还好\n".encode(), {"ENC003"}),
        "mojibake_cp1252.md": (("标题：" + "中文标题".encode("utf-8").decode("cp1252") + "\n").encode(), {"ENC004"}),
        "mojibake_gbk.md": (("标题：" + "实战指南".encode("utf-8").decode("gbk") + "\n").encode(), {"ENC004"}),
        "mojibake_gbk_lossy.md": (("标题：" + "中文标题".encode("utf-8").decode("gbk", "replace") + "\n").encode(), {"ENC003"}),
        "zwsp.md": ("正常\u200b文本\n".encode(), {"ENC005"}),
        "mixed_eol.md": (b"a\r\nb\nc\r\n", {"ENC006"}),
        "decl_lie.py": ("# -*- coding: gbk -*-\n# 中文注释，实际是 UTF-8\n".encode("utf-8"), {"ENC007"}),
        "ctl.md": (b"bad\x07char\n", {"ENC008"}),
        "nfd.md": ("cafe\u0301 分解形式\n".encode(), {"ENC009"}),
    }


# 期望命中集合：显式列出，不靠「跑出来是什么就记什么」
EXPECT = {
    "ok_utf8.md": set(), "ok_ascii.py": set(), "ok_common_cn.md": set(),
    "legacy_gbk.md": {"ENC001"}, "bom_shebang.sh": {"ENC002"}, "bom.json": {"ENC002"},
    "fffd.md": {"ENC003"}, "mojibake_cp1252.md": {"ENC004"}, "mojibake_gbk.md": {"ENC004"},
    "mojibake_gbk_lossy.md": {"ENC003"}, "zwsp.md": {"ENC005"}, "mixed_eol.md": {"ENC006"},
    "decl_lie.py": {"ENC007"}, "ctl.md": {"ENC008"}, "nfd.md": {"ENC009"},
}


def cmd_selftest():
    import tempfile, shutil, io, contextlib
    d = tempfile.mkdtemp(prefix="encdoc_")
    passed = failed = 0

    def t(cond, label, detail=""):
        nonlocal passed, failed
        if cond:
            passed += 1
            print("  PASS %s" % label)
        else:
            failed += 1
            print("  FAIL %s  %s" % (label, detail))

    def quiet_scan(root):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            return cmd_scan(root)

    try:
        fx = _fixtures()
        for name, (data, _) in fx.items():
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)

        for name in fx:
            f = []
            scan_file(os.path.join(d, name), name, f)
            gotset = {x["rule"] for x in f}
            t(gotset == EXPECT[name], "fixture %-22s => %s" % (name, sorted(gotset) or "clean"),
              "expected %s" % sorted(EXPECT[name]))

        cp_bad = "中文标题".encode("utf-8").decode("cp1252")
        gbk_bad = "实战指南".encode("utf-8").decode("gbk")
        t(undamage(cp_bad)[1] == "中文标题", "undamage(%r) -> 中文标题" % cp_bad, str(undamage(cp_bad)))
        t(undamage(gbk_bad)[1] == "实战指南", "undamage(%r) -> 实战指南" % gbk_bad, str(undamage(gbk_bad)))
        t(undamage("中文标题") is None, "正常中文不判 mojibake")
        t(undamage("实战指南") is None, "常用字正常文本不判 mojibake")
        t(undamage("café") is None, "拉丁文本不判 mojibake", str(undamage("café")))
        t(undamage("これは日本語のテキスト") is None, "日文不判 mojibake")

        lossy = "中文标题".encode("utf-8").decode("gbk", "replace")
        t("\ufffd" in lossy and undamage(lossy) is None, "有损 gbk mojibake 不还原（已不可逆）")

        t(quiet_scan(d) == 2, "scan(脏目录) => 2")
        empty = tempfile.mkdtemp(prefix="encdoc_e_")
        t(quiet_scan(empty) == 3, "scan(空目录) => 3（零输入不是干净）")
        shutil.rmtree(empty, ignore_errors=True)
        clean = tempfile.mkdtemp(prefix="encdoc_c_")
        with open(os.path.join(clean, "a.md"), "w", encoding="utf-8") as fh:
            fh.write("# 中文标题\n一切正常。\n")
        t(quiet_scan(clean) == 0, "scan(干净树) => 0")
        shutil.rmtree(clean, ignore_errors=True)
        t(scan_file(os.path.join(d, "legacy_gbk.md"), "legacy_gbk.md", []) is not None,
          "GBK 文件被解析而不是当二进制跳过")
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print()
    print("selftest: %d passed, %d failed" % (passed, failed))
    return 0 if failed == 0 else 1


def main(argv):
    if len(argv) >= 2 and argv[1] == "selftest":
        return cmd_selftest()
    if len(argv) >= 3 and argv[1] == "scan":
        mx, as_json = 20000, "--json" in argv
        if "--max-files" in argv:
            mx = int(argv[argv.index("--max-files") + 1])
        return cmd_scan(argv[2], mx, as_json)
    print(__doc__)
    return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
