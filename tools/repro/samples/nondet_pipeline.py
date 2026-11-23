#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""samples/nondet_pipeline.py — 一个很典型的「Agent 每天生成一份报告」的数据管线。

五根各自独立的非确定性轴，每根可用一个环境变量单独关掉：
  DET_DIR=1    目录列举改用 sorted()（否则顺序由文件系统给）
  DET_SET=1    集合转列表前改用 sorted()（否则顺序由 PYTHONHASHSEED 给）
  DET_SHA=1    用 hashlib.sha256 代替内建 hash()
  DET_CLOCK=1  挂钟时间改成固定值
  DET_RAND=1   随机数改用固定种子的 Random 实例

不加任何开关时（baseline），它看起来完全正常：每次都能跑完、字段齐全、
退出码 0。差别只在产物字节里。
"""
import hashlib
import json
import os
import random

FIX_DIR = os.environ.get("DET_DIR") == "1"
FIX_SET = os.environ.get("DET_SET") == "1"
FIX_SHA = os.environ.get("DET_SHA") == "1"
FIX_CLOCK = os.environ.get("DET_CLOCK") == "1"
FIX_RAND = os.environ.get("DET_RAND") == "1"


def list_artifacts(root="fixtures"):
    names = [n for n in os.listdir(root) if not n.startswith(".")]
    # 轴 1：文件系统返回顺序（NTFS 按名字索引，ext4 按哈希，容器 overlay 又不一样）
    return sorted(names) if FIX_DIR else names


def build_tags(names):
    tags = set()
    for n in names:
        stem = n.rsplit(".", 1)[0]
        for part in stem.replace("-", "_").split("_"):
            if len(part) > 2:
                tags.add(part.lower())
    # 轴 2：set 的迭代顺序由字符串哈希决定，而字符串哈希每进程一个种子
    return sorted(tags) if FIX_SET else list(tags)


def fingerprint(payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if FIX_SHA:
        return "sha256:" + hashlib.sha256(raw).hexdigest()[:16]
    # 轴 3：内建 hash() 每个进程一个种子
    return "hash:%d" % hash(raw.decode("utf-8"))


def window():
    if FIX_CLOCK:
        return "2026-11-16T00:00:00.000000"
    # 轴 4：挂钟（微秒精度）
    import datetime
    return datetime.datetime.now().isoformat(timespec="microseconds")


def sample_score(tags):
    if FIX_RAND:
        rnd = random.Random(20261116)
    else:
        rnd = random  # 进程级随机，未 seed
    return round(rnd.uniform(0, 100), 6)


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
