#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""durable_write.py —— 「文件已保存」到底保存到哪一层？

四个层语义（每一层失败时进程都还说「成功」）：
  L0 buffered : 数据在用户态缓冲区，进程一死就没了
  L1 flushed  : 数据交给了内核，进程死不掉，但机器崩/断电可能还在页缓存
  L2 fsynced  : 数据落盘（这一层本工具不验证，见 §边界）
  L3 atomic   : 读者永远只能看到「旧全文」或「新全文」，看不到中间态

子命令：
  probe   量「进程被杀」与「并发读者」两类真实故障下的产物形态
  bench   量 flush / fsync / 原子替换 各自的成本
  selftest 自检（不需要网络、不需要额外依赖）

退出码：0 通过 / 2 有缺陷 / 3 零输入或参数非法 / 4 无效（没测到东西）/ 5 自检失败
纯标准库。
"""

import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import threading
import time

CHUNK = 3000
CHUNKS = 64
OLD_BYTE = b"A"
NEW_BYTE = b"B"
SMALL_BYTES = 3000
BIG_BYTES = 500_000


# ---------------------------------------------------------------- 分类

def classify(data: bytes, old: bytes, new: bytes) -> str:
    """把一个读到的字节串归到 OLD / NEW / TORN 三档之一。

    TORN 的定义是「既不是完整的旧内容，也不是完整的新内容」。
    这里刻意不做「前缀相同就算旧」之类的宽松判定：读者拿到的是一份
    承诺可解析的产物（JSON/CSV/图片），半份就是坏文件。
    """
    if data == old:
        return "OLD"
    if data == new:
        return "NEW"
    return "TORN"


def torn_detail(data: bytes, new_byte: bytes) -> dict:
    """残缺文件长什么样：长度、以及新内容占了多少。"""
    return {
        "size": len(data),
        "new_bytes": data.count(new_byte),
        "sha": hashlib.sha256(data).hexdigest()[:12],
    }


# ---------------------------------------------------------------- 子进程侧

def child_main(argv):
    """被父进程启动、并在写到一半时被 kill 的一方。

    用法：durable_write.py _child <mode> <path> [chunks] [chunk_bytes]
    """
    mode, path = argv[0], argv[1]
    chunks = int(argv[2]) if len(argv) > 2 else CHUNKS
    chunk_bytes = int(argv[3]) if len(argv) > 3 else CHUNK
    payload = NEW_BYTE * chunk_bytes

    if mode == "small_noclose":
        # 写一小段就在 with 内部硬退出：用户态缓冲区随进程消失
        f = open(path, "wb")
        f.write(payload)
        os._exit(0)  # 注意：不走 with 出口，不 close、不 flush

    if mode == "big_noclose":
        # 写一大段再硬退出：已经推给内核的块会留下
        f = open(path, "wb")
        for _ in range(chunks):
            f.write(payload)
        os._exit(0)

    if mode == "big_flush_noclose":
        f = open(path, "wb")
        for _ in range(chunks):
            f.write(payload)
        f.flush()
        os._exit(0)

    if mode == "naive":
        # 直接覆盖目标路径：truncate 立刻生效，之后是一段可见的空窗
        with open(path, "wb") as f:
            for _ in range(chunks):
                f.write(payload)
                f.flush()
                time.sleep(0.004)
        os._exit(0)

    if mode == "atomic":
        # 同目录临时文件 + fsync + 原子替换
        tmp = "%s.tmp.%d" % (path, os.getpid())
        with open(tmp, "wb") as f:
            for _ in range(chunks):
                f.write(payload)
                f.flush()
                time.sleep(0.004)
            os.fsync(f.fileno())
        os.replace(tmp, path)
        os._exit(0)

    sys.stderr.write("unknown child mode: %s\n" % mode)
    os._exit(9)


# ---------------------------------------------------------------- 父进程侧

def _run_child(mode, path, chunks=CHUNKS, chunk_bytes=CHUNK):
    return subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "_child", mode, path,
         str(chunks), str(chunk_bytes)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )


def _write_old(path, size):
    with open(path, "wb") as f:
        f.write(OLD_BYTE * size)
    return OLD_BYTE * size


def _kill_after(proc, delay):
    time.sleep(delay)
    proc.kill()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass


def scenario_crash_buffered(workdir, runs=6):
    """L0 层：进程硬退出，文件里有多少字节？

    small_noclose: 只写 3000 B（小于默认 8 KiB 缓冲）→ 期望 0 字节
    big_noclose  : 写 192000 B 不 flush   → 期望只剩最后一段没推出去之前的量
    """
    out = {"small_noclose": [], "big_noclose": [], "big_flush_noclose": []}
    for mode, target in (("small_noclose", "small.bin"),
                         ("big_noclose", "big.bin"),
                         ("big_flush_noclose", "bigflush.bin")):
        for _ in range(runs):
            p = os.path.join(workdir, target)
            if os.path.exists(p):
                os.remove(p)
            proc = _run_child(mode, p)
            proc.communicate(timeout=60)
            size = os.path.getsize(p) if os.path.exists(p) else -1
            out[mode].append(size)
    return out


def scenario_kill_mid_write(workdir, mode, runs=20, chunks=CHUNKS):
    """写到一半被杀：目标路径最终留下什么？"""
    results = []
    target = os.path.join(workdir, "state.json")
    old = _write_old(target, chunks * CHUNK)
    new = NEW_BYTE * (chunks * CHUNK)
    for i in range(runs):
        # 每次杀在不同深度：从 20 ms 起，每轮 +10 ms（写满约 64*4=256 ms）
        _write_old(target, chunks * CHUNK)
        leftovers_before = set(os.listdir(workdir))
        proc = _run_child(mode, target, chunks=chunks)
        delay = 0.02 + (i % 20) * 0.010
        _kill_after(proc, delay)
        with open(target, "rb") as f:
            data = f.read()
        verdict = classify(data, old, new)
        detail = torn_detail(data, NEW_BYTE)
        leftover = sorted(set(os.listdir(workdir)) - leftovers_before)
        results.append({"verdict": verdict, "delay_ms": int(delay * 1000),
                        "size": detail["size"], "new_bytes": detail["new_bytes"],
                        "leftover": leftover})
        for name in leftover:
            try:
                os.remove(os.path.join(workdir, name))
            except OSError:
                pass
    counts = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    leftover_runs = sum(1 for r in results if r["leftover"])
    return {"mode": mode, "runs": runs, "counts": counts,
            "runs_with_leftover": leftover_runs,
            "details": results}


def scenario_concurrent_reader(workdir, mode, polls=4000, chunks=CHUNKS):
    """并发读者：写的过程中去读，能读到多少次「既非旧也非新」？"""
    target = os.path.join(workdir, "report.json")
    old = _write_old(target, chunks * CHUNK)
    new = NEW_BYTE * (chunks * CHUNK)
    proc = _run_child(mode, target, chunks=chunks)
    seen = {"OLD": 0, "NEW": 0, "TORN": 0}
    errors = 0
    torn_sizes = []
    t0 = time.time()
    n = 0
    while n < polls and proc.poll() is None:
        try:
            with open(target, "rb") as f:
                data = f.read()
        except OSError:
            errors += 1
            n += 1
            continue
        v = classify(data, old, new)
        seen[v] += 1
        if v == "TORN":
            torn_sizes.append(len(data))
        n += 1
    proc.communicate(timeout=60)
    elapsed = round(time.time() - t0, 3)
    return {"mode": mode, "polls": n, "seen": seen, "read_errors": errors,
            "torn_size_min": min(torn_sizes) if torn_sizes else None,
            "torn_size_max": max(torn_sizes) if torn_sizes else None,
            "elapsed_s": elapsed}


def scenario_replace_with_open_handle(workdir, runs=10):
    """Windows 特有的第三类失败：读者开着句柄时，原子替换能不能落地？"""
    target = os.path.join(workdir, "shared.json")
    _write_old(target, 4096)
    blocked = 0
    ok = 0
    detail = []
    for _ in range(runs):
        tmp = target + ".swap"
        with open(tmp, "wb") as f:
            f.write(b"X" * 4096)
            f.flush()
            os.fsync(f.fileno())
        holder = open(target, "rb")
        try:
            holder.read(16)
            try:
                os.replace(tmp, target)
                ok += 1
                detail.append("replace_ok")
            except OSError as exc:
                blocked += 1
                detail.append(type(exc).__name__)
        finally:
            holder.close()
        # 清掉可能残留的临时文件
        if os.path.exists(tmp):
            os.remove(tmp)
        _write_old(target, 4096)
    return {"runs": runs, "replace_ok": ok, "replace_blocked": blocked,
            "platform": sys.platform, "detail": detail}


def scenario_bench(workdir, iters=300, size=4096):
    """四层语义各自的成本（同一块盘、同一个进程）。"""
    target = os.path.join(workdir, "bench.bin")
    payload = b"z" * size
    variants = {}

    def timed(fn, label):
        samples = []
        for _ in range(iters):
            t = time.perf_counter()
            fn()
            samples.append((time.perf_counter() - t) * 1e6)
        variants[label] = {
            "p50_us": round(statistics.median(samples), 1),
            "mean_us": round(sum(samples) / len(samples), 1),
            "p95_us": round(sorted(samples)[int(len(samples) * 0.95) - 1], 1),
        }

    def write_only():
        with open(target, "wb") as f:
            f.write(payload)

    def write_flush():
        with open(target, "wb") as f:
            f.write(payload)
            f.flush()

    def write_fsync():
        with open(target, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())

    def write_atomic():
        tmp = target + ".t"
        with open(tmp, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)

    timed(write_only, "write_only")
    timed(write_flush, "write+flush")
    timed(write_fsync, "write+flush+fsync")
    timed(write_atomic, "atomic(tmp+fsync+replace)")

    base = variants["write_only"]["p50_us"]
    for label in variants:
        variants[label]["x_vs_write_only"] = round(variants[label]["p50_us"] / base, 2)
    try:
        os.remove(target)
    except OSError:
        pass
    return {"iters": iters, "size_bytes": size, "variants": variants}


def scenario_startup_latency(workdir, runs=10):
    """校准用：从 spawn 到「第一块真的碰了目标文件」要多久？

    如果这个值接近 kill 延迟，那么一部分「被 kill 后文件还是旧的」不是
    「写盘安全」，而是**进程还没走到写那一步**。
    """
    target = os.path.join(workdir, "latency.bin")
    lat = []
    for _ in range(runs):
        _write_old(target, CHUNK * CHUNKS)
        base = os.path.getsize(target)
        proc = _run_child("naive", target, chunks=CHUNKS)
        t0 = time.perf_counter()
        touched = None
        while proc.poll() is None:
            try:
                if os.path.getsize(target) != base:
                    touched = (time.perf_counter() - t0) * 1000
                    break
            except OSError:
                pass
            time.sleep(0.001)
        proc.kill()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        if touched is not None:
            lat.append(round(touched, 1))
    return {"runs": runs, "measured": len(lat), "lat_ms": lat,
            "min_ms": min(lat) if lat else None,
            "max_ms": max(lat) if lat else None}


def cmd_probe(args):
    workdir = args.workdir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "_work")
    os.makedirs(workdir, exist_ok=True)
    report = {
        "when": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "workdir": workdir,
    }

    print("== L0 缓冲层：硬退出后文件里剩下多少 ==")
    buffered = scenario_crash_buffered(workdir, runs=args.crash_runs)
    total_small = SMALL_BYTES
    total_big = CHUNK * CHUNKS
    for k, v in buffered.items():
        print("  %-18s sizes=%s" % (k, v))
    report["buffered"] = {"runs": buffered, "expected_small": total_small,
                          "expected_big": total_big}

    print("\n== 写到一半被杀（%d 轮 × 2 种写法）==" % args.runs)
    naive = scenario_kill_mid_write(workdir, "naive", runs=args.runs)
    atomic = scenario_kill_mid_write(workdir, "atomic", runs=args.runs)
    for r in (naive, atomic):
        print("  %-7s %s  leftover_runs=%d" % (r["mode"], r["counts"], r["runs_with_leftover"]))
    report["kill_mid_write"] = {"naive": naive, "atomic": atomic}

    print("\n== 并发读者（写的同时读）==")
    rd_naive = scenario_concurrent_reader(workdir, "naive", polls=args.polls)
    rd_atomic = scenario_concurrent_reader(workdir, "atomic", polls=args.polls)
    for r in (rd_naive, rd_atomic):
        print("  %-7s polls=%d seen=%s errors=%d torn_size=%s..%s"
              % (r["mode"], r["polls"], r["seen"], r["read_errors"],
                 r["torn_size_min"], r["torn_size_max"]))
    report["concurrent_reader"] = {"naive": rd_naive, "atomic": rd_atomic}

    print("\n== 读者开着句柄时的原子替换 ==")
    h = scenario_replace_with_open_handle(workdir, runs=args.handle_runs)
    print("  platform=%s ok=%d blocked=%d %s"
          % (h["platform"], h["replace_ok"], h["replace_blocked"], h["detail"]))
    report["replace_with_open_handle"] = h

    print("\n== 校准：spawn 到第一块落盘用多久（解释上面的 OLD 计数）==")
    lat = scenario_startup_latency(workdir, runs=args.crash_runs + 2)
    print("  measured=%d/%d lat_ms=%s" % (lat["measured"], lat["runs"], lat["lat_ms"]))
    report["startup_latency"] = lat

    clean = True
    if report["kill_mid_write"]["naive"]["counts"].get("TORN"):
        clean = False
    if report["concurrent_reader"]["naive"]["seen"].get("TORN"):
        clean = False
    report["verdict"] = "CLEAN" if clean else "DEFECTS_OBSERVED"
    print("\n判定: %s" % report["verdict"])

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("报告已写入 %s" % args.out)
    shutil.rmtree(workdir, ignore_errors=True)
    return 0 if clean else 2


def cmd_bench(args):
    workdir = args.workdir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "_bench")
    os.makedirs(workdir, exist_ok=True)
    res = scenario_bench(workdir, iters=args.iters, size=args.size)
    print("bench: %d 次 × %d B  (%s)" % (res["iters"], res["size_bytes"], sys.platform))
    for label, v in res["variants"].items():
        print("  %-28s p50=%9.1f us  mean=%9.1f us  p95=%9.1f us  %5.2fx"
              % (label, v["p50_us"], v["mean_us"], v["p95_us"], v["x_vs_write_only"]))
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        print("报告已写入 %s" % args.out)
    shutil.rmtree(workdir, ignore_errors=True)
    return 0


# ---------------------------------------------------------------- 自检

def cmd_selftest(_args):
    checks = []

    def chk(name, cond, info=""):
        checks.append((name, bool(cond), info))

    # 1. 分类器
    old, new = b"A" * 100, b"B" * 100
    chk("classify OLD", classify(old, old, new) == "OLD")
    chk("classify NEW", classify(new, old, new) == "NEW")
    chk("classify 空文件是 TORN 不是 OLD",
        classify(b"", old, new) == "TORN")
    chk("classify 前缀相同但短一截仍是 TORN",
        classify(new[:-1], old, new) == "TORN")
    chk("classify 超长尾部多余也是 TORN",
        classify(new + b"B", old, new) == "TORN")
    d = torn_detail(b"BBBB", b"B")
    chk("torn_detail 计数", d["new_bytes"] == 4 and d["size"] == 4)

    # 2. L0：小写入不 flush 硬退出 → 0 字节（确定性行为）
    work = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_st")
    os.makedirs(work, exist_ok=True)
    try:
        p = os.path.join(work, "s.bin")
        if os.path.exists(p):
            os.remove(p)
        proc = _run_child("small_noclose", p)
        proc.communicate(timeout=60)
        size = os.path.getsize(p) if os.path.exists(p) else -1
        chk("小写不 flush 硬退出 → 文件 0 字节", size == 0, "size=%d" % size)

        p2 = os.path.join(work, "b.bin")
        if os.path.exists(p2):
            os.remove(p2)
        proc = _run_child("big_noclose", p2)
        proc.communicate(timeout=60)
        size2 = os.path.getsize(p2) if os.path.exists(p2) else -1
        chk("大写不 flush 硬退出 → 部分落地（0 < size < 全额）",
            0 < size2 < CHUNK * CHUNKS, "size=%d/%d" % (size2, CHUNK * CHUNKS))

        p3 = os.path.join(work, "bf.bin")
        if os.path.exists(p3):
            os.remove(p3)
        proc = _run_child("big_flush_noclose", p3)
        proc.communicate(timeout=60)
        size3 = os.path.getsize(p3) if os.path.exists(p3) else -1
        chk("大写 + flush 硬退出 → 全额落地", size3 == CHUNK * CHUNKS,
            "size=%d" % size3)

        # 3. kill 中途：原子写不允许出现 TORN（3 轮，延迟落在写过程中）
        target = os.path.join(work, "state.json")
        oldc = _write_old(target, CHUNK * CHUNKS)
        newc = NEW_BYTE * (CHUNK * CHUNKS)
        verdicts = []
        for delay in (0.03, 0.08, 0.13):
            _write_old(target, CHUNK * CHUNKS)
            proc = _run_child("atomic", target)
            _kill_after(proc, delay)
            with open(target, "rb") as f:
                verdicts.append(classify(f.read(), oldc, newc))
        chk("原子写被杀 3 次全部读成 OLD/NEW", set(verdicts) <= {"OLD", "NEW"},
            str(verdicts))

        # 4. 读者持句柄时替换的平台语义
        hp = os.path.join(work, "h.bin")
        _write_old(hp, 4096)
        tmp = hp + ".swap"
        with open(tmp, "wb") as f:
            f.write(b"X" * 4096)
        holder = open(hp, "rb")
        try:
            holder.read(1)
            try:
                os.replace(tmp, hp)
                replaced = True
            except OSError:
                replaced = False
        finally:
            holder.close()
        if sys.platform.startswith("win"):
            chk("Windows: 读者持句柄时 os.replace 被拒", replaced is False,
                "replaced=%s" % replaced)
        else:
            chk("POSIX: 读者持句柄时 os.replace 成功", replaced is True,
                "replaced=%s" % replaced)

        # 5. bench 冒烟
        b = scenario_bench(work, iters=5, size=512)
        chk("bench 四个变体都有读数",
            len(b["variants"]) == 4 and all(v["p50_us"] > 0 for v in b["variants"].values()))
        chk("fsync 变体不慢于纯写（同一块盘上应当更慢或相当）",
            b["variants"]["write+flush+fsync"]["p50_us"] >=
            b["variants"]["write_only"]["p50_us"] * 0.5, str(b["variants"]))

        # 6. 零输入与非法参数必须另有退出码
        rc_zero = subprocess.call([sys.executable, os.path.abspath(__file__), "probe",
                                   "--runs", "0"], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        chk("probe --runs 0 → 退出码 3", rc_zero == 3, "rc=%d" % rc_zero)
        rc_child = subprocess.call([sys.executable, os.path.abspath(__file__), "_child",
                                    "nope", os.path.join(work, "x")],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        chk("未知子进程模式 → 退出码 9", rc_child == 9, "rc=%d" % rc_child)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    passed = sum(1 for _, ok, _ in checks if ok)
    for name, ok, info in checks:
        print("%s %s %s" % ("PASS" if ok else "FAIL", name, ("| " + info) if info else ""))
    print("\n%d/%d 通过" % (passed, len(checks)))
    return 0 if passed == len(checks) else 5


# ---------------------------------------------------------------- 入口

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "_child":
        child_main(argv[1:])
        return 0

    ap = argparse.ArgumentParser(description="写盘语义探针：probe / bench / selftest")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("probe", help="量进程被杀与并发读者下的产物形态")
    p.add_argument("--runs", type=int, default=20)
    p.add_argument("--crash-runs", type=int, default=6)
    p.add_argument("--polls", type=int, default=4000)
    p.add_argument("--handle-runs", type=int, default=10)
    p.add_argument("--workdir", default=None)
    p.add_argument("--out", default=None)

    b = sub.add_parser("bench", help="量 flush/fsync/替换 的代价")
    b.add_argument("--iters", type=int, default=300)
    b.add_argument("--size", type=int, default=4096)
    b.add_argument("--workdir", default=None)
    b.add_argument("--out", default=None)

    sub.add_parser("selftest", help="自检")

    args = ap.parse_args(argv)
    if args.cmd == "probe":
        if args.runs <= 0 or args.polls <= 0:
            print("零输入：--runs/--polls 必须 > 0（没测量不等于干净）", file=sys.stderr)
            return 3
        return cmd_probe(args)
    if args.cmd == "bench":
        if args.iters <= 0 or args.size <= 0:
            print("零输入：--iters/--size 必须 > 0", file=sys.stderr)
            return 3
        return cmd_bench(args)
    if args.cmd == "selftest":
        return cmd_selftest(args)
    ap.print_help()
    return 3


if __name__ == "__main__":
    sys.exit(main())
