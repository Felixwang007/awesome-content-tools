#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipe_probe.py — measure stdout/pipe buffering boundaries for agent subprocess code.

Subcommands:
  capacity   how many bytes a child can push into an unread PIPE before blocking
  lost       bytes lost when a child dies without flushing
  deadlock   does wait() without draining hang once output exceeds pipe capacity
  buffered   child stdout stream attributes when piped (tty? line buffered?)
  all        print the measurement tables
  selftest   run all assertions (exit 0 = pass)

Exit codes: 0 clean, 2 assertions failed, 3 no observation.
"""
import os
import sys
import time
import json
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHILD = os.path.join(HERE, "_child_writer.py")

CHILD_SRC = r'''
import sys
target = int(sys.argv[1]); chunk = int(sys.argv[2])
blob = b"A" * chunk
out = sys.stdout.buffer
written = 0
try:
    while written < target:
        out.write(blob); out.flush()
        written += chunk
except BrokenPipeError:
    pass
'''


def _ensure_child():
    with open(CHILD, "w", encoding="utf-8") as f:
        f.write(CHILD_SRC)


def measure_capacity(target=16 * 1024 * 1024, chunk=4096, wait=1.0, tries=3):
    """Child pushes to an unread PIPE. Whatever the parent can still drain
    after killing it is what fit in flight (pipe buffer + stdio buffer)."""
    _ensure_child()
    best = 0
    for _ in range(tries):
        p = subprocess.Popen([sys.executable, CHILD, str(target), str(chunk)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        time.sleep(wait)
        p.kill()
        out = p.stdout.read() or b""
        p.wait()
        best = max(best, len(out))
    return {"chunk": chunk, "wait_s": wait, "in_flight_max": best,
            "blocked_before_target": best < target}


def measure_lost(mode):
    """Child writes 100 bytes then dies hard (os._exit) — what survives?"""
    code = {
        "no_flush": "import sys, os\nsys.stdout.write('X'*100)\nsys.stderr.flush()\nos._exit(1)\n",
        "flush": "import sys, os\nsys.stdout.write('X'*100)\nsys.stdout.flush()\nos._exit(1)\n",
        "clean_exit": "import sys\nsys.stdout.write('X'*100)\nsys.exit(0)\n",
    }[mode]
    p = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE)
    return {"mode": mode, "stdout_bytes": len(p.stdout), "rc": p.returncode}


def measure_deadlock(total, timeout=3.0):
    """Classic bug: Popen(PIPE) + wait() with no drain."""
    code = "import sys\nsys.stdout.write('B'*%d)\n" % total
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL)
    t0 = time.time()
    try:
        p.wait(timeout=timeout)
        hung = False
    except subprocess.TimeoutExpired:
        hung = True
    dt = time.time() - t0
    if hung:
        p.kill()
        p.wait()
    return {"total_expected": total, "hung": hung, "waited_s": round(dt, 2)}


def measure_drain_then_finish(total=8 * 1024 * 1024, chunk=4096):
    """Same volume, but the parent drains in a thread while waiting."""
    import threading
    _ensure_child()
    p = subprocess.Popen([sys.executable, CHILD, str(total), str(chunk)],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    buf = []
    th = threading.Thread(target=lambda: buf.append(p.stdout.read()), daemon=True)
    th.start()
    t0 = time.time()
    p.wait(timeout=60)
    th.join(timeout=30)
    got = len(buf[0]) if buf else 0
    return {"bytes": got, "expected": total, "seconds": round(time.time() - t0, 3),
            "lost": total - got}


def measure_flush_threshold(nbytes, flags=(), env=None, settle=0.6):
    """Child writes exactly nbytes WITHOUT flushing, then sleeps keep-alive.
    How much reaches the parent while the child is still alive?"""
    import threading
    code = ("import sys, time\n"
            "sys.stdout.write('Z' * %d)\n" % nbytes +
            "time.sleep(%s)\n" % settle)
    e = dict(os.environ)
    e.pop("PYTHONUNBUFFERED", None)
    if env:
        e.update(env)
    p = subprocess.Popen([sys.executable] + list(flags) + ["-c", code],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=e)
    seen = []

    def reader():
        # read whatever arrives while the child is still sleeping
        while True:
            b = p.stdout.read1(65536)
            if not b:
                break
            seen.append(len(b))

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    time.sleep(settle - 0.15)
    early = sum(seen)
    p.wait(timeout=20)
    th.join(timeout=5)
    total = sum(seen)
    return {"written": nbytes, "visible_while_alive": early, "total": total}


def table_flush_threshold():
    rows = []
    for n in (1024, 8191, 8192, 8193, 16384, 32768):
        rows.append(measure_flush_threshold(n))
    rows.append(dict(measure_flush_threshold(16384, flags=("-u",)), variant="-u"))
    rows.append(dict(measure_flush_threshold(16384, env={"PYTHONUNBUFFERED": "1"}),
                     variant="PYTHONUNBUFFERED=1"))
    return rows


def measure_buffering():
    """Child reports its own stream attributes when stdout is a pipe."""
    code = (
        "import sys\n"
        "out = sys.stdout\n"
        "buf = getattr(out, 'buffer', None)\n"
        "raw = getattr(buf, 'raw', None)\n"
        "names = (out.isatty(), getattr(out, 'line_buffering', None), "
        "getattr(out, 'write_through', None), type(raw).__name__)\n"
        "sys.stderr.write('isatty=%s line_buffering=%s write_through=%s raw=%s\\n' % names)\n"
        "sys.stderr.flush()\n"
        "sys.stdout.write('hello')\n")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    out, err = p.communicate(timeout=10)
    return {"stdout_after_clean_exit": len(out or b""),
            "stderr": (err or b"").decode("utf-8", "replace").strip()}


def table_capacity():
    return [measure_capacity(chunk=c, wait=1.0) for c in (1, 512, 4096, 65536)]


def table_lost():
    return [measure_lost(m) for m in ("no_flush", "flush", "clean_exit")]


def table_deadlock():
    return [measure_deadlock(total=8 * 1024 * 1024, timeout=3.0),
            measure_deadlock(total=1024, timeout=3.0),
            measure_drain_then_finish()]


def run_all():
    cap = table_capacity()
    cap0 = cap[2]["in_flight_max"] if len(cap) > 2 else 0
    boundary = []
    for mult in (0.5, 1.0, 1.5, 2.0):
        n = int(cap0 * mult)
        boundary.append({"bytes": n, "hung": measure_deadlock(total=max(n, 1))["hung"]})
    return {"python": sys.version.split()[0], "platform": sys.platform,
            "capacity": cap, "boundary": boundary,
            "flush_threshold": table_flush_threshold(),
            "lost": table_lost(), "deadlock": table_deadlock(),
            "buffering": measure_buffering()}


def selftest():
    checks = []

    def ok(name, cond, detail=""):
        checks.append((name, bool(cond), detail))

    cap = measure_capacity(target=4 * 1024 * 1024, chunk=4096, wait=0.8, tries=2)
    ok("capacity.child_blocks_before_target", cap["blocked_before_target"],
       "in_flight=%s" % cap["in_flight_max"])
    ok("capacity.capacity_positive", cap["in_flight_max"] > 0,
       "in_flight=%s" % cap["in_flight_max"])

    lost_normal = measure_lost("no_flush")
    ok("lost.unflushed_write_on_hard_exit_is_lost",
       lost_normal["stdout_bytes"] == 0, "bytes=%s" % lost_normal["stdout_bytes"])
    lost_flush = measure_lost("flush")
    ok("lost.flushed_write_survives_hard_exit",
       lost_flush["stdout_bytes"] == 100, "bytes=%s" % lost_flush["stdout_bytes"])
    ok("lost.clean_exit_flushes",
       measure_lost("clean_exit")["stdout_bytes"] == 100)

    dl = measure_deadlock(total=8 * 1024 * 1024, timeout=2.0)
    ok("deadlock.big_output_without_drain_hangs", dl["hung"], json.dumps(dl))
    small = measure_deadlock(total=1024, timeout=2.0)
    ok("deadlock.small_output_does_not_hang", not small["hung"], json.dumps(small))

    dr = measure_drain_then_finish()
    ok("drain.no_loss", dr["lost"] == 0, json.dumps(dr))
    ok("drain.bytes_match", dr["bytes"] == 8 * 1024 * 1024, json.dumps(dr))

    buf = measure_buffering()
    ok("buffering.not_a_tty_in_pipe", "isatty=False" in buf["stderr"], buf["stderr"])
    ok("buffering.clean_exit_flushes_at_interpreter_shutdown",
       buf["stdout_after_clean_exit"] == 5,
       "bytes=%s" % buf["stdout_after_clean_exit"])

    ft0 = measure_flush_threshold(8191)
    ok("flush.below_buffer_invisible_while_alive",
       ft0["visible_while_alive"] == 0, json.dumps(ft0))
    ft1 = measure_flush_threshold(8193)
    ok("flush.above_buffer_visible_while_alive",
       ft1["visible_while_alive"] == 8193, json.dumps(ft1))
    ftu = measure_flush_threshold(1024, flags=("-u",))
    ok("flush.unbuffered_small_write_visible",
       ftu["visible_while_alive"] == 1024, json.dumps(ftu))

    passed = sum(1 for _, c, _ in checks if c)
    for name, c, detail in checks:
        print(("PASS " if c else "FAIL ") + name + ("  " + detail if detail else ""))
    print("selftest: %d/%d" % (passed, len(checks)))
    return 0 if passed == len(checks) else 2


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    if cmd == "selftest":
        return selftest()
    if cmd == "capacity":
        print(json.dumps(table_capacity(), ensure_ascii=False, indent=2)); return 0
    if cmd == "lost":
        print(json.dumps(table_lost(), ensure_ascii=False, indent=2)); return 0
    if cmd == "deadlock":
        print(json.dumps(table_deadlock(), ensure_ascii=False, indent=2)); return 0
    if cmd == "buffered":
        print(json.dumps(measure_buffering(), ensure_ascii=False, indent=2)); return 0
    if cmd == "all":
        print(json.dumps(run_all(), ensure_ascii=False, indent=2)); return 0
    print("unknown subcommand: " + cmd)
    return 1


if __name__ == "__main__":
    sys.exit(main())
