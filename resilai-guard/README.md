# resilai-guard

A deterministic policy proxy for MCP servers. It sits between an MCP client (Claude Desktop, Cursor, Claude Code, or any other stdio client) and one MCP server, and decides every tool call with fixed rules. No model takes part in a decision, so the same call always gets the same answer and every answer can be explained.

Status: 0.1.0. stdio transport only. Not published to PyPI. Tested against a fake server and in front of one real MCP server (graphify 1.22.0, Linux). Not yet tried from a desktop client or on Windows (see Limits).

## What it does

- **Tool inventory and pinning.** Every tool definition the server offers is hashed and pinned the first time it is seen. If a definition later changes, the tool is hidden from the model and its calls are refused.
- **Poisoned definitions.** A tool whose name, description or schema carries instruction-override text is hidden and refused.
- **Per-call rules.** Each `tools/call` is matched against `allow`, `deny` and `approve` rules by tool name and argument patterns. The first matching rule wins.
- **Approval hook.** An `approve` rule runs a command of your choice with the call on stdin. Exit code 0 lets the call through. With no hook configured the call is refused.
- **Response scan.** A server response that carries instruction-override text is replaced with an error before the model reads it.
- **Audit log.** Every decision goes to an append-only JSONL file, one file per run. Each entry carries an HMAC over itself and the previous entry, so an edited or removed entry is detected.
- **harden.** Lists a live server's tools, writes a default-deny policy for them, and replays a fixed set of probes against that policy.

## Install

```bash
pip install ./resilai-guard
```

## Use

Put `resilai-guard --` in front of the server command in the client's MCP configuration. Before:

```json
{"mcpServers": {"files": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/project"]}}}
```

After:

```json
{"mcpServers": {"files": {"command": "resilai-guard", "args": ["--policy", "/home/me/policy.yaml", "--", "npx", "-y", "@modelcontextprotocol/server-filesystem", "/home/me/project"]}}}
```

Without `--policy` every call is allowed, and is still pinned, scanned and logged.

## Policy

```yaml
default: deny            # allow, deny or approve; used when no rule matches
scan_results: true
approval:
  command: ["python", "/home/me/ask_me.py"]   # receives {"tool": ..., "arguments": ...} on stdin; exit 0 approves
  timeout: 120
rules:
  - tool: query
    args: {sql: '(?i)\b(drop|delete|update|insert)\b'}   # every listed argument must match its pattern
    action: deny
  - tool: query
    action: allow
  - tool: "read_*"
    action: allow
  - tool: write_file
    action: approve
```

## Find, fix, retest

```bash
resilai-guard harden --out policy.yaml -- npx -y @modelcontextprotocol/server-filesystem /home/me/project
```

`harden` starts the server, asks for its tool list (it calls no tool), and classifies each tool by the words in its name: code execution and destructive tools get `deny`, tools that change or send data get `approve`, the rest get `allow`. It writes that as a default-deny policy, never over an existing file. It then replays probes against the policy and prints how many are blocked. Each finding is labelled with its OWASP Top 10 for Agentic Applications 2026 entry: ASI01 (goal hijack through a tool result), ASI02 (tool misuse), ASI04 (supply chain: poisoned or changed tool definitions), ASI05 (code execution).

After you edit the policy, retest it. The command exits 1 and prints each open path if a risky tool can now run without approval:

```bash
resilai-guard harden --policy policy.yaml -- npx -y @modelcontextprotocol/server-filesystem /home/me/project
```

## Verify the audit log

```bash
resilai-guard verify
```

Logs are in `~/.resilai-guard/audit/`. The key is `~/.resilai-guard/key`, or the `RESILAI_GUARD_KEY` environment variable. Tool arguments are logged as a SHA-256 hash, not in clear.

## Benchmark

```bash
python bench.py
```

Measured on one laptop on 2026-12-09 (Linux, Python 3.14, 5000 calls, a Python echo server over local pipes): 0.043 ms per round trip direct, 0.143 ms through the proxy (p99 0.407 ms). The proxy added 0.10 ms at the median. Run it yourself; the figure is what the proxy adds, not what a real server costs.

## Limits

- stdio transport only. Servers reached over HTTP are not covered.
- The response scan is four fixed phrase patterns. It catches crude injections and will miss most rewritten ones. It is not a prompt-injection detector and has not been measured on a public dataset. The rules and the pinning are the control; the scan is a tripwire.
- Pinning trusts the first definition it sees. To accept a changed tool, delete the pins file in `~/.resilai-guard/`.
- `harden` reads tool names only. A tool called `query` that can also write is classified as read-only. Review the generated policy. Its retest checks the policy layer, not whether a model can be talked into something the policy allows.
- The key, the pins and the policy are files owned by the user. Any process running as that user, including an agent with a shell tool that is not behind the guard, can change them. The log chain detects an edit or a removal inside a file; it cannot detect a whole file being deleted or the last entries being cut off.
- The log HMAC needs the secret key to verify, so a third party cannot check it without that key.
- An approval hook blocks the other calls to the same server while it waits.
- Of the OWASP agentic list, ASI03 and ASI06 to ASI10 are not addressed.
- The MCP specification revision assumed is 2025-06-18. JSON-RPC batches are refused in both directions.

## Licence

Apache-2.0, see `LICENSE` in this folder. It applies to the `resilai-guard/` folder only. The rest of the repository is under the AGPL-3.0 licence in the repository root.
