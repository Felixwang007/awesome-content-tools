#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""samples/unguarded_pipeline.py — 阳性样本（无开关版）：五根轴全都不设防。

和 nondet_pipeline.py 讲的是同一件事，但没有环境变量开关，所以静态扫描
不需要猜条件分支，可以直接看见五处写法。预期：
  repro_probe.py audit   -> RP001 / RP002 / RP003 / RP004 / RP005 各至少 1 条
  repro_probe.py probe --runs 20 -> 20/20
"""
import json
import os
import random
import time


def list_artifacts(root="fixtures"):
    names = [n for n in os.listdir(root) if not n.startswith(".")]
    return names


def build_tags(names):
    tags = set()
    for n in names:
        for part in n.rsplit(".", 1)[0].split("_"):
            if len(part) > 2:
                tags.add(part.lower())
    return list(tags)


def fingerprint(payload):
    return "hash:%d" % hash(json.dumps(payload, sort_keys=True))


def window():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def sample_score(tags):
    return round(random.uniform(0, 100), 6)


def main():
    names = list_artifacts()
    tags = build_tags(names)
    report = {
        "generated_at": window(),
        "artifacts": names,
        "tags": tags,
        "score": sample_score(tags),
    }
    report["fingerprint"] = fingerprint(report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=1))


if __name__ == "__main__":
    main()
