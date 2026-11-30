#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""page_audit.py — 分页抓取完整性审计（零依赖，只看轨迹，不重放请求）。

它回答一个问题：这次翻页，是不是真的把全集拿全了？
输入是抓取轨迹（JSONL，每行一次请求的返回摘要），输出是规则命中清单。

用法：
    python page_audit.py trace.jsonl [trace2.jsonl ...]
    python page_audit.py --dir traces/
    python page_audit.py --json trace.jsonl        # 机器可读
    python page_audit.py selftest                  # 自带用例自检

轨迹格式（每行一条）：
    {"page": 1, "request": {"mode": "cursor|offset", "cursor": null, "offset": 0, "limit": 100},
     "ids": [ ... ], "has_more": true, "total": 1000, "next_cursor": 100}
第一行可以是 {"_meta": true, "expected_ids": [...], "note": "..."} —— 有全集清单时才做真值比对。

退出码：0 = 无发现；2 = 有发现；3 = 没有可审计的输入（"没输入" ≠ "干净"）。
"""
import json
import os
import sys

RULES = {
    "PAG001": ("重复记录跨页出现", "HIGH"),
    "PAG002": ("整页内容重复（游标没推进/服务端回退）", "HIGH"),
    "PAG003": ("连续两次请求参数完全相同", "HIGH"),
    "PAG004": ("唯一记录数少于声明总数", "MEDIUM"),
    "PAG005": ("唯一记录数正好卡在页大小整数倍且少于 total（上限嫌疑）", "MEDIUM"),
    "PAG006": ("空页但仍声明 has_more=true", "HIGH"),
    "PAG007": ("轨迹结束时 has_more 仍为 true（提前终止）", "MEDIUM"),
    "PAG008": ("offset 与上一页实际长度不衔接（跳读）", "HIGH"),
    "PAG009": ("非末页出现短页（部分返回/被过滤）", "MEDIUM"),
    "PAG010": ("total 在翻页过程中发生变化（快照漂移）", "MEDIUM"),
    "PAG011": ("行数凑够 total 但唯一记录不足（伪装完成）", "HIGH"),
    "PAG012": ("与全集清单比对存在缺失记录", "HIGH"),
}

LEVEL_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def load_trace(path):
    meta, pages = {}, []
    with open(path, "r", encoding="utf-8-sig") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError("%s 第 %d 行不是合法 JSON：%s" % (path, lineno, e))
            if obj.get("_meta"):
                meta = obj
            else:
                pages.append(obj)
    return meta, pages


def readings(meta, pages):
    ids = []
    for p in pages:
        ids.extend(p.get("ids") or [])
    uniq = set(ids)
    totals = [p.get("total") for p in pages if isinstance(p.get("total"), int)]
    return {
        "requests": len(pages),
        "rows_seen": len(ids),
        "unique": len(uniq),
        "duplicated": len(ids) - len(uniq),
        "total_declared": (max(totals) if totals else None),
        "limit": (pages[0].get("request", {}).get("limit") if pages else None),
        "mode": (pages[0].get("request", {}).get("mode") if pages else None),
        "has_more_end": (pages[-1].get("has_more") if pages else None),
    }


def audit(meta, pages):
    f = []
    r = readings(meta, pages)
    if not pages:
        return f, r

    # PAG001 跨页重复
    seen, dups = {}, []
    for p in pages:
        for i in p.get("ids") or []:
            if i in seen:
                dups.append(i)
            else:
                seen[i] = p.get("page")
    if dups:
        f.append(("PAG001", "重复记录 %d 条（唯一 %d / 共取 %d 行），例：%s"
                  % (len(dups), r["unique"], r["rows_seen"], dups[:5])))

    # PAG002 整页重复
    sig, repeated = {}, []
    for p in pages:
        key = tuple(p.get("ids") or [])
        if not key:
            continue
        if key in sig:
            repeated.append((sig[key], p.get("page")))
        else:
            sig[key] = p.get("page")
    if repeated:
        f.append(("PAG002", "第 %s 页与前面某页 id 序列逐位相同（共 %d 处）"
                  % (repeated[0][1], len(repeated))))

    # PAG003 连续同参数
    same = 0
    for prev, cur in zip(pages, pages[1:]):
        if json.dumps(prev.get("request"), sort_keys=True) == json.dumps(cur.get("request"), sort_keys=True):
            same += 1
    if same:
        f.append(("PAG003", "%d 处连续请求参数完全相同（游标/offset 未推进）" % same))

    # PAG004 唯一 < total
    if r["total_declared"] is not None and r["unique"] < r["total_declared"]:
        gap = r["total_declared"] - r["unique"]
        f.append(("PAG004", "唯一记录 %d < 声明总数 %d（差 %d，%.1f%%）"
                  % (r["unique"], r["total_declared"], gap,
                     100.0 * gap / r["total_declared"] if r["total_declared"] else 0.0)))

    # PAG005 卡在整数倍上限
    lim = r["limit"]
    if (lim and r["total_declared"] and r["unique"] < r["total_declared"]
            and r["unique"] % lim == 0 and r["unique"] >= 2 * lim
            and r["has_more_end"] is False):
        f.append(("PAG005", "唯一数 %d 正好是页大小 %d 的整数倍且 has_more=false，"
                            "但 total 报 %d —— 服务端上限/静默截断特征"
                  % (r["unique"], lim, r["total_declared"])))

    # PAG006 空页 + has_more
    for p in pages:
        if not (p.get("ids") or []) and p.get("has_more") is True:
            f.append(("PAG006", "第 %s 页返回 0 条却 has_more=true" % p.get("page")))
            break

    # PAG007 未闭合
    if pages[-1].get("has_more") is True:
        f.append(("PAG007", "最后一页（第 %s 页）has_more 仍为 true，轨迹提前结束"
                  % pages[-1].get("page")))

    # PAG008 offset 不衔接
    if r["mode"] == "offset":
        expect = None
        for p in pages:
            off = (p.get("request") or {}).get("offset")
            if expect is not None and isinstance(off, int) and off != expect:
                f.append(("PAG008", "第 %s 页请求 offset=%d，但按上一页实际条数应为 %d（跳读 %d 条）"
                          % (p.get("page"), off, expect, off - expect)))
                break
            if isinstance(off, int) and isinstance(len(p.get("ids") or []), int):
                expect = off + len(p.get("ids") or [])

    # PAG009 非末页短页
    if lim:
        for p in pages[:-1]:
            n = len(p.get("ids") or [])
            if 0 < n < lim:
                f.append(("PAG009", "第 %s 页只有 %d 条（< limit %d）但后面还有页"
                          % (p.get("page"), n, lim)))
                break

    # PAG010 total 漂移
    totals = [p.get("total") for p in pages if isinstance(p.get("total"), int)]
    if len(set(totals)) > 1:
        f.append(("PAG010", "total 出现 %d 个不同取值：%s"
                  % (len(set(totals)), sorted(set(totals)))))

    # PAG011 伪装完成
    if (r["total_declared"] is not None and r["rows_seen"] == r["total_declared"]
            and r["unique"] < r["total_declared"]):
        f.append(("PAG011", "取回行数 %d 正好等于 total，但唯一记录只有 %d（少 %d 条）——"
                            "「翻完了」是假象"
                  % (r["rows_seen"], r["unique"], r["total_declared"] - r["unique"])))

    # PAG012 有全集时比对
    expected = meta.get("expected_ids")
    if isinstance(expected, list) and expected:
        missing = [x for x in expected if x not in seen]
        if missing:
            f.append(("PAG012", "对全集 %d 条缺失 %d 条（%.1f%%），例：%s"
                      % (len(expected), len(missing),
                         100.0 * len(missing) / len(expected), missing[:5])))
    return f, r


def fmt(path, r, findings):
    out = ["=" * 78, os.path.basename(path),
           "  请求 %s 次 | 取回 %s 行 | 唯一 %s | 重复 %s | total 声明 %s | 末页 has_more=%s | 模式 %s"
           % (r["requests"], r["rows_seen"], r["unique"], r["duplicated"],
              r["total_declared"], r["has_more_end"], r["mode"])]
    if not findings:
        out.append("  ✅ 未命中任何完整性缺陷（这只能说「轨迹自洽」，不等于「服务端全集就是这些」）")
        return "\n".join(out)
    for code, msg in sorted(findings, key=lambda x: (LEVEL_ORDER[RULES[x[0]][1]], x[0])):
        out.append("  [%s][%s] %s" % (code, RULES[code][1], msg))
    return "\n".join(out)


# ------------------------------------------------------------------ selftest
def _p(page, ids, has_more=True, total=1000, limit=100, mode="offset", off=None, cursor=None):
    req = {"mode": mode, "limit": limit}
    if mode == "offset":
        req["offset"] = (page - 1) * limit if off is None else off
    else:
        req["cursor"] = cursor
    return {"page": page, "request": req, "ids": ids, "has_more": has_more, "total": total}


def selftest():
    checks = []

    def ck(name, got, want):
        ok = got == want
        checks.append((name, ok, got, want))
        return ok

    def codes(meta, pages):
        return sorted(set(c for c, _ in audit(meta, pages)[0]))

    # 干净轨迹：10 页 × 100 条，游标唯一键
    clean = [_p(i + 1, list(range(i * 100 + 1, i * 100 + 101)),
                has_more=(i < 9), total=1000) for i in range(10)]
    ck("干净轨迹零发现", codes({}, clean), [])
    ck("干净轨迹唯一数", readings({}, clean)["unique"], 1000)

    # PAG001/002/003：整页重发
    frozen = [_p(1, list(range(1, 101)), True, mode="cursor", cursor=None)]
    frozen += [_p(2, list(range(1, 101)), True, mode="cursor", cursor=None),
               _p(3, list(range(1, 101)), True, mode="cursor", cursor=None)]
    ck("整页重发命中001/002/003", codes({}, frozen),
       ["PAG001", "PAG002", "PAG003", "PAG004", "PAG007"])

    # PAG004：唯一数少于 total
    short = [_p(1, list(range(1, 101))), _p(2, list(range(101, 201)), has_more=False)]
    ck("少 800 条命中004/005", codes({}, short), ["PAG004", "PAG005"])
    ck("004 等级为 MEDIUM", RULES["PAG004"][1], "MEDIUM")

    # PAG006：空页 + has_more
    holey = [_p(1, list(range(1, 101))), _p(2, [], has_more=True)]
    ck("空页命中006/007", codes({}, holey), ["PAG004", "PAG006", "PAG007"])

    # PAG007：末页 has_more=true
    open_end = [_p(1, list(range(1, 101)), has_more=True)]
    ck("未闭合命中007", codes({}, open_end), ["PAG004", "PAG007"])

    # PAG008：offset 跳读
    jumped = [_p(1, list(range(1, 101)), off=0),
              _p(2, list(range(201, 301)), off=200, has_more=False)]
    ck("offset 不衔接命中008", "PAG008" in codes({}, jumped), True)

    # PAG009：非末页短页
    shortmid = [_p(1, list(range(1, 51)), has_more=True),
                _p(2, list(range(51, 151)), off=100, has_more=False)]
    ck("中途短页命中009", "PAG009" in codes({}, shortmid), True)

    # PAG010：total 漂移
    drift = [_p(1, list(range(1, 101)), total=1000),
             _p(2, list(range(101, 201)), total=940, has_more=False)]
    ck("total 漂移命中010", "PAG010" in codes({}, drift), True)

    # PAG011：行数凑够 total 但唯一不足（伪装完成）
    masq = [_p(1, list(range(1, 101)))]
    masq += [_p(i + 2, list(range(i * 100 + 1, i * 100 + 101))) for i in range(9)]
    masq[4]["ids"][:3] = [1, 2, 3]          # 三条重复，唯一数掉到 997
    ck("伪装完成命中011", "PAG011" in codes({}, masq), True)
    ck("伪装完成行数=total", readings({}, masq)["rows_seen"], 1000)
    ck("伪装完成唯一数<total", readings({}, masq)["unique"] < 1000, True)

    # PAG012：全集清单比对
    meta = {"_meta": True, "expected_ids": list(range(1, 1001))}
    ck("全集比对命中012", "PAG012" in codes(meta, short), True)
    ck("全集相等时不报012", "PAG012" in codes(meta, clean), False)

    # 零输入：不产生发现，但读数计数为 0（调用方必须自己判 exit 3）
    ck("空轨迹请求数为0", readings({}, [])["requests"], 0)
    ck("空轨迹无发现", audit({}, [])[0], [])

    # 读数本身也要对：重复数、total、末页标志、模式
    rf = readings({}, frozen)
    ck("整页重发 rows_seen=300", rf["rows_seen"], 300)
    ck("整页重发 duplicated=200", rf["duplicated"], 200)
    ck("整页重发 total_declared=1000", rf["total_declared"], 1000)
    ck("整页重发 has_more_end=True", rf["has_more_end"], True)
    ck("整页重发 mode=cursor", rf["mode"], "cursor")
    ck("整页重发 PAG002 命中 2 处",
       [m for c, m in audit({}, frozen)[0] if c == "PAG002"][0].endswith("（共 2 处）"), True)
    ck("整页重发 PAG003 命中 2 处",
       [m for c, m in audit({}, frozen)[0] if c == "PAG003"][0].startswith("2 处"), True)
    ck("整页重发 total 取最大值（漂移时用 max）",
       readings({}, drift)["total_declared"], 1000)
    ck("无重复的丢数不报 011", "PAG011" in codes({}, short), False)
    ck("干净轨迹不报 005", "PAG005" in codes({}, clean), False)
    ck("干净轨迹不报 009", "PAG009" in codes({}, clean), False)

    # 退出码契约：没输入 ≠ 干净
    ck("无参数返回 3", main([]), 3)
    ck("不存在的目录返回 3", main(["--dir", "Z:/definitely/not/here"]), 3)
    ck("不存在的文件返回 3", main(["Z:/nope.jsonl"]), 3)

    # 汇总
    passed = sum(1 for _, ok, _, _ in checks if ok)
    for name, ok, got, want in checks:
        print("%s %s" % ("PASS" if ok else "FAIL", name))
        if not ok:
            print("     got=%r want=%r" % (got, want))
    print("-" * 60)
    print("%d/%d 项通过" % (passed, len(checks)))
    return 0 if passed == len(checks) else 1


def main(argv):
    if not argv:
        print(__doc__)
        return 3
    if argv[0] == "selftest":
        return selftest()
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    paths = []
    if argv and argv[0] == "--dir":
        d = argv[1] if len(argv) > 1 else "."
        if not os.path.isdir(d):
            print("目录不存在：%s（无输入不等于干净）" % d, file=sys.stderr)
            return 3
        paths = [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith(".jsonl")]
    else:
        paths = [a for a in argv if a != "--dir"]
    paths = [p for p in paths if os.path.isfile(p)]
    if not paths:
        print("没有可审计的轨迹文件（0 个）。注意：无输入不等于干净。", file=sys.stderr)
        return 3

    report, any_finding, any_rows = [], False, 0
    for p in paths:
        meta, pages = load_trace(p)
        if not pages:
            report.append({"file": p, "error": "空轨迹", "findings": []})
            continue
        any_rows += len(pages)
        findings, r = audit(meta, pages)
        if findings:
            any_finding = True
        report.append({"file": p, "readings": r,
                       "findings": [{"rule": c, "level": RULES[c][1], "message": m}
                                    for c, m in findings]})
        if not as_json:
            print(fmt(p, r, findings))

    if as_json:
        print(json.dumps({"files": report,
                          "summary": {"files": len(report), "pages": any_rows,
                                      "with_findings": sum(1 for x in report if x["findings"])}},
                         ensure_ascii=False, indent=2))
    else:
        print("=" * 78)
        print("%d 个轨迹 / %d 页 / %d 个带缺陷"
              % (len(report), any_rows, sum(1 for x in report if x["findings"])))

    if any_rows == 0:
        return 3
    return 2 if any_finding else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
