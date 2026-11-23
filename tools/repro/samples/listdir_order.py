#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""samples/listdir_order.py — 目录列举顺序到底稳不稳？分两次问，别混着问。

  python listdir_order.py make <dir>   # 按固定打乱的顺序建 24 个文件（跨机器可重建）
  python listdir_order.py list <dir>   # 只做 os.listdir，把顺序打出来供跨进程比对

为什么要拆成两个子命令：如果在同一个进程里「先建目录再列举」，你就把创建顺序
和列举顺序绑在一起了，量出来的到底是文件系统的索引顺序还是你自己刚写下的顺序，
分不清。make 只用一次，list 跑 N 次（换进程），才是在问「换了进程它还给同一个顺序吗」。
"""
import os
import random
import sys

N = 24


def make(root):
    os.makedirs(root, exist_ok=True)
    names = ["artifact_%02d.txt" % i for i in range(N)]
    order = list(names)
    random.Random(20261118).shuffle(order)   # 固定种子：换机器也能重建同一个创建顺序
    for n in order:
        open(os.path.join(root, n), "w", encoding="utf-8").write(n)
    print("created %d files in shuffled order; first created = %s" % (N, order[0]))


def show(root):
    print("|".join(os.listdir(root)))


def main(argv):
    if len(argv) != 3 or argv[1] not in ("make", "list"):
        print(__doc__, file=sys.stderr)
        return 3
    if argv[1] == "make":
        make(argv[2])
    else:
        show(argv[2])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
