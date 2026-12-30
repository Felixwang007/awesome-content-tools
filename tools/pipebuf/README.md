# pipebuf — stdout/pipe buffering prober

Measures the three boundaries an agent's subprocess code trips over: stdio buffer
threshold (how many bytes before the parent can see anything), pipe/deadlock
threshold (how many bytes before `wait()` without a reader hangs forever), and
log bytes lost when a child dies without flushing.

```bash
python tools/pipebuf/pipe_probe.py selftest   # 14/14, exit 0
python tools/pipebuf/pipe_probe.py all        # every table as JSON
python tools/pipebuf/pipe_probe.py capacity
python tools/pipebuf/pipe_probe.py deadlock
python tools/pipebuf/pipe_probe.py lost
python tools/pipebuf/pipe_probe.py buffered
```

Exit codes: `0` all assertions passed, `2` assertion failed, `1` usage error.

Results measured 2026-12-30 are in `measurements_2026-12-30.json`; the write-up is
`docs/articles/agent-stdout-pipe-buffering-guide.md`.
