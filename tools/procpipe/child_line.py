#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""child_line.py — 用 print() 打日志（默认块缓冲），并自己记账「已交给 stdout 的字节数」。

用法：child_line.py <lines> <line_bytes> <flush_every> <sleep_s> <progress_file>
  flush_every = 0 表示永不显式 flush；1 表示每行 flush。
progress_file 是独立 fd，每打完一行就追加一行「累计已打印字节数」。

注意这个数是「print 收下了」的字节，不是「进了管道」的字节——两者之差就是
被 kill 时连子进程都没来得及交出去的那一截（块缓冲里剩下的）。
"""
import os
import sys
import time

lines = int(sys.argv[1])
line_bytes = int(sys.argv[2])
flush_every = int(sys.argv[3])
sleep_s = float(sys.argv[4])
prog = sys.argv[5]

pf = os.open(prog, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
pad = "y" * max(0, line_bytes - 6)
printed = 0
try:
    for i in range(lines):
        # 故意用 write 而不是 os.write：模拟绝大多数 CLI / 脚本的默认写法
        s = "%05d %s\n" % (i, pad)
        sys.stdout.write(s)
        if flush_every and (i + 1) % flush_every == 0:
            sys.stdout.flush()
        printed += len(s)
        os.write(pf, ("%011d\n" % printed).encode("ascii"))
finally:
    os.close(pf)
time.sleep(sleep_s)
