#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""proc_pipe.py — 一条命令「卡住了」，是慢、是死锁、还是已经跑完但没人知道？

三个子命令，各自量一件事，互不替代：

    pipe     管道背压：父进程不读 stdout/stderr 时，子进程能写进多少字节就开始阻塞
    log      被 kill 之后日志缺多少：子进程侧缓冲（print 默认块缓冲）吞掉的那一截
    orphan   父进程死了孙进程还在：三种终止方式各自留下多少幸存者、端口还占不占
    all      pipe + log + orphan
    selftest 纯本地断言，不跑真实探针

退出码：0 全部符合预期 / 2 发现泄漏或死锁 / 3 前置条件不满足 / 4 零输入 / 5 自检失败
纯标准库，无第三方依赖。

为什么需要它：Agent 把「命令超时」当成一个统一事件，但下面三种情况的处置完全不同——
  ① 子进程阻塞在 write()：它没在算，也没在等待网络，它在等你读；把它超时杀掉会丢工作但不会丢数据。
  ② 父进程 wait() 不读：双方互等，超时是父进程自己的时钟在响，子进程还在原地。
  ③ 孙进程活着：父进程被杀，端口仍被监听，下一次启动报「地址已被占用」，最难查。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable

EXIT_OK = 0
EXIT_FOUND = 2
EXIT_PRECOND = 3
EXIT_NOINPUT = 4
EXIT_SELFTEST = 5


# ---------------------------------------------------------------- 平台小工具

def is_alive(pid: int) -> bool:
    """进程是否还活着（不依赖 psutil）。"""
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def port_listening(port: int, timeout: float = 0.35) -> bool:
    """端口上还有人 listen 吗（比 bind 更贴近「下一次启动会不会报占用」）。"""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def pick_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def read_progress(path: str) -> int:
    """progress 文件最后一条完整记录 = 子进程自己记下的累计字节数。

    记录是定宽 12 字节（11 位十进制 + 换行），所以「读到一半的记录」可以被识别并丢弃：
    变长记录加上「读到正在被追加的文件」会给出比事实更小的读数（实测差一整条），
    而那个缺口看起来就像「数据丢在管道里」。
    """
    try:
        with open(path, "r", encoding="ascii", errors="replace") as f:
            raw = f.read()
    except OSError:
        return 0
    last = None
    for ln in raw.split("\n"):
        if len(ln) == 11 and ln.isdigit():
            last = ln
    return int(last) if last else 0


def pipe_occupancy(stream):
    """管道里当前滞留多少字节（只窥视，不消费）。

    这是一个独立的仪器：它读的是「内核里还有多少没被取走」，与子进程自己的
    记账（progress 文件）互不依赖。两个仪器同时读，才知道读数是谁给的。
    """
    if stream is None:
        return None
    try:
        fd = stream.fileno()
    except (OSError, ValueError):
        return None
    if os.name == "nt":
        import ctypes
        import msvcrt
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
        avail = wintypes.DWORD(0)
        left = wintypes.DWORD(0)
        ok = k32.PeekNamedPipe(h, None, 0, None,
                               ctypes.byref(avail), ctypes.byref(left))
        return avail.value if ok else None
    try:
        import array
        import fcntl
        import termios

        buf = array.array("i", [0])
        fcntl.ioctl(fd, termios.FIONREAD, buf, True)
        return buf[0]
    except Exception:
        return None


def tmpfile(name: str) -> str:
    d = tempfile.mkdtemp(prefix="procpipe_")
    return os.path.join(d, name)


def kill_tree(pid: int) -> None:
    """兜底清理：任务结束后绝不留幸存者污染下一次测量。"""
    if not pid:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


# ---------------------------------------------------------------- pipe

PIPE_SCENARIOS = [
    # name, total_bytes, chunk, mode, reader, wait_s
    # 第一组：同样 2MB 总量，只改「单次写入多大」——看水位跟着谁走
    ("2MB-write64", 2 * 1024 * 1024, 64, "stdout", "wait", 2.5),
    ("2MB-write1024", 2 * 1024 * 1024, 1024, "stdout", "wait", 2.5),
    ("2MB-write4096", 2 * 1024 * 1024, 4096, "stdout", "wait", 2.5),
    ("2MB-write8192", 2 * 1024 * 1024, 8192, "stdout", "wait", 2.5),
    ("2MB-write65536", 2 * 1024 * 1024, 65536, "stdout", "wait", 2.5),
    # 第二组：临界点附近——4KB 总量完全过得去，5KB 就停
    ("total4KB-write1024", 4096, 1024, "stdout", "wait", 2.5),
    ("total5KB-write1024", 5120, 1024, "stdout", "wait", 2.5),
    # 第三组：换读者和换通道
    ("2MB-communicate", 2 * 1024 * 1024, 1024, "stdout", "communicate", 2.5),
    ("2MB-stdout+stderr", 2 * 1024 * 1024, 1024, "both", "wait", 2.5),
    ("2MB-stderr-only", 2 * 1024 * 1024, 1024, "stderr", "wait", 2.5),
    ("2MB-devnull", 2 * 1024 * 1024, 1024, "stdout", "devnull", 2.5),
]


def judge_pipe(delivered: int, total: int, blocked: bool) -> str:
    """一个场景下「发生了什么」的判定。只描述读数，不猜原因。"""
    if not blocked and delivered >= total:
        return "DRAINED"
    if blocked and delivered < total:
        return "BLOCKED_IN_WRITE"
    if not blocked and delivered < total:
        return "SHORT_WRITE"
    return "BLOCKED_AFTER_COMPLETE"


def run_pipe_scenario(name, total, chunk, mode, reader, wait_s):
    prog = tmpfile(name + ".progress")
    kwargs = dict(stdout=subprocess.PIPE)
    if mode == "both":
        kwargs["stderr"] = subprocess.PIPE
    elif mode == "stderr":
        kwargs["stderr"] = subprocess.PIPE
        kwargs["stdout"] = subprocess.DEVNULL
    elif reader == "devnull":
        kwargs["stdout"] = subprocess.DEVNULL

    p = subprocess.Popen([PY, os.path.join(HERE, "child_emit.py"),
                          str(total), str(chunk), mode, prog], **kwargs)
    t0 = time.perf_counter()
    blocked = False
    in_pipe = None
    target = p.stderr if mode == "stderr" else p.stdout   # 货物走哪根管，就窥视哪根
    try:
        if reader == "wait":
            p.wait(timeout=wait_s)               # 经典错法：只等，不读
            in_pipe = pipe_occupancy(target)
        elif reader == "communicate":
            p.communicate(timeout=wait_s)        # 正确：边等边读
            in_pipe = 0                          # 已被读走
        else:
            p.wait(timeout=wait_s)               # devnull 场景本来就没人需要读
    except subprocess.TimeoutExpired:
        blocked = True
        in_pipe = pipe_occupancy(target)
    elapsed = time.perf_counter() - t0
    watermark = read_progress(prog)

    if p.poll() is None:
        p.kill()
    try:
        p.communicate(timeout=5)
    except Exception:
        pass

    return {
        "scenario": name,
        "mode": mode,
        "reader": reader,
        "total": total,
        "watermark": watermark,
        "in_pipe": in_pipe,
        "pct": round(100.0 * watermark / total, 2) if total else 0.0,
        "blocked": blocked,
        "elapsed_s": round(elapsed, 3),
        "verdict": judge_pipe(watermark, total, blocked),
    }


def cmd_pipe(args):
    scen = PIPE_SCENARIOS if not args.scenarios else [
        s for s in PIPE_SCENARIOS if s[0] in set(args.scenarios.split(","))
    ]
    if not scen:
        print("[procpipe] zero_input: 没有可跑的场景（--scenarios 没有命中任何一项）")
        return EXIT_NOINPUT

    rows = [run_pipe_scenario(*s) for s in scen]
    for r in rows:
        print("PIPE %-25s reader=%-11s total=%-9d 子记账=%-8d 管道滞留=%-8s %6.2f%% blocked=%-5s %6.3fs %s"
              % (r["scenario"], r["reader"], r["total"], r["watermark"],
                 r["in_pipe"], r["pct"], r["blocked"], r["elapsed_s"], r["verdict"]))
    bad = [r for r in rows if r["verdict"].startswith("BLOCKED") or r["verdict"] == "SHORT_WRITE"]
    print("PIPE_VERDICT rows=%d blocked=%d verdict=%s" %
          (len(rows), len(bad), "DEADLOCK_FOUND" if bad else "ALL_DRAINED"))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    return EXIT_FOUND if bad else EXIT_OK


# ---------------------------------------------------------------- log

LOG_SCENARIOS = [
    # name, py_flags, lines, line_bytes, flush_every
    # 90 行 × 41 字节 = 3,690 字节：既低于用户态缓冲 8,192，也低于管道水位 4,096，
    # 所以整场测量里没有任何背压——唯一变量只剩「子进程侧缓冲有没有把这段字节交出去」。
    ("90lines-print-default", [], 90, 40, 0),
    ("90lines-python-u", ["-u"], 90, 40, 0),
    ("90lines-flush-each", [], 90, 40, 1),
]


def last_line_index(payload: bytes):
    """从被 kill 的进程吐出来的日志里，找出最后一条完整行的行号。

    这是第三个仪器：它读的是内容本身（行首 5 位数字），不依赖任何记账文件，
    也不做字节算术——所以「差多少」不会和「读得多快」混在一起。
    最后一段没有换行符的一律不算：那是被截断的半行，把它当进度会虚报。
    """
    if not payload:
        return None
    parts = payload.split(b"\n")
    if not payload.endswith(b"\n"):
        parts = parts[:-1]
    last = None
    for ln in parts:
        if len(ln) >= 6 and ln[:5].isdigit():
            last = int(ln[:5])
    return last


def run_log_scenario(name, py_flags, lines, line_bytes, flush_every,
                     read_s=1.0, repeats=3):
    intended = lines * (line_bytes + 1)
    runs = []
    blocked_flags = []
    for _ in range(repeats):
        prog = tmpfile(name + ".printed")
        p = subprocess.Popen([PY] + py_flags + [os.path.join(HERE, "child_line.py"),
                                                str(lines), str(line_bytes),
                                                str(flush_every), "30", prog],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(read_s)                   # 父进程故意不读：模拟「卡住时没人管 stdout」
        in_pipe = pipe_occupancy(p.stdout)
        a = read_progress(prog)
        time.sleep(0.35)
        b = read_progress(prog)
        blocked_flags.append(a == b and b < intended)   # 记账停住了 = 阻塞，不是算得慢
        p.kill()
        drained, _ = p.communicate()          # kill 之后才排水
        printed = read_progress(prog)         # 进程已死，这个数不会再变
        runs.append({
            "printed": printed,
            "drained": len(drained),
            "lost_in_buffer": max(0, printed - len(drained)),
            "last_line": last_line_index(drained),
            "in_pipe": in_pipe,
        })
    return {
        "scenario": name,
        "intended_lines": lines,
        "intended_bytes": intended,
        "runs": runs,
        "repeats": repeats,
        "blocked": all(blocked_flags),
        "last_line_spread": (max([r["last_line"] for r in runs if r["last_line"] is not None])
                             - min([r["last_line"] for r in runs if r["last_line"] is not None])
                             ) if any(r["last_line"] is not None for r in runs) else 0,
    }


def cmd_log(args):
    if args.scenarios:
        want = set(args.scenarios.split(","))
        scen = [s for s in LOG_SCENARIOS if s[0] in want]
    else:
        scen = LOG_SCENARIOS
    if not scen:
        print("[procpipe] zero_input: 没有可跑的日志场景")
        return EXIT_NOINPUT
    rows = [run_log_scenario(*s) for s in scen]
    for r in rows:
        printed = [x["printed"] for x in r["runs"]]
        drained = [x["drained"] for x in r["runs"]]
        lost = [x["lost_in_buffer"] for x in r["runs"]]
        lastl = [x["last_line"] for x in r["runs"]]
        pct = (100.0 * max(lost) / max(printed)) if max(printed) else 0.0
        print("LOG  %-26s 应产=%-5d行 打印=%-6s 读到=%-6s 死在缓冲=%-6s(%.1f%%) 最后一行=%s 极差=%d blocked=%s"
              % (r["scenario"], r["intended_lines"], printed, drained, lost, pct,
                 lastl, r["last_line_spread"], r["blocked"]))
    buffered = [r for r in rows if max(x["lost_in_buffer"] for x in r["runs"]) > 0]
    unstable = [r for r in rows if r["last_line_spread"] > 0]
    short = [r for r in rows
             if max([x["last_line"] or -1 for x in r["runs"]]) < r["intended_lines"] - 1]
    print("LOG_VERDICT rows=%d 死缓冲>0=%d 未跑完=%d 复跑最后一行不稳定=%d"
          % (len(rows), len(buffered), len(short), len(unstable)))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    return EXIT_FOUND if buffered else EXIT_OK


# ---------------------------------------------------------------- orphan

ORPHAN_STRATEGIES = ["control_none", "kill", "terminate", "taskkill_tree", "run_timeout"]


def _wait_for(path, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return True
        time.sleep(0.02)
    return False


def run_orphan_scenario(strategy):
    port = pick_port()
    gpid_file = tmpfile("grand.pid")
    cpid_file = tmpfile("child.pid")
    argv = [PY, os.path.join(HERE, "child_spawner.py"), str(port), gpid_file, cpid_file]
    child_pid = 0
    timed_out = False

    if strategy == "run_timeout":
        try:
            subprocess.run(argv, timeout=1.5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            timed_out = True
        if _wait_for(cpid_file):
            child_pid = int(open(cpid_file).read().strip() or 0)
    else:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child_pid = p.pid
        _wait_for(cpid_file)
        _wait_for(gpid_file)
        time.sleep(0.3)
        if strategy == "kill":
            p.kill()
        elif strategy == "terminate":
            p.terminate()
        elif strategy == "taskkill_tree":
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # control_none: 什么都不做，用来证明「仪器能看到活物」

    if not _wait_for(gpid_file, 5.0):
        print("[procpipe] precond_failed: 孙进程没有起来（strategy=%s）" % strategy)
        kill_tree(child_pid)
        return None

    gpid = int(open(gpid_file).read().strip() or 0)
    time.sleep(0.8)

    child_alive = is_alive(child_pid) if child_pid else False
    grand_alive = is_alive(gpid)
    listening = port_listening(port)

    row = {
        "strategy": strategy,
        "child_pid": child_pid,
        "grandchild_pid": gpid,
        "child_alive": child_alive,
        "grandchild_alive": grand_alive,
        "port_listening": listening,
        "timed_out": timed_out,
        "verdict": "LEAKED" if (grand_alive or listening) else "CLEAN",
    }
    kill_tree(gpid)
    kill_tree(child_pid)
    return row


def cmd_orphan(args):
    strategies = ORPHAN_STRATEGIES if not args.strategies else [
        s for s in ORPHAN_STRATEGIES if s in set(args.strategies.split(","))
    ]
    if not strategies:
        print("[procpipe] zero_input: 没有可跑的终止策略")
        return EXIT_NOINPUT
    if os.name != "nt":
        print("[procpipe] precond_failed: orphan 场景当前只在 Windows 上实现"
              "（POSIX 上应改用 killpg 语义，读数不可互换）")
        return EXIT_PRECOND

    rows = []
    for s in strategies:
        r = run_orphan_scenario(s)
        if r is None:
            return EXIT_PRECOND
        rows.append(r)
        print("ORPHAN %-15s child_alive=%-5s grandchild_alive=%-5s port_listening=%-5s timed_out=%-5s %s"
              % (r["strategy"], r["child_alive"], r["grandchild_alive"],
                 r["port_listening"], r["timed_out"], r["verdict"]))
    leaked = [r for r in rows if r["verdict"] == "LEAKED"]
    ctrl = [r for r in rows if r["strategy"] == "control_none"]
    if ctrl and ctrl[0]["verdict"] != "LEAKED":
        print("ORPHAN_VERDICT INSTRUMENT_FAIL 对照组没看到活物，仪器不可信")
        return EXIT_PRECOND
    print("ORPHAN_VERDICT rows=%d leaked=%d" % (len(rows), len(leaked)))
    if args.json:
        print(json.dumps(rows, ensure_ascii=False))
    return EXIT_FOUND if leaked else EXIT_OK


# ---------------------------------------------------------------- selftest

def cmd_selftest(_args):
    checks = []

    def eq(name, got, want):
        ok = got == want
        checks.append((name, ok, "%r == %r" % (got, want)))

    # read_progress：定宽记录，最后一条「完整」记录才是水位
    pf = tmpfile("p.txt")
    with open(pf, "w", encoding="ascii") as f:
        f.write("00000001024\n00000002048\n00000003072\n")
    eq("read_progress_last", read_progress(pf), 3072)
    with open(pf, "w", encoding="ascii") as f:
        f.write("00000001024\n00000002")     # 第二条正被追加时的样子
    eq("read_progress_ignores_torn", read_progress(pf), 1024)
    with open(pf, "w", encoding="ascii") as f:
        f.write("")
    eq("read_progress_empty", read_progress(pf), 0)
    eq("read_progress_missing", read_progress(tmpfile("nope.txt")), 0)

    # pipe_occupancy：空管道读 0，写进去多少就读到多少（不消费）
    r, w = os.pipe()
    rf = os.fdopen(r, "rb", buffering=0)
    eq("pipe_occ_empty", pipe_occupancy(rf), 0)
    os.write(w, b"x" * 123)
    eq("pipe_occ_after_write", pipe_occupancy(rf), 123)
    eq("pipe_occ_not_consumed", len(rf.read(123)), 123)
    eq("pipe_occ_after_read", pipe_occupancy(rf), 0)
    rf.close()
    os.close(w)
    eq("pipe_occ_none", pipe_occupancy(None), None)

    # is_alive：活的就是活的，收尸之后就死
    eq("is_alive_self", is_alive(os.getpid()), True)
    eq("is_alive_pid0", is_alive(0), False)
    eq("is_alive_negative", is_alive(-1), False)
    dead = subprocess.Popen([PY, "-c", "pass"])
    dead.wait()
    eq("is_alive_reaped_child", is_alive(dead.pid), False)

    # port_listening：只有真在 listen 才算
    port = pick_port()
    eq("port_free", port_listening(port), False)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", port))
    srv.listen(4)
    eq("port_listening", port_listening(port), True)
    srv.close()
    eq("port_closed", port_listening(port), False)

    # last_line_index：只看完整行，半截行不算
    eq("last_line_basic", last_line_index(b"00000 aaa\n00001 bbb\n00002 ccc\n"), 2)
    eq("last_line_partial_tail", last_line_index(b"00000 aaa\n00001 bb"), 0)
    eq("last_line_empty", last_line_index(b""), None)
    eq("last_line_no_numbers", last_line_index(b"hello\nworld\n"), None)
    eq("last_line_ignores_non_numeric", last_line_index(b"00000 a\nxxxxx b\n00001 c\n"), 1)

    # judge_pipe 的四条分支，一条都不能少
    eq("judge_drained", judge_pipe(100, 100, False), "DRAINED")
    eq("judge_blocked", judge_pipe(65536, 2097152, True), "BLOCKED_IN_WRITE")
    eq("judge_short", judge_pipe(10, 100, False), "SHORT_WRITE")
    eq("judge_complete_but_hung", judge_pipe(100, 100, True), "BLOCKED_AFTER_COMPLETE")

    # 退出码是契约的一部分：四个常量不许撞车
    eq("exit_codes_distinct", len({EXIT_OK, EXIT_FOUND, EXIT_PRECOND, EXIT_NOINPUT, EXIT_SELFTEST}), 5)

    bad = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        print("SELFTEST %-28s %s  %s" % (name, "PASS" if ok else "FAIL", detail))
    print("SELFTEST_SUMMARY %d/%d" % (len(checks) - len(bad), len(checks)))
    return EXIT_OK if not bad else EXIT_SELFTEST


# ---------------------------------------------------------------- main

def cmd_all(args):
    rc_pipe = cmd_pipe(args)
    rc_log = cmd_log(args)
    rc_orphan = cmd_orphan(args)
    worst = max(rc_pipe, rc_log, rc_orphan)
    print("ALL_VERDICT pipe=%d log=%d orphan=%d -> %d" % (rc_pipe, rc_log, rc_orphan, worst))
    return worst


def main(argv=None):
    ap = argparse.ArgumentParser(prog="proc_pipe", description="子进程卡住/泄漏的三件事测量")
    sub = ap.add_subparsers(dest="cmd")

    for name, fn, help_ in (
        ("pipe", cmd_pipe, "管道背压：不读 stdout 时子进程能写多少字节"),
        ("log", cmd_log, "被 kill 之后日志缺多少（子进程侧缓冲）"),
        ("orphan", cmd_orphan, "父进程死了孙进程还在、端口还占着"),
        ("all", cmd_all, "pipe + log + orphan"),
        ("selftest", cmd_selftest, "纯本地断言"),
    ):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--json", action="store_true", help="追加一行 JSON")
        if name in ("pipe", "log", "all"):
            sp.add_argument("--scenarios", default="", help="逗号分隔的场景名")
        if name in ("orphan", "all"):
            sp.add_argument("--strategies", default="", help="逗号分隔的终止策略")

    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return EXIT_PRECOND
    if not hasattr(args, "scenarios"):
        args.scenarios = ""
    if not hasattr(args, "strategies"):
        args.strategies = ""
    if not hasattr(args, "json"):
        args.json = False
    fn = {"pipe": cmd_pipe, "log": cmd_log, "orphan": cmd_orphan,
          "all": cmd_all, "selftest": cmd_selftest}[args.cmd]
    return fn(args)


if __name__ == "__main__":
    sys.exit(main())
