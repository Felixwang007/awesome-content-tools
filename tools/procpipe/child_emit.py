#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""child_emit.py — 往管道里猛写，并在每次 write 返回后记账（被用来测管道背压阈值）。

用法：child_emit.py <total_bytes> <chunk_bytes> <mode> <progress_file>
  mode: stdout | both | stderr
每成功写入一段，就把「已被内核接受的累计字节数」追加进 progress_file
（一行一个十进制整数）。最后一行就是阻塞发生前真正进管道的水位。
"""
import os
import sys

total = int(sys.argv[1])
chunk = int(sys.argv[2])
mode = sys.argv[3]
prog = sys.argv[4]

pf = os.open(prog, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
block = b"x" * chunk
written = 0
try:
    while written < total:
        n = min(chunk, total - written)
        data = block[:n]
        if mode in ("stdout", "both"):
            os.write(1, data)
        if mode in ("stderr", "both"):
            os.write(2, data)
        written += n
        os.write(pf, ("%011d\n" % written).encode("ascii"))
finally:
    os.close(pf)
