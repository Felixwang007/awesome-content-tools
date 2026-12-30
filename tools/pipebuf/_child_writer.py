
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
