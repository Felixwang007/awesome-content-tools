#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""grandchild_hold.py — 占住一个 TCP 端口并长睡，模拟「后台服务/子代理」。

用法：grandchild_hold.py <port> <pid_file>
"""
import os
import socket
import sys
import time

port = int(sys.argv[1])
pid_file = sys.argv[2]

srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
srv.bind(("127.0.0.1", port))
srv.listen(8)
with open(pid_file, "w", encoding="ascii") as f:
    f.write(str(os.getpid()))
    f.flush()
    os.fsync(f.fileno())
time.sleep(600)
