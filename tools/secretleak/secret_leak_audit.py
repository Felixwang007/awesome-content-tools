#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""secret_leak_audit.py — 凭据泄漏审计：值扫描 / 拷贝计数 / 边界核验。

零依赖（纯标准库）。四种用法：

  scan     按规则扫目录或文件，报「哪条规则、哪一行、什么形态」（输出永远打码）
  copies   给一份 .env，数出同一把钥匙在本机还有多少份明文拷贝、分布在哪个目录
  boundary 核验这些拷贝有没有越过「提交/打包」边界（git 历史 blob + 工作区 + zip/tar 成员）
  selftest 内置夹具，正例/反例混合，退出码即结论

退出码：0 干净 / 2 有发现 / 3 前置条件不满足 / 4 零输入（没东西可扫不等于干净）/ 5 自检失败

设计取舍（写进文章的判据）：
  - 只认「值形态 + 上下文」，不认「变量名」。名字叫 password 但值是 ${ENV} 的不算，
    名字叫 x 但值是 40 位高熵十六进制的要看上下文（hash？digest？commit？）。
  - 所有输出默认打码：永不把匹配到的值原样写回终端、日志或报告。
  - 零输入单独一个退出码：目录为空/文件为 0 字节时返回 4，绝不返回 0。
"""
import argparse
import fnmatch
import json
import math
import os
import re
import subprocess
import sys
import zipfile

MAX_BYTES = 8 * 1024 * 1024
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}

# ---------------------------------------------------------------- 规则表
# name, severity, regex, 说明
RULES = [
    # 前缀类必须落在 token 边界上：早期版本没有 (?<![A-Za-z0-9_])，
    # 于是 "asterisk-license-exception" 里的 sk-l…、".../disk-usage..." 里的 sk-u…
    # 都被当成 API key（真实语料上 5 个 SL001 命中里有 3 个是这个词内误报）。
    ("SL001", "HIGH",
     re.compile(r"(?<![A-Za-z0-9_])(?:sk-ant-[A-Za-z0-9_\-]{20,}|sk-[A-Za-z0-9_\-]{20,}|"
                r"ghp_[A-Za-z0-9]{30,}|gho_[A-Za-z0-9]{30,}|ghu_[A-Za-z0-9]{30,}|"
                r"ghs_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
                r"xox[bpar]-[A-Za-z0-9\-]{10,}|AKIA[0-9A-Z]{16}|"
                r"AIza[0-9A-Za-z_\-]{35}|hf_[A-Za-z0-9]{30,})"),
     "带厂商前缀的长期凭据（sk-/ghp_/AKIA/AIza/xox/hf_）"),
    ("SL002", "HIGH",
     re.compile(r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
     "JWT（三段 base64url，前两段以 eyJ 开头）"),
    ("SL003", "HIGH",
     re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"),
     "私钥 PEM 块（PUBLIC KEY / CERTIFICATE 不算）"),
    ("SL004", "HIGH",
     re.compile(r"\b[a-z][a-z0-9+.\-]{1,20}://[^/\s:@]{1,64}:([^/\s@]{6,})@[A-Za-z0-9.\-]+"),
     "URL 内嵌口令 scheme://user:pass@host"),
    ("SL005", "MEDIUM",
     # 捕获类里排除 ( [ {：`token = cls._process_token(tdef[1])`、`token = token[:-1]`
     # 这类「赋给它的是一个表达式」会被当成字面量。实测 CPython 标准库 1,429 个 .py
     # 的 3 条 MEDIUM 里有 2 条正是这两种形态（见文章「改前/改后」两行读数）。
     re.compile(r"(?i)\b(pass(?:word|wd)?|pwd|secret|token|api[_\-]?key|apikey|"
                r"access[_\-]?key|private[_\-]?key|client[_\-]?secret|app[_\-]?secret)"
                r"\b\s*[:=]\s*([\"']?)([^\s\"',;)}\](\[{]{8,})"),
     "敏感名字被赋了一个字面量值"),
    ("SL006", "HIGH",
     re.compile(r"(?i)(?:^|;|\s)(?:password|pwd)\s*=\s*([^;\s\"']{6,})"),
     "连接串里的 password=..."),
]

# 高熵长串（SL007）用代码判定，因为要算熵 + 看上下文
BLOB_RE = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")
# 只看值「紧邻前 24 字符」里的哈希提示词：早期版本在整行里搜 blob/tree/commit，
# 结果 `blob = 'Zx9Q…'` 这种变量名叫 blob 的真凭据被静默豁免（自检抓到的假阴性）。
HASH_CONTEXT = re.compile(
    r"(?i)(?:(?:sha1|sha256|sha384|sha512|md5|blake2b?|blake3|digest|checksum|integrity|"
    r"etag|fingerprint|signature|hash)\s*[:=]\s*[\w\-]*|commit\s+)[\"']?\s*$")
# 变量的名字在说「我存的是样子，不是值」（PEM 头常量、正则、模板、示例）
DOC_VAR = re.compile(
    r"(?i)[A-Za-z_]*(?:START|END|HEADER|FOOTER|PREFIX|SUFFIX|MARKER|BANNER|TEMPLATE|PATTERN|"
    r"REGEX|PLACEHOLDER|EXAMPLE|SAMPLE|DOCTEST|README)\w*\s*=\s*(?:b|r|f)?[\"']?$")
URL_ONLY = re.compile(r"(?i)^[a-z][a-z0-9+.\-]*://[^/\s@]+(?:/|$)")
UUID_RE = re.compile(r"(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
CALL_TAIL = ("(", ",", ")", "[")
PLACEHOLDER = re.compile(
    r"(?i)^(?:x{3,}|\*{3,}|\.{3,}|-{3,}|changeme|change_me|placeholder|example|dummy|"
    r"sample|your[_\-]?\w*|redacted|todo|none|null|nil|true|false|undefined|"
    r"test(?:ing)?|123456\d*|<[^>]*>|\$\{[^}]*\}|\$[A-Z_]+|%\([^)]*\)s|\{\{.*\}\}|"
    r"\.\.\.|password|passwd|secret|token|user(?:name)?|foo|bar|baz|"
    r"no[\-_]?key[\-_]?\w*|not[\-_]?required|any(?:thing)?|whatever)$")
ENV_REF = re.compile(r"(?i)^(?:\$\{|%\(|os\.environ|getenv|process\.env|env\[)")


def _literal_shaped(v):
    """未加引号的值要像「字面量」才算：带大写+数字，或带数字+符号。

    真实语料上这条拦住的是 `self.token = next(self)`、`api_key = runtime_key`
    这类把变量/调用赋给敏感名的情况（stdlib 上 SL005 命中 231 → 个位数）。
    """
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", v):
        return False
    has_up = re.search(r"[A-Z]", v) is not None
    has_dig = re.search(r"[0-9]", v) is not None
    has_sym = re.search(r"[+/=_\-]", v) is not None
    if has_up and has_dig:
        return True
    if has_dig and has_sym:
        return True
    return False


def shannon(s):
    if not s:
        return 0.0
    counts = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum((c / n) * math.log(c / n, 2) for c in counts.values())


def mask(value):
    """4+…+2，永不输出完整值。"""
    if value is None:
        return ""
    if len(value) <= 8:
        return value[0] + "*" * (len(value) - 1)
    return value[:4] + "…" + value[-2:] + f" (len={len(value)})"


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def context_kind(text, start, end):
    """判「这个字符串是被谁写的」：机器手里的值，还是人写的描述。

    凭据形态的字符串有两个来源：被赋值的值（要立刻处理），和文档/自检/常量里的
    样子（注释、>>> 示例、PEM 头常量）。两者字符串完全一样，区别只在上下文。
    实测 CPython 标准库 1,429 个 .py 上 HIGH = 0（2026-11-09）：命中的 HIGH 全部
    落在 value 上下文里，注释/示例/常量里的同类字符串不进 HIGH 桶。
    """
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    line = text[ls:le if le != -1 else len(text)]
    before = line[:max(0, start - ls)]
    if before.lstrip().startswith("#"):
        return "comment"
    if ">>>" in before or before.lstrip().startswith("..."):
        return "doctest"
    if DOC_VAR.search(before):
        return "header-const"
    return "value"


def is_exempt(value, after=None):
    v = value.strip().strip("\"'")
    if not v:
        return True
    if ENV_REF.match(v):
        return True
    if PLACEHOLDER.match(v):
        return True
    # 全部同一字符（xxxx、aaaa、0000）
    if len(set(v)) <= 2:
        return True
    # UUID 不是凭据（真实语料里满屏都是，早期版本把它报成高熵凭据）
    if UUID_RE.match(v):
        return True
    # 函数调用/属性访问不是字面量：getpass.getpass(...)、os.getenv(...)
    if after is not None and after in CALL_TAIL:
        return True
    if re.fullmatch(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+", v):
        return True
    return False


def scan_text(text, path="", entropy=False):
    raw = []
    for rid, sev, rx, desc in RULES:
        for m in rx.finditer(text):
            val = m.group(0)
            # SL004/SL005/SL006 只关心捕获组（口令本体）
            if rid in ("SL004", "SL005", "SL006") and m.groups():
                val = m.group(m.lastindex)
            after = text[m.end()] if m.end() < len(text) else ""
            if rid == "SL005":
                quoted = bool(m.group(2))
                val = m.group(3)
                if not quoted and not _literal_shaped(val):
                    continue      # self.token = next(self) / api_key = runtime_key：表达式不是字面量
            if rid == "SL005" and after == "(":
                continue          # password = getpass(...) 是调用不是字面量
            if rid == "SL006" and not _conn_context(text, m.start()):
                continue          # 裸 "Password: " 提示文案不是连接串
            if is_exempt(val, after):
                continue
            raw.append((m.start(), m.end(), {
                "rule": rid, "severity": sev, "path": path,
                "line": line_of(text, m.start()),
                "context": context_kind(text, m.start(), m.end()),
                "match": mask(val), "entropy": round(shannon(val), 2),
                "desc": desc, "snippet": mask_snippet(text, m.start(), m.end(), val),
            }))
    # SL007 高熵长串（默认关闭：见 --entropy）
    for m in (BLOB_RE.finditer(text) if entropy else ()):
        val = m.group(0)
        if len(val) < 32 or is_exempt(val):
            continue
        # 凭据的形态是「大小写+数字混排」；纯小写连字符（_get_subactions）是标识符。
        # 这一条把真实代码库上的 SL007 从 18,454 条降到个位数。
        if not (re.search(r"[A-Z]", val) and re.search(r"[a-z]", val) and re.search(r"[0-9]", val)):
            continue
        if re.fullmatch(r"[0-9a-fA-F]+", val) and shannon(val) < 3.2:
            continue
        ent = shannon(val)
        if ent < 3.8:
            continue
        if len(set(val)) < 10:
            continue
        prev = text[m.start() - 1] if m.start() > 0 else ""
        if prev not in ("'", '"', "=", ":", "[", ",", "(", " ", ""):
            continue
        if m.end() < len(text) and text[m.end()] == "(":
            continue
        before = text[max(0, m.start() - 24):m.start()]
        if HASH_CONTEXT.search(before):
            continue
        raw.append((m.start(), m.end(), {
            "rule": "SL007", "severity": "MEDIUM", "path": path,
            "line": line_of(text, m.start()),
            "context": context_kind(text, m.start(), m.end()),
            "match": mask(val), "entropy": round(ent, 2),
            "desc": "高熵长串且上下文不像哈希", "snippet": mask_snippet(text, m.start(), m.end(), val),
        }))
    findings = _dedupe_spans(raw)
    findings.sort(key=lambda f: (f["path"], f["line"], f["rule"]))
    return findings


def _conn_context(text, pos):
    """Password=xxx 只有出现在连接串里才算：同一行有 ; 分隔或 Server=/Data Source=/Host=。"""
    ls = text.rfind("\n", 0, pos) + 1
    le = text.find("\n", pos)
    line = text[ls:le if le != -1 else len(text)]
    return (";" in line) or re.search(r"(?i)(server|data source|host|addr)\s*=", line) is not None


def _dedupe_spans(raw):
    """同一处被多条规则命中时只留一条，严重度优先、规则号次优先。

    不做去重的话同一把钥匙会以 SL001/SL005/SL007 三种名义各记一次，
    命中数虚高 2-3 倍（本工具第一版就是这样）。
    """
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    raw.sort(key=lambda t: (order.get(t[2]["severity"], 9), t[2]["rule"]))
    kept = []
    for s, e, f in raw:
        overlap = False
        for s2, e2, _ in kept:
            if s < e2 and s2 < e:
                overlap = True
                break
        if not overlap:
            kept.append((s, e, f))
    return [f for _, _, f in kept]


def mask_snippet(text, start, end, val):
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    if le == -1:
        le = min(len(text), end + 40)
    raw = text[ls:le].strip()
    return raw.replace(val, mask(val))[:180]


def iter_files(root, exts=None):
    if os.path.isfile(root):
        yield root
        return
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            p = os.path.join(dp, fn)
            if exts and not any(fn.lower().endswith(e) for e in exts):
                continue
            yield p


def load_ignore(path):
    pats = []
    if path and os.path.exists(path):
        for line in open(path, encoding='utf-8', errors='replace'):
            s = line.strip()
            if s and not s.startswith('#'):
                pats.append(s.replace('\\', '/'))
    return pats


def is_ignored(p, pats):
    if not pats:
        return False
    q = p.replace('\\', '/')
    base = q.rsplit('/', 1)[-1]
    for pat in pats:
        if fnmatch.fnmatch(q, pat) or fnmatch.fnmatch(base, pat) or fnmatch.fnmatch(q, '*' + pat):
            return True
        if pat in q:
            return True
    return False


def cmd_scan(args):
    roots = args.root or []
    exts = [e.lower() if e.startswith(".") else "." + e.lower() for e in args.ext] if args.ext else None
    ig_path = args.ignore or (".secretleakignore" if os.path.exists(".secretleakignore") else None)
    ignores = load_ignore(ig_path)
    findings, scanned, nbytes, skipped = [], 0, 0, 0
    for root in roots:
        for p in iter_files(root, exts):
            if is_ignored(p, ignores):
                skipped += 1
                continue
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            if sz == 0 or sz > MAX_BYTES:
                continue
            try:
                data = open(p, "rb").read()
            except OSError:
                continue
            scanned += 1
            nbytes += sz
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("utf-8", "replace")
            findings.extend(scan_text(text, p, entropy=args.entropy))
    if scanned == 0:
        print(json.dumps({"error": "zero_input", "files_scanned": 0}, ensure_ascii=False))
        return 4
    high = [f for f in findings if f["severity"] == "HIGH"]
    if args.json:
        print(json.dumps({"files_scanned": scanned, "bytes": nbytes,
                          "files_ignored": skipped, "findings": findings},
                         ensure_ascii=False, indent=1))
    else:
        high_value = [f for f in high if f["context"] == "value"]
        by_ctx = {}
        for f in findings:
            by_ctx[f["context"]] = by_ctx.get(f["context"], 0) + 1
        print(f"files_scanned={scanned} bytes={nbytes} ignored={skipped} "
              f"findings={len(findings)} high={len(high)} high_in_value={len(high_value)}")
        print("  contexts: " + "  ".join(f"{k}={v}" for k, v in sorted(by_ctx.items())))
        by_rule = {}
        for f in findings:
            by_rule[f["rule"]] = by_rule.get(f["rule"], 0) + 1
        for rid in sorted(by_rule):
            print(f"  {rid}: {by_rule[rid]}")
        for f in findings[:args.show]:
            print(f"  [{f['severity']:6s}] {f['rule']} {f['path']}:{f['line']} "
                  f"ctx={f['context']} ent={f['entropy']} {f['match']}")
            print(f"           {f['snippet'][:150]}")
    return 2 if findings else 0


# ---------------------------------------------------------------- 值模式
KEY_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def load_vault(path):
    """读 dotenv，返回 [(name, value)]，只保留看起来像凭据的值。"""
    out = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            m = KEY_LINE.match(line)
            if not m:
                continue
            name, val = m.group(1), m.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            if len(val) < 16:
                continue
            if not re.search(r"[A-Za-z]", val) or not re.search(r"[0-9]", val):
                continue          # 纯字母/纯数字的（地区、策略名）不算凭据
            if URL_ONLY.match(val) and "@" not in val:
                continue          # base_url / 端点不是秘密：实测它一个人贡献了 31 份拷贝里的 14 份
            out.append((name, val))
    return out


def cmd_copies(args):
    vault = load_vault(args.vault)
    if not vault:
        print(json.dumps({"error": "vault_empty"}, ensure_ascii=False))
        return 4
    values = {v: n for n, v in vault}
    pat = re.compile(b"|".join(re.escape(v.encode()) for _, v in vault))
    hits = {n: [] for n, _ in vault}
    scanned = nbytes = 0
    for root in args.root:
        for p in iter_files(root):
            try:
                sz = os.path.getsize(p)
            except OSError:
                continue
            if sz == 0 or sz > MAX_BYTES:
                continue
            try:
                data = open(p, "rb").read()
            except OSError:
                continue
            scanned += 1
            nbytes += sz
            if pat.search(data):
                for m in set(pat.findall(data)):
                    hits[values[m.decode()]].append(p)
    if scanned == 0:
        print(json.dumps({"error": "zero_input", "files_scanned": 0}, ensure_ascii=False))
        return 4
    present = {k: v for k, v in hits.items() if v}
    total = sum(len(v) for v in present.values())
    print(f"roots={len(args.root)} vault={len(vault)} keys  files_scanned={scanned}  bytes={nbytes}  "
          f"keys_with_copies={len(present)}  total_copies={total}")
    for name, ps in sorted(present.items(), key=lambda kv: -len(kv[1])):
        dirs = {}
        for p in ps:
            dirs[os.path.dirname(p)] = dirs.get(os.path.dirname(p), 0) + 1
        top = sorted(dirs.items(), key=lambda kv: -kv[1])[:3]
        print(f"  {name:28s} copies={len(ps):4d}  " +
              "  ".join(f"{d}(×{c})" for d, c in top))
    if args.verbose:
        for name, ps in sorted(present.items()):
            for p in ps[:args.show]:
                print(f"    {name}: {p}")
    print("absent: " + (", ".join(k for k in hits if not hits[k]) or "(none)"))
    return 2 if present else 0


def _parse_batch_frames(payload):
    """解析 `git cat-file --batch` 的流：返回 [(sha, body_bytes)]。

    帧格式: b"<sha> <type> <size>\\n<body>\\n"；对象不存在时是 b"<sha> missing\\n"（只有两段）。
    必须按字节切：历史里含图片等 binary blob，按文本解码会在中途 UnicodeDecodeError
    （实测 13.9MB 的 --batch 输出在第 1,196,266 字节处崩，stdout 直接变 None）。
    """
    out = []
    pos = 0
    n = len(payload)
    while pos < n:
        nl = payload.find(b"\n", pos)
        if nl == -1:
            break
        header = payload[pos:nl].split()
        if len(header) < 3:
            pos = nl + 1                      # missing / ambiguous：跳过这一帧
            continue
        try:
            size = int(header[2])
        except ValueError:
            break
        body = payload[nl + 1:nl + 1 + size]
        out.append((header[0].decode(), body))
        pos = nl + 1 + size + 1               # body 之后紧跟一个换行
    return out


def read_history_blobs(repo, shas):
    """一条 --batch 管道读完所有 blob。

    早期实现是每个 blob fork 一次 `git cat-file -p`：本机实测 26.8~28.8 ms/blob，
    8,528 个 blob 的仓库要跑 ~230 秒；同样一批对象走 --batch 只要 0.07~0.11 秒
    （98x / 161x，见 tools/secretleak/bench_history_io.py）。
    """
    if not shas:
        return []
    res = subprocess.run(["git", "cat-file", "--batch"], cwd=repo,
                         input=("\n".join(shas)).encode(),
                         capture_output=True, timeout=600)
    return _parse_batch_frames(res.stdout)


def cmd_boundary(args):
    """核验 vault 里的值有没有越过提交/打包边界。"""
    vault = load_vault(args.vault)
    if not vault:
        print(json.dumps({"error": "vault_empty"}, ensure_ascii=False))
        return 4
    results = {"tracked": [], "history": [], "archives": []}
    checked = {"tracked": 0, "history": 0, "archives": 0}

    # 1) 工作区被 git 跟踪的文件
    if args.repo and os.path.isdir(os.path.join(args.repo, ".git")):
        try:
            out = subprocess.run(["git", "ls-files"], cwd=args.repo,
                                 capture_output=True, text=True, timeout=120)
            files = [f for f in out.stdout.splitlines() if f]
            for rel in files:
                p = os.path.join(args.repo, rel)
                try:
                    data = open(p, "rb").read()
                except OSError:
                    continue
                checked["tracked"] += 1
                for name, val in vault:
                    if val.encode() in data:
                        results["tracked"].append({"key": name, "path": rel})
            # 2) git 全历史 blob
            objs = subprocess.run(["git", "rev-list", "--objects", "--all"], cwd=args.repo,
                                  capture_output=True, text=True, timeout=300).stdout.splitlines()
            shas = [ln.split()[0] for ln in objs if ln]
            if shas:
                batch = subprocess.run(["git", "cat-file", "--batch-check"], cwd=args.repo,
                                       input="\n".join(shas), capture_output=True, text=True,
                                       timeout=300).stdout.splitlines()
                blobs = [ln.split()[0] for ln in batch
                         if len(ln.split()) >= 3 and ln.split()[1] == "blob"]
                # 一次管道读完，而不是每个 blob fork 一次（26.8ms/blob → 0.07s/批）
                for sha, data in read_history_blobs(args.repo, blobs):
                    checked["history"] += 1
                    for name, val in vault:
                        if val.encode() in data:
                            results["history"].append({"key": name, "blob": sha})
        except (subprocess.SubprocessError, OSError) as exc:
            print(json.dumps({"error": "git_failed", "detail": str(exc)}, ensure_ascii=False))
            return 3

    # 3) 归档成员（zip）
    for adir in args.archives or []:
        for p in iter_files(adir, [".zip"]):
            try:
                zf = zipfile.ZipFile(p)
            except (zipfile.BadZipFile, OSError):
                continue
            for info in zf.infolist():
                if info.file_size == 0 or info.file_size > MAX_BYTES:
                    continue
                try:
                    data = zf.read(info)
                except (RuntimeError, zipfile.BadZipFile):
                    continue
                checked["archives"] += 1
                for name, val in vault:
                    if val.encode() in data:
                        results["archives"].append({"key": name,
                                                    "archive": os.path.basename(p),
                                                    "member": info.filename})

    # 零输入不能算干净：--repo 指到非 git 目录、--archives 下没有 zip 时，
    # 三个计数器全是 0 却会打印 crossed_boundary=0 并 exit 0（假绿）。
    # 实测 tt_track / agensi-skills 两个非 git 目录都是 checked=0 + exit 0。
    if sum(checked.values()) == 0:
        print(json.dumps({"error": "zero_input", "checked": checked,
                          "detail": "给的 --repo/--archives 里没有可查对象（非 git 目录？没有 zip？）"},
                         ensure_ascii=False))
        return 4
    leaked = sum(len(v) for v in results.values())
    print(f"checked: tracked={checked['tracked']} history_blobs={checked['history']} "
          f"archive_members={checked['archives']}")
    print(f"crossed_boundary={leaked}")
    for bucket, items in results.items():
        for it in items[:args.show]:
            print(f"  LEAK[{bucket}] {it}")
    if args.json:
        print(json.dumps({"checked": checked, "results": results}, ensure_ascii=False, indent=1))
    return 2 if leaked else 0


# ---------------------------------------------------------------- 自检
SELFTEST_CASES = [
    # (文本, 期望命中的规则集合) —— 命中集按「同一处只留一条」口径断言
    ('key = "sk-1QaPB9jbNbeE7daG5QsJ9gcSt5t5BTwD0kq0hy2wKwSYNT"', {"SL001"}),
    ("token: ghp_0123456789abcdefghijklmnopqrstuvwxyz", {"SL001"}),
    # 注意：这个 mock 刻意用拼接，不写字面量——GitHub 的 push protection 会把
    # 「假 key」判成真 AWS Access Key，直接拦掉整次 git push（实测 2026-11-23）
    ("aws = " + "AKIA" + "IOSFODNN7EXAMPLX", {"SL001"}),
    ("jwt = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
     {"SL002"}),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----", {"SL003"}),
    ("url = postgres://admin:hunter2hunter2@db.internal:5432/app", {"SL004"}),
    ('password = "Tr0ub4dor&3xyz"', {"SL005"}),
    ("Server=db;Database=x;User Id=sa;Password=S3cretPassw0rd;", {"SL006"}),
    ("blob = 'Zx9Qm2Lp7Vt4Rc8Wn6Kd3Hb1Fj5Gs0YaTq2Um4Iv'", {"SL007"}),
    # 反例：全部不应命中
    ("commit 3f786850e387550fdab836ed7e6dc881de23001b\nAuthor: x", set()),
    ("integrity: sha512-z4PhNX7vuL3xVChQ1m2AB9Yg5AULVxXcg/SpIdNs6c5H0NE8XYXysP+DGNKHfuwvY7kxvUdBeoGlODJ6+SfaPg==",
     set()),
    ("digest = SHA256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", set()),
    ('password = "${DB_PASSWORD}"', set()),
    ('api_key = os.environ["THINKAI_API_KEY"]', set()),
    ('token = "xxxxxxxxxxxxxxxxxxxx"', set()),
    ('secret = "changeme"', set()),
    ("-----BEGIN PUBLIC KEY-----\nMIIBIjAN\n-----END PUBLIC KEY-----", set()),
    ("uuid = 3f2504e0-4f89-11d3-9a0c-0305e82c3301", set()),
    ("https://example.com/path/to/thing?page=2", set()),
    ('password = getpass.getpass("Password: ")', set()),
    # 回归：变量名叫 blob 的高熵真凭据曾被哈希上下文豁免（假阴性）
    ("blob_sha = 'Qm9vZXJpbmcgYWdlbnQgdG9vbHMgc2VjcmV0'", {"SL007"}),
]


def cmd_selftest(_args):
    failures = []
    for text, expect in SELFTEST_CASES:
        # SL007 类用例需要显式开启熵规则；其余用例按默认（关闭）口径断言
        want_entropy = "SL007" in expect
        got = {f["rule"] for f in scan_text(text, entropy=want_entropy)}
        if got != expect:
            failures.append({"text": text[:60], "expect": sorted(expect), "got": sorted(got)})
    # 回归：默认口径下高熵规则不参与（否则真实代码库上会被标识符刷屏）
    default_findings = scan_text("blob = 'Zx9Qm2Lp7Vt4Rc8Wn6Kd3Hb1Fj5Gs0YaTq2Um4Iv'")
    checks = [
        ("entropy_rule_off_by_default", default_findings == []),
        ("entropy_zero", abs(shannon("") - 0.0) < 1e-9),
        ("entropy_uniform_hex", 3.9 < shannon("0123456789abcdef") <= 4.0),
        ("mask_hides_value", "sk-1234567890abcdef" not in mask("sk-1234567890abcdef")),
        ("exempt_env_ref", is_exempt("${FOO}")),
        ("exempt_placeholder", is_exempt("changeme")),
        ("exempt_uuid", is_exempt("3f2504e0-4f89-11d3-9a0c-0305e82c3301")),
        ("exempt_dotted_call", is_exempt("getpass.getpass")),
        ("not_exempt_realish", not is_exempt("Tr0ub4dor3xyz")),
        ("dedupe_one_span_one_finding",
         [f["rule"] for f in scan_text(
             'api_key = "sk-abcdefghijklmnopqrstuvwxyz0123456789"')] == ["SL001"]),
    ]
    # 回归：重复 --root 曾静默只保留最后一个（覆盖范围 157,665 → 317 文件仍 exit 0）
    _parsed = build_parser().parse_args(
        ["copies", "--vault", "x", "--root", "A", "--root", "B", "--root", "C"])
    checks.append(("repeatable_root_flag", _parsed.root == ["A", "B", "C"]))
    # 上下文分类：同一个字符串，写在注释/示例/常量里 vs 被赋给一个值，处置优先级不同
    ctx_cases = [
        ("# 旧文件里写着 -----BEGIN RSA PRIVATE KEY----- 就别外传了", "comment"),
        ('>>> mask_secret("sk-abcdefghijklmnopqrstuvwxyz0123456789")', "doctest"),
        ('_SK_START = b"-----BEGIN OPENSSH PRIVATE KEY-----"', "header-const"),
        ('app_secret = "a1b2c3d4e5f6a7b8c9d0e1f2"', "value"),
    ]
    for _text, _want in ctx_cases:
        checks.append((f"context_{_want}",
                       [f["context"] for f in scan_text(_text)] == [_want]))
    # git cat-file --batch 帧解析：含 binary body、含 missing 帧、末尾不带换行
    _frames = _parse_batch_frames(
        b"aaa111 blob 14\nhello\n\x89PNG\r\n\x1a\n\n"
        b"bbb222 missing\n"
        b"ccc333 blob 5\nabcde")
    checks.append(("batch_frames_count", len(_frames) == 2))
    checks.append(("batch_frames_binary_safe", _frames[0][1] == b"hello\n\x89PNG\r\n\x1a\n"))
    checks.append(("batch_frames_tail_no_newline", _frames[1][1] == b"abcde"))
    checks.append(("batch_frames_missing_skipped",
                   [s for s, _ in _frames] == ["aaa111", "ccc333"]))
    for name, ok in checks:
        if not ok:
            failures.append({"check": name, "expect": "true", "got": "false"})
    total = len(SELFTEST_CASES) + len(checks)
    if failures:
        print(f"SELFTEST FAILED {total - len(failures)}/{total}")
        for f in failures:
            print("  ", json.dumps(f, ensure_ascii=False))
        return 5
    print(f"SELFTEST OK {total}/{total} "
          f"({len(SELFTEST_CASES)} rule cases, {len(checks)} invariants)")
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="凭据泄漏审计（scan/copies/boundary/selftest）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # 位置参数 root 天然可多给；--root 用 action="extend"：
    # 实测 `nargs="+"` + 重复传参时 argparse 只保留最后一个（--root A --root B --root C → ['C']），
    # 于是「扫了三个目录」静默变成「扫了一个」，files_scanned 从 157,665 掉到 317 也不报错。
    p = sub.add_parser("scan"); p.add_argument("root", nargs="*")
    p.add_argument("--ext", nargs="*"); p.add_argument("--json", action="store_true")
    p.add_argument("--entropy", action="store_true",
                   help="启用 SL007 通用高熵规则（默认关闭：2026-11-09 实测，打开后 CPython 标准库 "
                        "1,429 个 .py 从 1 条涨到 17 条，全是 base64 常量与标识符，真凭据 0 条）")
    p.add_argument("--ignore", help="豁免清单文件（默认读当前目录 .secretleakignore）")
    p.add_argument("--show", type=int, default=20)
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("copies")
    p.add_argument("--vault", required=True)
    p.add_argument("--root", action="extend", nargs="+", required=True)
    p.add_argument("--verbose", action="store_true"); p.add_argument("--show", type=int, default=10)
    p.set_defaults(func=cmd_copies)

    p = sub.add_parser("boundary")
    p.add_argument("--vault", required=True); p.add_argument("--repo")
    p.add_argument("--archives", nargs="*"); p.add_argument("--json", action="store_true")
    p.add_argument("--show", type=int, default=20)
    p.set_defaults(func=cmd_boundary)

    p = sub.add_parser("selftest"); p.set_defaults(func=cmd_selftest)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
