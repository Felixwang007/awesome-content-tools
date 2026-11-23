#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""samples/deterministic_pipeline.py — 阴性对照：同一件事，五根轴全按规矩写。

对照 nondet_pipeline.py：数据一样、报告结构一样，只有五处写法不同：
  1. 目录列举  sorted(os.listdir(...))
  2. 集合转序列 sorted(tags)
  3. 指纹用 hashlib.sha256（不用内建 hash()）
  4. 时间戳由外部注入（环境变量 SOURCE_DATE_EPOCH，缺省用固定值）
  5. 随机数用固定种子的 Random 实例

预期：
  repro_probe.py audit       -> 0 条
  repro_probe.py probe --runs 20 -> 1/20（可复现）
注意第 4 点：不是"不要时间戳"，是"时间戳从外面来"。可复现不等于不要信息，
而是同一次输入的产物必须只由输入决定。
"""
import hashlib
import json
import os
import random

REPORT_TIME = os.environ.get("SOURCE_DATE_EPOCH", "2026-11-16T00:00:00.000000")
RNG_SEED = int(os.environ.get("REPORT_SEED", "20261116"))


def list_artifacts(root="fixtures"):
    return sorted(n for n in os.listdir(root) if not n.startswith("."))


def build_tags(names):
    tags = set()
    for n in names:
        stem = n.rsplit(".", 1)[0]
        for part in stem.replace("-", "_").split("_"):
            if len(part) > 2:
                tags.add(part.lower())
    return sorted(tags)


def fingerprint(payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()[:16]


def window():
    return REPORT_TIME


def sample_score(tags):
    return round(random.Random(RNG_SEED).uniform(0, 100), 6)


def main():
    names = list_artifacts()
    tags = build_tags(names)
    report = {
        "generated_at": window(),
        "artifact_count": len(names),
        "artifacts": names,
        "tags": tags,
        "score": sample_score(tags),
    }
    report["fingerprint"] = fingerprint(report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=1))


if __name__ == "__main__":
    main()
