#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""shared_state_probe.py — 多写者共享状态的丢更新实测器。

量一件事：N 个进程各自 read-modify-write 同一份状态，最后落在盘上是几个。

六种写法：
  naive    读 json -> 改 -> 写回（最朴素，也是绝大多数 Agent 状态文件的写法）
  replace  读 json -> 改 -> 写临时文件 + os.replace（原子写；不残缺但仍然丢更新）
  flock    msvcrt 字节范围锁（内核锁，进程被杀时自动释放）
  xlock    O_CREAT|O_EXCL 锁文件（进程被杀时锁文件留在盘上）
  sqlite   sqlite3 BEGIN IMMEDIATE / UPDATE / COMMIT
  append   每行一次 O_APPEND 追加（量行级原子性，不量计数）

子命令：
  race    --mode M --procs N --n K      跑一轮，打印 JSON
  crash   --mode flock|xlock            杀掉持锁者，量下一个写者还能不能拿到锁
  all                                    六种模式全跑一遍
  selftest                               纯本地断言，不联网

退出码：0 声明与读数相符 / 2 有模式与声明不符 / 3 零输入或参数非法 / 5 自检失败
纯标准库。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

EXIT_OK, EXIT_MISMATCH, EXIT_PRECONDITION, EXIT_SELFTEST = 0, 2, 3, 5

MODES = ("naive", "replace", "flock", "xlock", "sqlite", "append", "append_raw")
# 这些模式的正确结果是可以预先算出来的（期望值 = procs * n）
EXACT_MODES = ("flock", "xlock", "sqlite")


# ---------------------------------------------------------------- 状态文件读写

def read_counter(path: str) -> int:
    with open(path, "r", encoding="utf-8") as fh:
        return int(json.load(fh)["n"])


def write_counter_direct(path: str, n: int) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"n": n}, fh)


def write_counter_atomic(path: str, n: int) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"n": n}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ---------------------------------------------------------------- 两种锁

class Flock:
    """msvcrt 字节范围锁：内核对象，句柄关闭/进程死亡即释放。"""

    def __init__(self, path: str):
        self.path = path
        self.fh = None

    def __enter__(self):
        import msvcrt
        self.fh = open(self.path, "a+b")
        msvcrt.locking(self.fh.fileno(), msvcrt.LK_LOCK, 1)
        return self

    def __exit__(self, *exc):
        import msvcrt
        try:
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            self.fh.close()
        return False


class XLock:
    """锁文件：O_CREAT|O_EXCL 原子创建，靠删除释放。"""

    def __init__(self, path: str, timeout: float = 30.0, spin: float = 0.002,
                 strict: bool = False):
        self.path = path
        self.timeout = timeout
        self.spin = spin
        self.strict = strict          # True: 把 PermissionError 当致命（复现默认写法的丢更新）
        self.waited = 0.0

    def __enter__(self):
        t0 = time.perf_counter()
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.waited = time.perf_counter() - t0
                return self
            except PermissionError:
                if self.strict:
                    raise
                if time.perf_counter() - t0 > self.timeout:
                    self.waited = time.perf_counter() - t0
                    raise TimeoutError(f"lockfile busy > {self.timeout}s: {self.path}")
                time.sleep(self.spin)
            except FileExistsError:
                # Windows 上目标文件处于 delete-pending 时，CREATE_NEW 返回的是
                # ERROR_ACCESS_DENIED（PermissionError 13）而不是 ERROR_FILE_EXISTS，
                # 实测 2/9 轮会走这条路。当"忙"处理，当"致命"处理就是丢一次更新。
                if time.perf_counter() - t0 > self.timeout:
                    self.waited = time.perf_counter() - t0
                    raise TimeoutError(f"lockfile busy > {self.timeout}s: {self.path}")
                time.sleep(self.spin)

    def __exit__(self, *exc):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            # 释放阶段的失败必须和"临界区里的失败"分开记账，否则读成同一件事
            raise RuntimeError(
                f"xlock-release winerror={getattr(exc, 'winerror', None)} "
                f"errno={getattr(exc, 'errno', None)}") from exc
        return False


# ---------------------------------------------------------------- 单个写者

def err_key(exc: BaseException) -> str:
    name = type(exc).__name__
    we = getattr(exc, "winerror", None)
    en = getattr(exc, "errno", None)
    if we:
        return f"{name} winerror={we} errno={en}"
    if en:
        return f"{name} errno={en}"
    return name


def locked_rmw(counter: str, delay: float, retry: int) -> None:
    """临界区内的读-改-写；retry>0 时对 PermissionError 做 5ms 退避重试。"""
    last = None
    for attempt in range(retry + 1):
        try:
            cur = read_counter(counter)
            if delay:
                time.sleep(delay)
            write_counter_direct(counter, cur + 1)
            return
        except PermissionError as exc:
            last = exc
            if attempt < retry:
                time.sleep(0.005)
    raise last


def worker(mode: str, workdir: str, n: int, sleep_ms: float, wid: int,
           retry: int = 0, strict: bool = False) -> dict:
    counter = os.path.join(workdir, "counter.json")
    lockp = os.path.join(workdir, "state.lock")
    dbp = os.path.join(workdir, "state.db")
    logp = os.path.join(workdir, "append.log")
    delay = sleep_ms / 1000.0
    errs = {}
    done = 0
    t0 = time.perf_counter()

    trace_sample = []

    def note(exc):
        k = err_key(exc)
        errs[k] = errs.get(k, 0) + 1
        if not trace_sample:
            import traceback
            trace_sample.extend(traceback.format_exc().strip().splitlines()[-2:])

    if mode == "sqlite":
        con = sqlite3.connect(dbp, timeout=5.0, isolation_level=None)
        con.execute("PRAGMA busy_timeout=5000")
        for _ in range(n):
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute("SELECT n FROM counter").fetchone()
                cur = (row[0] if row else 0) + 1
                if delay:
                    time.sleep(delay)
                con.execute("INSERT INTO counter(n) VALUES(?)" if row is None
                            else "UPDATE counter SET n=?", (cur,))
                con.execute("COMMIT")
                done += 1
            except sqlite3.OperationalError as exc:
                note(exc)
                try:
                    con.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
        con.close()
        return {"done": done, "errors": sum(errs.values()), "error_kinds": errs,
                "seconds": time.perf_counter() - t0}

    if mode == "append":
        for i in range(n):
            with open(logp, "a", encoding="utf-8", newline="") as fh:
                fh.write(("%d %06d " % (wid, i)) + "x" * 180 + "\n")
            done += 1
        return {"done": done, "errors": 0, "error_kinds": errs,
                "seconds": time.perf_counter() - t0}

    if mode == "append_raw":
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
        for i in range(n):
            fd = os.open(logp, flags, 0o666)
            try:
                os.write(fd, (("%d %06d " % (wid, i)) + "x" * 180 + "\n").encode())
            finally:
                os.close(fd)
            done += 1
        return {"done": done, "errors": 0, "error_kinds": errs,
                "seconds": time.perf_counter() - t0}

    for _ in range(n):
        ctx = None
        if mode == "flock":
            ctx = Flock(lockp)
        elif mode == "xlock":
            ctx = XLock(lockp, timeout=30.0, strict=strict)
        try:
            if ctx is None:
                cur = read_counter(counter)
                if delay:
                    time.sleep(delay)
                if mode == "replace":
                    write_counter_atomic(counter, cur + 1)
                else:
                    write_counter_direct(counter, cur + 1)
            else:
                with ctx:
                    locked_rmw(counter, delay, retry)
            done += 1
        except Exception as exc:      # 读残缺 JSON / 替换被拒 / 锁超时
            note(exc)
    return {"done": done, "errors": sum(errs.values()), "error_kinds": errs,
            "trace_sample": trace_sample, "seconds": time.perf_counter() - t0}


def crash_worker(mode: str, workdir: str, hold_s: float) -> None:
    """拿到锁之后一直握着不放手，等着被外部杀掉。"""
    counter = os.path.join(workdir, "counter.json")
    lockp = os.path.join(workdir, "state.lock")
    ctx = Flock(lockp) if mode == "flock" else XLock(lockp, timeout=1.0)
    with ctx:
        cur = read_counter(counter)
        time.sleep(0.2)
        write_counter_direct(counter, cur + 1)
        print("LOCKED", flush=True)
        time.sleep(hold_s)


# ---------------------------------------------------------------- 编排

def run_race(mode: str, procs: int, n: int, sleep_ms: float, retry: int = 0,
             strict: bool = False) -> dict:
    workdir = tempfile.mkdtemp(prefix="lockstate_")
    counter = os.path.join(workdir, "counter.json")
    write_counter_direct(counter, 0)
    if mode == "sqlite":
        con = sqlite3.connect(os.path.join(workdir, "state.db"))
        con.execute("CREATE TABLE counter(n INTEGER)")
        con.commit()
        con.close()
    t0 = time.perf_counter()
    popen = []
    base = [sys.executable, os.path.abspath(__file__), "race",
            "--mode", mode, "--procs", "1", "--n", str(n), "--sleep", str(sleep_ms),
            "--retry", str(retry), "--workdir", workdir, "--worker"] + (
               ["--strict-xlock"] if strict else [])
    for i in range(procs):
        popen.append(subprocess.Popen(base + ["--wid", str(i)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
    stats = []
    for p in popen:
        out, err = p.communicate(timeout=600)
        try:
            stats.append(json.loads(out.strip().splitlines()[-1]))
        except Exception:
            stats.append({"done": 0, "errors": 1, "seconds": 0.0, "stderr": err[-200:]})
    seconds = time.perf_counter() - t0

    kinds = {}
    for st in stats:
        for k, v in (st.get("error_kinds") or {}).items():
            kinds[k] = kinds.get(k, 0) + v
    result = {"mode": mode, "procs": procs, "n": n, "sleep_ms": sleep_ms, "retry": retry,
              "strict_xlock": strict,
              "expected": procs * n, "seconds": round(seconds, 3),
              "error_kinds": kinds, "workers": stats}
    if mode.startswith("append"):
        lines = 0
        bad = 0
        seen = set()
        dup = 0
        pattern = re.compile(r"^(\d+) (\d{6}) x{180}$")
        with open(os.path.join(workdir, "append.log"), "r", encoding="utf-8",
                  errors="replace") as fh:
            for raw in fh:
                lines += 1
                m = pattern.match(raw.rstrip("\n"))
                if not m:
                    bad += 1
                    continue
                key = (m.group(1), m.group(2))
                if key in seen:
                    dup += 1
                seen.add(key)
        result.update({"lines": lines, "torn_or_bad_lines": bad, "duplicate_lines": dup,
                       "unique_lines": len(seen)})
    elif mode == "sqlite":
        con = sqlite3.connect(os.path.join(workdir, "state.db"))
        row = con.execute("SELECT n FROM counter").fetchone()
        con.close()
        result["final"] = (row[0] if row else 0)
        result["lost"] = result["expected"] - result["final"]
        result["errors"] = sum(s.get("errors", 0) for s in stats)
    else:
        result["final"] = read_counter(os.path.join(workdir, "counter.json"))
        result["lost"] = result["expected"] - result["final"]
        result["errors"] = sum(s.get("errors", 0) for s in stats)
    shutil.rmtree(workdir, ignore_errors=True)
    return result


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_crash(mode: str, hold_s: float = 20.0, wait_s: float = 6.0) -> dict:
    """持锁进程被杀之后：内核锁 vs 锁文件，下一个写者等多久。"""
    workdir = tempfile.mkdtemp(prefix="lockcrash_")
    counter = os.path.join(workdir, "counter.json")
    lockp = os.path.join(workdir, "state.lock")
    write_counter_direct(counter, 0)
    child = subprocess.Popen([sys.executable, os.path.abspath(__file__), "crash",
                              "--mode", mode, "--hold", str(hold_s),
                              "--workdir", workdir],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    line = child.stdout.readline()
    got_lock = line.strip() == "LOCKED"
    killed_at = time.perf_counter()
    kill_tree(child.pid)
    child.wait(timeout=30)
    leftover = os.path.exists(lockp)

    acquired = False
    waited = None
    err = None
    t0 = time.perf_counter()
    try:
        if mode == "flock":
            with Flock(lockp):
                acquired = True
                waited = time.perf_counter() - t0
        else:
            with XLock(lockp, timeout=wait_s):
                acquired = True
                waited = time.perf_counter() - t0
    except TimeoutError as exc:
        waited = time.perf_counter() - t0
        err = str(exc)
    os.remove(lockp) if os.path.exists(lockp) else None
    shutil.rmtree(workdir, ignore_errors=True)
    return {"mode": mode, "holder_had_lock": got_lock,
            "killed_at_s": round(killed_at - killed_at, 3),
            "lockfile_left_behind": leftover,
            "next_writer_acquired": acquired,
            "next_writer_wait_s": None if waited is None else round(waited, 3),
            "error": err}


# ---------------------------------------------------------------- 自检

def selftest() -> int:
    checks = []

    def ck(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    tmp = tempfile.mkdtemp(prefix="lockst_")
    try:
        p = os.path.join(tmp, "c.json")
        write_counter_direct(p, 7)
        ck("read_counter 读回 7", read_counter(p) == 7)
        write_counter_atomic(p, 9)
        ck("原子写读回 9", read_counter(p) == 9)
        ck("原子写不留 tmp", not os.path.exists(p + ".tmp"))

        lp = os.path.join(tmp, "s.lock")
        with Flock(lp):
            ck("flock 期间句柄打开", os.path.exists(lp))
        lpx = os.path.join(tmp, "sx.lock")
        with XLock(lpx, timeout=1.0):
            ck("xlock 期间锁文件存在", os.path.exists(lpx))
            try:
                with XLock(lpx, timeout=0.05):
                    ck("同进程嵌套 xlock 超时", False, "嵌套竟然拿到了")
            except TimeoutError:
                ck("同进程嵌套 xlock 超时", True)
        ck("xlock 退出后锁文件消失", not os.path.exists(lpx))

        # 小规模真实并发：锁模式必须精确，朴素模式不可能超过期望值
        for mode in ("flock", "xlock"):
            r = run_race(mode, procs=2, n=15, sleep_ms=1)
            ck(f"{mode} 15x2 == 30", r["final"] == 30, f"final={r['final']}")
            ck(f"{mode} lost == 0", r["lost"] == 0, f"lost={r['lost']}")
        r = run_race("naive", procs=2, n=15, sleep_ms=1)
        ck("naive 不会凭空多出条数", r["final"] <= 30, f"final={r['final']}")
        ck("naive lost >= 0", r["lost"] >= 0, f"lost={r['lost']}")

        # 零输入不是干净输入：不存在的状态文件必须抛，不能静默返回 0
        try:
            read_counter(os.path.join(tmp, "nope.json"))
            ck("缺文件报错而非返回 0", False)
        except FileNotFoundError:
            ck("缺文件报错而非返回 0", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    bad = [c for c in checks if not c[1]]
    for name, ok, detail in checks:
        print(("PASS  " if ok else "FAIL  ") + name + (("  " + detail) if detail else ""))
    print(f"\nselftest: {len(checks) - len(bad)}/{len(checks)}")
    return EXIT_OK if not bad else EXIT_SELFTEST


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="多写者共享状态丢更新实测器")
    ap.add_argument("cmd", choices=["race", "crash", "all", "selftest"])
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--procs", type=int, default=2)
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--sleep", type=float, default=2.0, help="临界区内 sleep 毫秒")
    ap.add_argument("--hold", type=float, default=20.0)
    ap.add_argument("--retry", type=int, default=0, help="临界区内 PermissionError 重试次数")
    ap.add_argument("--strict-xlock", dest="strict_xlock", action="store_true",
                    help="锁文件创建遇 PermissionError 视为致命（复现丢更新）")
    ap.add_argument("--workdir")
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--wid", type=int, default=0)
    ap.add_argument("--json", help="把结果写到这个文件")
    args = ap.parse_args(argv)

    if args.cmd == "selftest":
        return selftest()

    if args.cmd == "race" and args.worker:
        if not args.workdir or not args.mode:
            print("worker 需要 --mode 与 --workdir", file=sys.stderr)
            return EXIT_PRECONDITION
        print(json.dumps(worker(args.mode, args.workdir, args.n, args.sleep, args.wid,
                                args.retry, args.strict_xlock)))
        return EXIT_OK

    if args.cmd == "crash":
        if not args.mode or args.mode not in ("flock", "xlock"):
            print("crash 只支持 --mode flock|xlock", file=sys.stderr)
            return EXIT_PRECONDITION
        if not args.workdir:
            print("crash 需要 --workdir", file=sys.stderr)
            return EXIT_PRECONDITION
        crash_worker(args.mode, args.workdir, args.hold)
        return EXIT_OK

    modes = MODES if args.cmd == "all" else ((args.mode,) if args.mode else ())
    if not modes:
        print("零输入：--mode 或 all 必须给一个", file=sys.stderr)
        return EXIT_PRECONDITION
    if args.procs < 1 or args.n < 1:
        print("零输入：--procs 与 --n 必须 >= 1", file=sys.stderr)
        return EXIT_PRECONDITION

    results = []
    for mode in modes:
        r = run_race(mode, args.procs, args.n, args.sleep, args.retry, args.strict_xlock)
        results.append(r)
        if mode.startswith("append"):
            print(json.dumps(r, ensure_ascii=False))
        else:
            print(json.dumps({k: r[k] for k in ("mode", "procs", "n", "expected",
                                                "final", "lost", "errors", "seconds",
                                                "error_kinds")}, ensure_ascii=False))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=2)
        print(f"# 结果已写入 {args.json}")

    bad = [r for r in results if r["mode"] in EXACT_MODES and r["lost"] != 0]
    return EXIT_OK if not bad else EXIT_MISMATCH


if __name__ == "__main__":
    sys.exit(main())
