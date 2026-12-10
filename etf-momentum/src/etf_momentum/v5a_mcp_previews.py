"""Run only registered vendor previews through the existing Codex OAuth connection."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
import subprocess


def preview(request, params):
    response = request("mcpServer/tool/call", params)
    if response.get("isError"):
        raise ValueError("Vendor tool failure")
    text = response["content"][0]["text"]
    result = json.loads(text)
    if not result.get("ok"):
        raise ValueError("Workflow reported failure")
    ops = result["results"]
    diagnostics = {}
    for name, record in ops.items():
        state = record.get("state", {})
        if state.get("error"):
            raise ValueError(f"{name}: {record.get('message', '')[:450]}")
        diagnostics[name] = record.get("output", {}).get("row_count")
    sections = {}
    for name in ("audit", "groups", "factors"):
        if name not in ops:
            continue
        out = ops[name]["output"]
        sample = out["sample"]
        if out.get("sample_truncated") or len(sample) != out["row_count"]:
            raise ValueError(f"{name}: truncated aggregate output")
        for row in sample:
            json.loads(row["payload"])
        sections[name] = sample
    if len(sections) == 3 and [len(sections[x]) for x in ("audit", "groups", "factors")] != [6, 20, 4]:
        raise ValueError("Missing output rows")
    return {"sections": sections, "operation_row_counts": diagnostics}


def run(worktree, entries, output):
    launch = ["codex", "-c", 'mcp_servers.indexone.enabled_tools=["run_workflow"]',
              "app-server", "--listen", "stdio://"]
    with subprocess.Popen(launch, text=True, encoding="utf-8", stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        number = 0

        def send(message):
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()

        def request(method, params):
            nonlocal number
            number += 1
            send({"method": method, "id": number, "params": params})
            for line in process.stdout:
                message = json.loads(line)
                if message.get("id") == number:
                    if "error" in message:
                        raise RuntimeError(f"{method} returned {message['error'].get('code')}")
                    return message["result"]
            raise RuntimeError("App Server ended")

        try:
            request("initialize", {"clientInfo": {"name": "v5a-security-sample", "version": "1.0.0"},
                                   "capabilities": {"experimentalApi": True}})
            send({"method": "initialized"})
            thread = request("thread/start", {"ephemeral": True, "cwd": str(worktree)})["thread"]["id"]
            state = request("mcpServerStatus/list", {"serverName": "indexone", "threadId": thread,
                                                     "detail": "toolsAndAuthOnly"})
            if not any("run_workflow" in item.get("tools", {}) for item in state.get("data", [])):
                raise RuntimeError("No existing authorized Index One preview operation")
            for entry in entries:
                label = entry["label"]
                if entry["tool"] != "run_workflow" or not label.startswith("probe_") or len(label) != 16:
                    raise ValueError("Expected a registered research preview")
                target = output / f"{label}.summary.json"
                if target.exists():
                    continue
                try:
                    saved = preview(request, {"threadId": thread, "server": "indexone",
                                             "tool": "run_workflow", "arguments": entry["args"]})
                except (ValueError, KeyError, RuntimeError) as error:
                    print(f"{label} blocked: {error}", flush=True)
                    (output / f"{label}.error.txt").write_text(str(error), encoding="utf-8")
                    continue
                with target.open("x", encoding="utf-8") as stream:
                    json.dump({"signal": label[6:], "observed_at_utc": datetime.now(timezone.utc).isoformat(), **saved}, stream, indent=2)
                print(f"{label} {saved['operation_row_counts']}", flush=True)
        finally:
            process.terminate()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worktree", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    run(args.worktree, json.loads(args.plan.read_text(encoding="utf-8")), args.output)
