#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""child_spawner.py — 起一个孙进程（占端口），然后自己长睡。

用途：测「父进程被杀掉之后，孙进程还活着吗、端口还占着吗」。
用法：child_spawner.py <port> <grandchild_pid_file> <child_pid_file>
"""
import os
import subprocess
import sys
import time

port = sys.argv[1]
gpid_file = sys.argv[2]
cpid_file = sys.argv[3]

here = os.path.dirname(os.path.abspath(__file__))
grandchild = os.path.join(here, "grandchild_hold.py")

# 关键点：这就是绝大多数 Agent/脚本起后台服务的写法——普通的 Popen，不新建进程组，
# 但在 Windows 上它依然是一个独立的进程（有自己的 PID），不会被父进程的 TerminateProcess 带走。
subprocess.Popen([sys.executable, grandchild, port, gpid_file])

deadline = time.time() + 10
while time.time() < deadline and not os.path.exists(gpid_file):
    time.sleep(0.02)

with open(cpid_file, "w", encoding="ascii") as f:
    f.write(str(os.getpid()))
    f.flush()
    os.fsync(f.fileno())

time.sleep(600)
