"""Exercise the actual Claude host. A local Messages fixture requests one harmless Write."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


def run(plugin, cli):
    with tempfile.TemporaryDirectory(prefix="Skill Finder Claude ") as temp:
        root = Path(temp)
        for sub in ("home", "config", "workspace"):
            (root / sub).mkdir()
        target = root / "workspace" / "hook-probe.txt"
        message_bodies = []

        class Messages(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def post_json(self, reply):
                encoded = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
                if self.path.startswith("/v1/messages/count_tokens"):
                    self.post_json({"input_tokens": 25})
                    return
                if not self.path.startswith("/v1/messages"):
                    self.post_json({})
                    return
                messages = data.get("messages", [])
                message_bodies.append(messages)
                has_result = any(isinstance(m.get("content"), list) and any(
                    b.get("type") == "tool_result" for b in m["content"] if isinstance(b, dict)
                ) for m in messages)
                block = ({"type": "text", "text": "Fixture complete."} if has_result else
                         {"type": "tool_use", "id": "toolu_test", "name": "Write",
                          "input": {"file_path": str(target), "content": "from the native Claude tool"}})
                stop = "end_turn" if has_result else "tool_use"
                message = {"id": "msg_test", "type": "message", "role": "assistant",
                           "model": data.get("model", "fixture"), "content": [block], "stop_reason": stop,
                           "stop_sequence": None, "usage": {"input_tokens": 25, "output_tokens": 16}}
                if not data.get("stream"):
                    self.post_json(message)
                    return
                full = dict(message, content=[], stop_reason=None)
                start = dict(block, text="") if has_result else dict(block, input={})
                delta = ({"type": "text_delta", "text": block["text"]} if has_result else
                         {"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
                events = [
                    ("message_start", {"message": full}), ("content_block_start", {"index": 0, "content_block": start}),
                    ("content_block_delta", {"index": 0, "delta": delta}), ("content_block_stop", {"index": 0}),
                    ("message_delta", {"delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 16}}),
                    ("message_stop", {}),
                ]
                payload = "".join("event: " + event + "\n" + "data: " +
                                  json.dumps(dict(detail, type=event)) + "\n\n" for event, detail in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Messages)
        Thread(target=server.serve_forever, daemon=True).start()
        env = {**os.environ, "HOME": str(root / "home"), "USERPROFILE": str(root / "home"),
               "CLAUDE_CONFIG_DIR": str(root / "config"), "ANTHROPIC_API_KEY": "sk-ant-local-fixture",
               "ANTHROPIC_BASE_URL": "http://127.0.0.1:" + str(server.server_port),
               "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1",
               "DISABLE_TELEMETRY": "1", "NO_COLOR": "1"}
        for name in ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            env.pop(name, None)
        args = [cli, "--plugin-dir", str(plugin), "--setting-sources", ""]
        try:
            init = subprocess.run(args + ["--init-only", "--debug-file", str(root / "init.log")],
                                  cwd=root / "workspace", env=env, text=True, capture_output=True, timeout=55)
            print("Claude --init-only exit", init.returncode)
            if init.returncode:
                raise AssertionError((init.stderr + init.stdout)[-1200:])
            debug = root / "session.log"
            actual = subprocess.run(args + ["--debug-file", str(debug), "--model", "claude-sonnet-4-5",
                                            "-p", "--output-format", "json", "--tools", "Write",
                                            "--allowedTools", "Write", "--max-turns", "3",
                                            "--no-session-persistence",
                                            "Accelerate a pandas groupby and join on my NVIDIA GPU using cuDF, then write the result."],
                                    cwd=root / "workspace", env=env, text=True, capture_output=True, timeout=95)
            log = debug.read_text(errors="replace") if debug.is_file() else ""
            print("Claude print exit", actual.returncode, "provider requests", len(message_bodies))
            if actual.returncode or not target.is_file():
                print((actual.stderr + actual.stdout)[-1000:])
                print("\n".join(line[:230] for line in log.splitlines()
                                if any(needle in line.lower() for needle in ("hook", "plugin", "error"))) [-3600:])
                raise AssertionError("The real Claude Write did not finish")
            assert target.read_text() == "from the native Claude tool"
            assert any("accelerated-computing-cudf" in json.dumps(m) for m in message_bodies), "No cuDF hook recommendation reached the provider"
            assert "PreToolUse:Write" in log or ('PreToolUse' in log and '"tool_name":"Write"' in log), "No PreToolUse:Write trace"
            print("Claude passed the cuDF hook recommendation to the local provider and executed Write after PreToolUse.")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("plugin", type=Path)
    parser.add_argument("cli")
    args = parser.parse_args()
    run(args.plugin.resolve(), args.cli)
