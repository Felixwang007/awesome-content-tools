#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""逐 blob fork 一次 git cat-file vs 一条 --batch 管道：同一批对象的两种读法。
用法: python bench_history_io.py <repo> [blob_limit]
"""
import subprocess
import sys
import time


def main():
    repo = sys.argv[1]
    limit = int(sys.argv[2]) if len(sys.argv) > 2 else 375
    objs = subprocess.run(["git", "rev-list", "--objects", "--all"], cwd=repo,
                          capture_output=True, text=True).stdout.splitlines()
    shas = [ln.split()[0] for ln in objs if ln]
    batch = subprocess.run(["git", "cat-file", "--batch-check"], cwd=repo,
                           input="\n".join(shas), capture_output=True, text=True).stdout.splitlines()
    blobs = [ln.split()[0] for ln in batch if len(ln.split()) >= 3 and ln.split()[1] == "blob"]
    print(f"objects={len(shas)} blobs={len(blobs)} 取样={min(limit, len(blobs))}")
    sample = blobs[:limit]

    t0 = time.perf_counter()
    total = 0
    for sha in sample:
        total += len(subprocess.run(["git", "cat-file", "-p", sha], cwd=repo,
                                    capture_output=True).stdout)
    t1 = time.perf_counter()
    print(f"逐 blob  fork : {t1 - t0:7.3f}s  {total} bytes  ({(t1 - t0) / len(sample) * 1000:.2f} ms/blob)")

    t2 = time.perf_counter()
    # 必须按字节读：历史里含图片/binary blob，text=True 会在第 1,196,266 字节处
    # UnicodeDecodeError 并让 stdout 变成 None（自检抓到的真坑）。
    out = subprocess.run(["git", "cat-file", "--batch"], cwd=repo,
                         input=("\n".join(sample)).encode(), capture_output=True).stdout
    t3 = time.perf_counter()
    print(f"单条 --batch  : {t3 - t2:7.3f}s  {len(out)} bytes  (加速 {(t1 - t0) / (t3 - t2):.1f}x)")


if __name__ == "__main__":
    main()
