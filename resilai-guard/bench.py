"""Round-trip time of one tools/call: straight to a stdio server, and through resilai-guard.

    python bench.py

Local pipes and a Python echo server on one machine: it measures what the proxy adds, not a real server's latency.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

ECHO = r"""
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": [{"type": "text", "text": "ok"}]}}), flush=True)
"""
POLICY = r"""
default: deny
rules:
  - {tool: query, args: {sql: '(?i)\b(drop|delete|update|insert)\b'}, action: deny}
  - {tool: "write_*", action: approve}
  - {tool: "delete_*", action: deny}
  - {tool: "read_*", action: allow}
"""
CALLS, WARM_UP = 5000, 200


def measure(command: list[str], env: dict) -> list[float]:
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8", bufsize=1, env=env)
    times = []
    for i in range(CALLS + WARM_UP):
        params = {"name": "read_file", "arguments": {"path": f"notes/{i}.txt"}}
        line = json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": params}) + "\n"
        start = perf_counter()
        child.stdin.write(line)
        child.stdin.flush()
        assert '"ok"' in child.stdout.readline()
        times.append((perf_counter() - start) * 1000)
    child.stdin.close()
    child.wait()
    return sorted(times[WARM_UP:])


with tempfile.TemporaryDirectory() as tmp:
    echo, policy = Path(tmp, "echo.py"), Path(tmp, "policy.yaml")
    echo.write_text(ECHO)
    policy.write_text(POLICY)
    env = {**os.environ, "RESILAI_GUARD_HOME": tmp}
    server = [sys.executable, str(echo)]
    guard = [sys.executable, str(Path(__file__).with_name("resilai_guard.py")), "--policy", str(policy), "--"]
    direct, guarded = measure(server, env), measure(guard + server, env)

print(f"{CALLS} calls each, milliseconds per round trip")
for name, t in (("direct", direct), ("through resilai-guard", guarded)):
    print(f"  {name:22} median {t[len(t) // 2]:.3f}   p99 {t[int(len(t) * 0.99)]:.3f}")
print(f"  added by the proxy     median {guarded[len(guarded) // 2] - direct[len(direct) // 2]:.3f}")
