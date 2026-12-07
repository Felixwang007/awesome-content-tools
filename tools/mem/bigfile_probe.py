#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bigfile_probe.py — 量「读一个大文件要多少内存」的峰值工作集（Windows 可用）。

为什么需要它
------------
Agent 被要求「看一下这个日志」「总结这个 CSV」时，最自然的写法是
`path.read_text()` / `f.readlines()` / `subprocess.run(..., capture_output=True)`。
这三种写法都会把整个文件搬进内存，而且峰值远大于文件本身：
一份 120 MB 的日志，`readlines()` 的峰值是文件大小的数倍，
`text=True` 抓取子进程输出还要再复制一份解码后的字符串。

只报「跑成功了」看不出这件事——它成功了，只是顺带把机器拖到换页。
这个工具只做一件事：把「同一份文件、九种读法」的**峰值工作集**测出来。

判据（不依赖本机机器）
----------------------
* 峰值/文件大小 的比值 > 2 的读法，都不该在「文件大小未知」的入口里用；
* 流式读法（逐行、分块）的峰值应该基本不随文件变大而变大；
* 想按行/按模式数数的任务，不需要把内容变成 str。

用法
----
    python bigfile_probe.py gen    --out C:/tmp/big.log --mb 120
    python bigfile_probe.py bench  --file C:/tmp/big.log            # 九个读法逐个跑
    python bigfile_probe.py one    --file C:/tmp/big.log --mode iterate
    python bigfile_probe.py selftest                               # 4 MB 夹具断言

退出码：0 正常 / 2 用法或前置不满足 / 3 自检失败
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time

MB = 1024 * 1024

# ---------------------------------------------------------------- 内存读数


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_PSAPI = None


def _psapi():
    """绑定 psapi.GetProcessMemoryInfo。

    不用 ctypes.windll.* 的隐式绑定：GetCurrentProcess 的返回值是伪句柄 -1，
    隐式绑定下会被当成 32 位 int 零扩展成 0x00000000FFFFFFFF 传给 psapi，
    于是每一次调用都返回 0（GetProcessMemoryInfo failed）。必须显式声明
    restype=HANDLE，让 -1 以 64 位形式传下去。
    """
    global _PSAPI
    if _PSAPI is None:
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        ps = ctypes.WinDLL("psapi", use_last_error=True)
        ps.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        ps.GetProcessMemoryInfo.restype = wintypes.BOOL
        _PSAPI = (k32, ps)
    return _PSAPI


def _counters() -> _PROCESS_MEMORY_COUNTERS:
    k32, ps = _psapi()
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
    if not ps.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo failed")
    return pmc


def peak_rss() -> int:
    """本进程的峰值工作集（字节）。"""
    if os.name == "nt":
        return int(_counters().PeakWorkingSetSize)
    # POSIX 兜底：ru_maxrss 在 Linux 上是 KB，在 macOS 上是字节
    import resource

    v = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(v * 1024 if sys.platform.startswith("linux") else v)


def cur_rss() -> int:
    """当前工作集（用于拿基线；不从峰值里犯错扣掉）。"""
    if os.name == "nt":
        return int(_counters().WorkingSetSize)
    return peak_rss()


# ---------------------------------------------------------------- 生成夹具

_LEVELS = ("INFO", "WARN", "ERROR", "DEBUG")
_MSGS = (
    "请求完成 path=/api/v1/items 状态=200 耗时=12ms",
    "缓存未命中 key=user:8842 回源耗时=31ms",
    "重试第 2 次 上游 502 退避 1.5s",
    "写入落盘成功 文件=part-00042.parquet 大小=1048576",
    "校验和不匹配 期望=9f2c 实际=9f2d 已隔离",
)


def gen_log(path: str, mb: int, seed: int = 7) -> dict:
    """生成一份「像真的」的日志：每行定宽，中文 + ASCII 混合。"""
    target = mb * MB
    written = 0
    lines = 0
    t0 = time.time()
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        while written < target:
            buf = []
            for i in range(2000):
                n = lines + i
                ts = "2026-12-07T%02d:%02d:%02d.%03d" % (
                    n // 360000 % 24,
                    n // 6000 % 60,
                    n // 100 % 60,
                    n % 1000,
                )
                msg = _MSGS[(n + seed) % len(_MSGS)]
                buf.append(
                    "%s %s tid=%04d %s\n"
                    % (ts, _LEVELS[(n * 7 + seed) % 4], n % 97, msg)
                )
            chunk = "".join(buf)
            fh.write(chunk)
            written += len(chunk.encode("utf-8"))
            lines += len(buf)
    size = os.path.getsize(path)
    return {
        "path": path,
        "bytes": size,
        "lines": lines,
        "seconds": round(time.time() - t0, 2),
    }


def gen_json(path: str, mb: int, jsonl: bool = False) -> dict:
    """生成一个「像 API 分页响应」的 JSON（或同样内容的 JSONL）：每条记录 ~600 B。"""
    target = mb * MB
    t0 = time.time()
    n = 0
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        if not jsonl:
            fh.write('{"records":[\n')
        first = True
        written = 24
        while written < target:
            rec = {
                "id": n,
                "title": "条目 %d 的标题" % n,
                "status": "open" if n % 3 else "closed",
                "tags": ["alpha", "beta", "gamma"][: n % 4],
                "body": "这是一段正文，用来把单条记录撑到大约 0.6 KB 左右。" * 3,
                "updated_at": "2026-12-07T12:%02d:%02dZ" % (n // 60 % 60, n % 60),
            }
            line = ("" if (first or jsonl) else ",\n") + json.dumps(rec, ensure_ascii=False)
            if jsonl:
                line += "\n"
            first = False
            fh.write(line)
            written += len(line.encode("utf-8"))
            n += 1
        if not jsonl:
            fh.write("\n]}\n")
    return {"path": path, "bytes": os.path.getsize(path), "records": n,
            "seconds": round(time.time() - t0, 2)}


# ---------------------------------------------------------------- 九种读法

MODES = (
    "iterate",        # 逐行迭代（流式）
    "chunk_count",    # 分块二进制 + count(b"\n")（流式，不做解码）
    "readlines",      # f.readlines() -> list[str]
    "read_text",      # Path.read_text()
    "read_bytes",     # Path.read_bytes().decode()
    "splitlines",     # f.read().splitlines()
    "mmap_scan",      # mmap 分块 find/count（映射页算 RSS 但可回收）
    "capture_bytes",  # subprocess.run(capture_output=True, text=False)
    "capture_text",   # subprocess.run(capture_output=True, text=True)
    "json_load",      # json.loads(整个文件)
    "jsonl_stream",   # 逐行 json.loads（JSONL）
)


def run_mode(mode: str, path: str) -> dict:
    import mmap
    from pathlib import Path

    p = Path(path)
    base = cur_rss()
    t0 = time.perf_counter()
    out = {"mode": mode, "baseline": base}
    if mode == "iterate":
        n = 0
        with open(path, "r", encoding="utf-8") as fh:
            for _ in fh:
                n += 1
        out["result"] = n
    elif mode == "chunk_count":
        nl = 0
        with open(path, "rb") as fh:
            while True:
                b = fh.read(1 * MB)
                if not b:
                    break
                nl += b.count(b"\n")
        out["result"] = nl
    elif mode == "readlines":
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        out["result"] = len(lines)
        out["_hold"] = len(lines)
    elif mode == "read_text":
        s = p.read_text(encoding="utf-8")
        out["result"] = s.count("\n")
        out["_hold"] = len(s)
    elif mode == "read_bytes":
        s = p.read_bytes().decode("utf-8")
        out["result"] = s.count("\n")
        out["_hold"] = len(s)
    elif mode == "splitlines":
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        out["result"] = len(lines)
        out["_hold"] = len(lines)
    elif mode == "mmap_scan":
        nl = 0
        with open(path, "rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            step = 1 * MB
            for off in range(0, len(mm), step):
                nl += mm[off: off + step].count(b"\n")
            mm.close()
        out["result"] = nl
    elif mode in ("capture_bytes", "capture_text"):
        code = (
            "import shutil,sys;"
            "fh=open(sys.argv[1],'rb');"
            "shutil.copyfileobj(fh, sys.stdout.buffer)"
        )
        r = subprocess.run(
            [sys.executable, "-c", code, path],
            capture_output=True,
            text=(mode == "capture_text"),
        )
        payload = r.stdout
        out["result"] = len(payload)
        out["_hold"] = len(payload)
        del payload, r
    elif mode == "json_load":
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        out["result"] = len(doc.get("records", []))
        out["_hold"] = out["result"]
    elif mode == "jsonl_stream":
        n = 0
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                json.loads(line)
                n += 1
        out["result"] = n
    else:
        raise SystemExit("unknown mode: %s" % mode)

    out["seconds"] = round(time.perf_counter() - t0, 3)
    out["peak"] = peak_rss()
    return out


# ---------------------------------------------------------------- 子命令


def cmd_one(args) -> int:
    if not os.path.exists(args.file):
        print(json.dumps({"error": "file not found", "file": args.file}, ensure_ascii=False))
        return 2
    print(json.dumps(run_mode(args.mode, args.file), ensure_ascii=False))
    return 0


def cmd_bench(args) -> int:
    if not os.path.exists(args.file):
        print("file not found: %s" % args.file)
        return 2
    size = os.path.getsize(args.file)
    modes = args.modes.split(",") if args.modes else list(MODES)
    rows = []
    for m in modes:
        r = subprocess.run(
            [sys.executable, os.path.abspath(__file__), "one",
             "--file", args.file, "--mode", m],
            capture_output=True, text=True,
        )
        try:
            d = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            d = {"mode": m, "error": (r.stderr or r.stdout)[-300:]}
        if "peak" in d:
            d["ratio"] = round(d["peak"] / size, 2)
            d["peak_mb"] = round(d["peak"] / MB, 1)
            d["base_mb"] = round(d["baseline"] / MB, 1)
        rows.append(d)
        print(
            "%-14s peak=%7.1f MB  base=%5.1f MB  ratio=%5.2fx  %6.2fs  %s"
            % (d["mode"], d.get("peak_mb", 0), d.get("base_mb", 0),
               d.get("ratio", 0), d.get("seconds", 0), d.get("result", d.get("error", "")))
        )
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump({"file": args.file, "bytes": size, "rows": rows}, fh,
                      ensure_ascii=False, indent=2)
        print("wrote %s" % args.json_out)
    return 0


def cmd_gen(args) -> int:
    if args.json or args.jsonl:
        print(json.dumps(gen_json(args.out, args.mb, jsonl=args.jsonl), ensure_ascii=False))
    else:
        print(json.dumps(gen_log(args.out, args.mb), ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- 限额实证

_JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
_JobObjectExtendedLimitInformation = 9


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_ulong),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_ulong),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_ulong),
        ("SchedulingClass", ctypes.c_ulong),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def run_under_memcap(mode: str, path: str, limit_mb: int, timeout: float = 300.0) -> dict:
    """在 Job Object 的进程内存上限下跑一次 one 子命令。

    Windows 上「把进程内存限制到 N MB」不是 ulimit，是 Job Object：
    JobObjectExtendedLimitInformation + JOBOBJECT_LIMIT_PROCESS_MEMORY。
    超限时子进程拿到的是 MemoryError / 分配失败，而不是被 kill——
    这恰好是 agent 在容器里遇到真实 OOM 时的样子。
    """
    if os.name != "nt":
        return {"error": "memcap 只在 Windows 上实现（Job Object）"}
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    job = k32.CreateJobObjectW(None, None)
    if not job:
        return {"error": "CreateJobObjectW failed: %d" % ctypes.get_last_error()}
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_PROCESS_MEMORY
    info.ProcessMemoryLimit = limit_mb * MB
    if not k32.SetInformationJobObject(
        job, _JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
    ):
        k32.CloseHandle(job)
        return {"error": "SetInformationJobObject failed: %d" % ctypes.get_last_error()}

    t0 = time.perf_counter()
    p = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "one", "--file", path, "--mode", mode],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    if not k32.AssignProcessToJobObject(job, p._handle):  # noqa: SLF001
        err = ctypes.get_last_error()
        p.kill()
        k32.CloseHandle(job)
        return {"error": "AssignProcessToJobObject failed: %d" % err}
    try:
        out, errout = p.communicate(timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        p.kill()
        out, errout = p.communicate()
        timed_out = True
    k32.CloseHandle(job)
    tail = (errout or "").strip().splitlines()
    return {
        "mode": mode,
        "limit_mb": limit_mb,
        "file_mb": round(os.path.getsize(path) / MB, 1),
        "rc": p.returncode,
        "timed_out": timed_out,
        "seconds": round(time.perf_counter() - t0, 2),
        "stdout_tail": (out or "").strip()[-200:],
        "error_tail": tail[-1] if tail else "",
        "memory_error": "MemoryError" in (errout or ""),
    }


def cmd_memcap(args) -> int:
    if not os.path.exists(args.file):
        print("file not found: %s" % args.file)
        return 2
    modes = args.modes.split(",") if args.modes else ["read_text", "iterate"]
    rows = []
    for m in modes:
        d = run_under_memcap(m, args.file, args.limit_mb)
        rows.append(d)
        print(json.dumps(d, ensure_ascii=False))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, ensure_ascii=False, indent=2)
        print("wrote %s" % args.json_out)
    return 0


def _measure_child(mode: str, path: str) -> dict:
    """在**独立子进程**里测一次。

    必须在子进程里测：CPython 把释放的对象留在自己的 arena 里不还给操作系统，
    同一个进程连续跑几种读法时，后一种的峰值会继承前面几种的水位。
    第一版自检就是自己吃掉了这个坑——在同一进程里先读 readlines 再读 iterate，
    得到「流式读法也随文件变大」的假结论（19.9 MB → 37.8 MB）。
    """
    r = subprocess.run(
        [sys.executable, os.path.abspath(__file__), "one", "--file", path, "--mode", mode],
        capture_output=True, text=True,
    )
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        raise RuntimeError("child %s failed: %s" % (mode, (r.stderr or r.stdout)[-400:]))


def cmd_selftest(args) -> int:
    """4 MB 夹具上的结构性断言：不依赖机器的绝对数值，只断言比值关系。"""
    import tempfile

    checks = []

    def ck(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    tmp = tempfile.mkdtemp(prefix="bigfile_probe_")
    log = os.path.join(tmp, "sel.log")
    gen_log(log, 4)
    size = os.path.getsize(log)
    ck("fixture_size_ge_3mb", size >= 3 * MB, "%d B" % size)

    r_iter = _measure_child("iterate", log)
    r_re = _measure_child("readlines", log)
    r_txt = _measure_child("read_text", log)
    r_chunk = _measure_child("chunk_count", log)
    r_capb = _measure_child("capture_bytes", log)
    r_capt = _measure_child("capture_text", log)

    ck("line_counts_agree",
       r_iter["result"] == r_re["result"] == r_chunk["result"] == r_txt["result"],
       "%s/%s/%s/%s" % (r_iter["result"], r_re["result"], r_chunk["result"], r_txt["result"]))
    ck("readlines_hurts", r_re["peak"] > size * 2,
       "peak=%.1fMB size=%.1fMB" % (r_re["peak"] / MB, size / MB))
    ck("read_text_costs_about_file_size", r_txt["peak"] - r_txt["baseline"] > size * 0.8,
       "delta=%.1fMB" % ((r_txt["peak"] - r_txt["baseline"]) / MB))
    ck("streaming_is_flat", r_iter["peak"] < r_re["peak"],
       "iter=%.1fMB readlines=%.1fMB" % (r_iter["peak"] / MB, r_re["peak"] / MB))
    ck("capture_text_ge_capture_bytes", r_capt["peak"] >= r_capb["peak"],
       "text=%.1fMB bytes=%.1fMB" % (r_capt["peak"] / MB, r_capb["peak"] / MB))
    ck("capture_bytes_costs_about_file_size",
       r_capb["peak"] - r_capb["baseline"] > size * 0.8,
       "delta=%.1fMB" % ((r_capb["peak"] - r_capb["baseline"]) / MB))
    # 流式读法必须与文件大小解耦：翻倍文件，峰值增量应远小于文件增量
    log2 = os.path.join(tmp, "sel2.log")
    with open(log2, "wb") as fh:
        fh.write(open(log, "rb").read() * 2)
    r_iter2 = _measure_child("iterate", log2)
    ck("streaming_decoupled",
       r_iter2["peak"] - r_iter["peak"] < size * 0.5,
       "%.1fMB -> %.1fMB while file doubled" % (r_iter["peak"] / MB, r_iter2["peak"] / MB))
    # 结果正确性：splitlines 与 iterate 行数一致
    r_split = _measure_child("splitlines", log)
    ck("splitlines_agree", r_split["result"] == r_iter["result"],
       "%s vs %s" % (r_split["result"], r_iter["result"]))
    # 零输入：不存在的文件必须非零退出
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "one",
                        "--file", os.path.join(tmp, "nope"), "--mode", "iterate"],
                       capture_output=True, text=True)
    ck("missing_file_nonzero", r.returncode == 2, "rc=%d" % r.returncode)
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "bench",
                        "--file", os.path.join(tmp, "nope")],
                       capture_output=True, text=True)
    ck("bench_missing_file_nonzero", r.returncode == 2, "rc=%d" % r.returncode)
    # 未知读法必须被参数层拒绝（不能静默当成某种读法）
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "one",
                        "--file", log, "--mode", "read_everything"],
                       capture_output=True, text=True)
    ck("unknown_mode_rejected", r.returncode != 0, "rc=%d" % r.returncode)

    # JSON：整体 json.load 的峰值应显著高于逐行 json.loads，而后者应接近流式
    jf = os.path.join(tmp, "sel.json")
    jl = os.path.join(tmp, "sel.jsonl")
    meta_j = gen_json(jf, 4)
    meta_l = gen_json(jl, 4, jsonl=True)
    r_jl = _measure_child("json_load", jf)
    r_jls = _measure_child("jsonl_stream", jl)
    ck("json_load_hurts",
       r_jl["peak"] - r_jl["baseline"] > os.path.getsize(jf) * 3,
       "delta=%.1fMB file=%.1fMB" % ((r_jl["peak"] - r_jl["baseline"]) / MB,
                                     os.path.getsize(jf) / MB))
    ck("jsonl_stream_flat", r_jls["peak"] < r_jl["peak"] * 0.6,
       "jsonl=%.1fMB json=%.1fMB" % (r_jls["peak"] / MB, r_jl["peak"] / MB))
    # 两个文件是分别生成的（分隔符不同→条数不同），只能各自和「生成时记账的条数」对
    ck("json_record_counts_agree",
       r_jl["result"] == meta_j["records"] and r_jls["result"] == meta_l["records"],
       "%s/%s vs %s/%s" % (r_jl["result"], r_jls["result"],
                           meta_j["records"], meta_l["records"]))

    bad = 0
    for name, ok, detail in checks:
        print("%-34s %s  %s" % (name, "PASS" if ok else "FAIL", detail))
        if not ok:
            bad += 1
    print("\n%d/%d passed" % (len(checks) - bad, len(checks)))
    return 0 if bad == 0 else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="measure peak working set of big-file read strategies")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("gen")
    g.add_argument("--out", required=True)
    g.add_argument("--mb", type=int, default=120)
    g.add_argument("--json", action="store_true", help="generate a JSON fixture instead")
    g.add_argument("--jsonl", action="store_true", help="generate a JSONL fixture instead")
    g.set_defaults(fn=cmd_gen)

    b = sub.add_parser("bench")
    b.add_argument("--file", required=True)
    b.add_argument("--modes", default="")
    b.add_argument("--json-out", default="")
    b.set_defaults(fn=cmd_bench)

    o = sub.add_parser("one")
    o.add_argument("--file", required=True)
    o.add_argument("--mode", required=True, choices=MODES)
    o.set_defaults(fn=cmd_one)

    mc = sub.add_parser("memcap", help="run one mode under a Windows Job Object memory cap")
    mc.add_argument("--file", required=True)
    mc.add_argument("--limit-mb", type=int, default=300)
    mc.add_argument("--modes", default="")
    mc.add_argument("--json-out", default="")
    mc.set_defaults(fn=cmd_memcap)

    s = sub.add_parser("selftest")
    s.set_defaults(fn=cmd_selftest)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
