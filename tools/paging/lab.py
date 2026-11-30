#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""paging lab: 六种分页实现，六种丢数据方式。

每个场景返回 (records_seen, unique, missed, duplicated, completed_honestly)。
所有数字都是本脚本当场算出来的，可以重跑复算。
同时把每个场景的抓取轨迹写成 tools/paging/samples/*.jsonl，供 page_audit.py 审计。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "samples")

N = 1000            # 底表记录数
LIMIT = 100         # 每页条数


def dump(name, pages, expected_ids, note):
    os.makedirs(SAMPLES, exist_ok=True)
    path = os.path.join(SAMPLES, name + ".jsonl")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps({"_meta": True, "scenario": name, "note": note,
                            "expected_ids": expected_ids}, ensure_ascii=False) + "\n")
        for p in pages:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    return path


def summarize(pages, expected_ids):
    """从轨迹本身算读数——不看生成器怎么想。"""
    ids = []
    for p in pages:
        ids.extend(p["ids"])
    uniq = set(ids)
    missed = sorted(set(expected_ids) - uniq)
    dup = len(ids) - len(uniq)
    return {
        "requests": len(pages),
        "rows_seen": len(ids),
        "unique": len(uniq),
        "duplicated": dup,
        "missed": None if missed is None else len(missed),
        "missed_sample": (missed[:5] if missed else []),
    }


# ---------------------------------------------------------------- S0
def s0_clean():
    """对照组：游标建在唯一 id 上，条件 id > last_id，世界不乱动。"""
    recs = [{"id": i} for i in range(1, N + 1)]
    pages = []
    cursor = 0
    while True:
        window = [r for r in recs if r["id"] > cursor][:LIMIT]
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "cursor", "cursor": cursor, "limit": LIMIT},
                      "ids": [r["id"] for r in window],
                      "has_more": len(window) == LIMIT,
                      "total": len(recs),
                      "next_cursor": (window[-1]["id"] if window else None)})
        if len(window) < LIMIT:
            break
        cursor = window[-1]["id"]
    snap = [r["id"] for r in recs]
    return pages, snap, "对照组：游标=唯一 id，无并发写入"


# ---------------------------------------------------------------- S1
def s1_offset_with_inserts():
    """offset 分页 + 边翻页边有新数据插到头部（信息流最常见形态）。"""
    store = list(range(1, N + 1))          # 升序写入
    pages = []
    reader_inserts = 0
    seen = 0
    total_declared = len(store)
    off = 0
    while seen < total_declared:             # 读者按「已经拿够 total 条了」收工
        view = sorted(store, reverse=True)  # 最新在前
        window = view[off:off + LIMIT]
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "offset", "offset": off, "limit": LIMIT},
                      "ids": list(window),
                      "has_more": len(window) == LIMIT,
                      "total": total_declared,
                      "next_cursor": None})
        seen += len(window)
        if not window:
            break
        # 读者还没翻完，世界已经变了：每翻一页新增 3 条
        for _ in range(3):
            reader_inserts += 1
            store.append(N + reader_inserts)
        off += LIMIT
        if off >= 4000:                      # 保险丝
            break
    snap = list(range(1, N + 1))             # 抓取开始那一刻的快照
    return pages, snap, f"offset+每页新增3条(共插入{reader_inserts}条)，读者拿够 total 就收工"


# ---------------------------------------------------------------- S2
def s2_cursor_on_nonunique_key():
    """游标建在 created_at 上（7 条同一时间戳，与页大小 100 不成整数比），条件是 ts > last_ts。"""
    recs = [{"id": i, "ts": i // 7} for i in range(1, N + 1)]  # 每 7 条共享 1 个 ts
    pages = []
    cursor = -1
    while True:
        window = [r for r in recs if r["ts"] > cursor][:LIMIT]
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "cursor", "cursor": cursor, "limit": LIMIT},
                      "ids": [r["id"] for r in window],
                      "has_more": len(window) == LIMIT,
                      "total": len(recs),
                      "next_cursor": (window[-1]["ts"] if window else None)})
        if not window:
            break
        cursor = window[-1]["ts"]
        if len(pages) > 200:
            break
    snap = [r["id"] for r in recs]
    return pages, snap, "游标=时间戳，条件 ts > last（同 ts 的其余记录被跳过）"


# ---------------------------------------------------------------- S3
def s3_server_cap():
    """服务端有结果上限 500，到上限就回 has_more=false，但 total 说 1000。"""
    CAP = 500
    pages = []
    off = 0
    while True:
        window = list(range(off + 1, min(off + LIMIT, CAP) + 1))
        more = (off + LIMIT) < CAP
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "offset", "offset": off, "limit": LIMIT},
                      "ids": window,
                      "has_more": more,
                      "total": N,               # 声明总数仍是 1000
                      "next_cursor": None})
        if not more:
            break
        off += LIMIT
    return pages, list(range(1, N + 1)), "服务端硬上限 500，has_more=false 但 total=1000"


# ---------------------------------------------------------------- S4
def s4_short_page_midstream():
    """中途一页返回 0 条（瞬时故障/过滤把整页吃掉），循环以空页为终止条件。"""
    store = list(range(1, N + 1))
    pages = []
    off = 0
    while True:
        window = store[off:off + LIMIT]
        if len(pages) == 3:                  # 第 4 次请求：服务端打了个嗝
            window = []
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "offset", "offset": off, "limit": LIMIT},
                      "ids": list(window),
                      "has_more": True,         # 服务端其实还说有更多
                      "total": N,
                      "next_cursor": None})
        if not window:
            break
        off += LIMIT
    return pages, store, "第4页返回0条但 has_more=true（读者按空页终止）"


# ---------------------------------------------------------------- S5
def s5_total_is_a_snapshot():
    """total 是查询那一刻的快照，翻页期间底表减少了 60 条。"""
    store = list(range(1, N + 1))
    pages = []
    off = 0
    total_snapshot = len(store)
    deleted = []
    while True:
        window = store[off:off + LIMIT]
        pages.append({"page": len(pages) + 1,
                      "request": {"mode": "offset", "offset": off, "limit": LIMIT},
                      "ids": list(window),
                      "has_more": len(window) == LIMIT,
                      "total": total_snapshot,
                      "next_cursor": None})
        if len(window) < LIMIT:
            break
        # 每页之间删掉 6 条历史记录（按 id 后台清理）
        for _ in range(6):
            victim = store.pop(0)          # 删最老的，整体前移
            deleted.append(victim)
        off += LIMIT
    return pages, list(range(1, N + 1)), f"翻页期间删掉 {len(deleted)} 条，total 仍报 {total_snapshot}"


# ---------------------------------------------------------------- S6
def s6_cursor_not_advanced():
    """客户端没把 next_cursor 带上一页，服务端从同一位置重发。"""
    store = list(range(1, N + 1))
    pages = []
    for i in range(6):                     # 客户端只会发 6 次，然后靠自己比对发现异常
        window = store[0:LIMIT]            # 永远是第一页
        pages.append({"page": i + 1,
                      "request": {"mode": "cursor", "cursor": None, "limit": LIMIT},
                      "ids": list(window),
                      "has_more": True,
                      "total": N,
                      "next_cursor": LIMIT})
    return pages, store, "客户端每页都漏传 cursor，服务端重复发第一页 6 次"


def main():
    scenarios = [
        ("s0_clean", s0_clean),
        ("s1_offset_inserts", s1_offset_with_inserts),
        ("s2_cursor_ties", s2_cursor_on_nonunique_key),
        ("s3_server_cap", s3_server_cap),
        ("s4_short_page", s4_short_page_midstream),
        ("s5_total_snapshot", s5_total_is_a_snapshot),
        ("s6_cursor_frozen", s6_cursor_not_advanced),
    ]
    out = []
    for name, fn in scenarios:
        pages, snap, note = fn()
        r = summarize(pages, snap)
        r.update({"scenario": name, "note": note,
                  "pct_unique": round(100.0 * r["unique"] / len(snap), 2),
                  "pct_missed": (None if r["missed"] is None
                                 else round(100.0 * r["missed"] / len(snap), 2))})
        path = dump(name, pages, snap, note)
        r["trace"] = os.path.relpath(path, os.path.dirname(HERE)).replace("\\", "/")
        out.append(r)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
