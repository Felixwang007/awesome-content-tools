#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用真实 API 生成一份分页轨迹，供 page_audit.py 审计。

默认打 GitHub 搜索 API：它对"前 1000 条"有硬上限，是教科书级的
「has_more=false 其实是撞墙」样本。token 从环境变量 GITHUB_TOKEN 或
`gh auth token` 取，取不到就用匿名（限速更低也能翻几页）。

    python fetch_github_search.py "agent in:name" --out trace.jsonl
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com/search/repositories"


def token():
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--out", default="tools/paging/samples/live_github_search.jsonl")
    ap.add_argument("--per-page", type=int, default=100)
    ap.add_argument("--max-pages", type=int, default=14)
    a = ap.parse_args()

    tk = token()
    rows, seen_ids, page, total = [], [], 1, None
    while page <= a.max_pages:
        url = "%s?%s" % (API, urllib.parse.urlencode(
            {"q": a.query, "per_page": a.per_page, "page": page, "sort": "stars"}))
        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "page-audit-lab",
            **({"Authorization": "Bearer " + tk} if tk else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
                link = r.headers.get("Link", "")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:300]
            print("HTTP %s @page %d: %s" % (e.code, page, body))
            rows.append({"page": page,
                         "request": {"mode": "offset", "offset": (page - 1) * a.per_page,
                                     "limit": a.per_page},
                         "ids": [], "has_more": False, "total": total,
                         "next_cursor": None, "http_error": e.code,
                         "error_message": body})
            break
        total = data.get("total_count", total)
        ids = [it["full_name"] for it in data.get("items", [])]
        seen_ids.extend(ids)
        has_more = 'rel="next"' in link
        rows.append({"page": page,
                     "request": {"mode": "offset", "offset": (page - 1) * a.per_page,
                                 "limit": a.per_page},
                     "ids": ids, "has_more": has_more, "total": total,
                     "next_cursor": None})
        print("page %d: %d 条, total_count=%s, Link 有 next=%s, 累计唯一=%d"
              % (page, len(ids), total, has_more, len(set(seen_ids))))
        if not has_more or not ids:
            break
        page += 1

    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(json.dumps({"_meta": True, "source": API, "query": a.query,
                            "note": "真实抓取，无全集清单（服务端只给 total_count 估计值）"},
                           ensure_ascii=False) + "\n")
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("轨迹已写 %s（%d 页）" % (a.out, len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
