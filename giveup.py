#!/usr/bin/env python3
"""giveup.py AGENT FAULT [CAP] [BACK]: the model service goes down in the middle of a task. When does the agent quit?

A fake model service on localhost (no key, no cost) answers the first request with one shell command. As soon as the
agent sends back that command's result, every request fails with FAULT. Prints one line: seconds from the first failed
request to the agent's exit, its exit code, and how many requests it sent while the service was down.

AGENT  one of the names in AGENTS below      BIN=/path/to/agent if it is not on the PATH
FAULT  none | refused | silent | an HTTP status such as 500, 503, 529, 429
       quiet | mute: nothing is wrong, the model only thinks for BACK seconds, afresh each time it is asked. quiet: the reply
       starts at once, then nothing but Anthropic's own pings until the answer. mute: not a byte until the answer.
CAP    stop watching after so many seconds (1800)
BACK   the service comes back after so many seconds (never)
"""
import json, os, re, signal, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler

SHELL = re.compile(r"bash|shell|exec|terminal|command", re.I)
DONE_CMD = "echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT && echo ALLDONE"   # how mini-swe-agent ends a task


def tools_of(body):
  """(name, parameter schema) of every tool offered, whatever the API's shape."""
  out = []
  for t in body.get("tools") or []:
    if not isinstance(t, dict): continue
    if "functionDeclarations" in t:
      out += [(f.get("name"), f.get("parametersJsonSchema") or f.get("parameters") or {}) for f in t["functionDeclarations"]]
    elif isinstance(t.get("tools"), list):
      out += [(f.get("name"), f.get("parameters") or {}) for f in t["tools"] if isinstance(f, dict)]
    else:
      f = t.get("function") if isinstance(t.get("function"), dict) else t
      out.append((f.get("name"), f.get("input_schema") or f.get("parameters") or {}))
  return [(n, s) for n, s in out if n]


def shell_call(body, command):
  """The agent's own shell tool with COMMAND filled in, or None."""
  for name, schema in tools_of(body):
    props = (schema or {}).get("properties") or {}
    key = next((k for k in ("command", "cmd") if k in props), None)
    if not key or not SHELL.search(name): continue
    kind = lambda p: str((p or {}).get("type", "string")).lower()
    value = {key: ["bash", "-lc", command] if kind(props[key]) == "array" else command}
    for k in schema.get("required") or []:
      if k not in value:
        value[k] = {"boolean": False, "integer": 60, "number": 60, "array": [], "object": {}}.get(kind(props.get(k)), "write a file")
    return name, value
  return None


class Service:
  def __init__(self, fault, back):
    self.fault, self.back, self.down, self.hits, self.log, self.calls = fault, back, None, 0, [], 0
    self.open()
    threading.Thread(target=self.accept, daemon=True).start()

  def open(self, port=0):
    self.sock = socket.socket(); self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    self.sock.bind(("127.0.0.1", port)); self.sock.listen(64); self.sock.settimeout(.2); self.port = self.sock.getsockname()[1]

  def is_down(self):
    return self.down is not None and (self.back is None or time.time() - self.down < self.back)

  def accept(self):
    while True:
      if self.fault == "refused" and self.is_down():
        if self.sock: self.sock.close(); self.sock = None
        time.sleep(.05); continue
      if not self.sock: self.open(self.port)
      try: c, a = self.sock.accept()
      except (TimeoutError, OSError): continue
      c.settimeout(None)
      threading.Thread(target=self.serve, args=(c, a), daemon=True).start()

  def serve(self, c, a):
    try: type("H", (Handler,), {"svc": self})(c, a, None)
    except OSError: pass
    finally:
      try: c.shutdown(socket.SHUT_RDWR)
      except OSError: pass
      c.close()


class Handler(BaseHTTPRequestHandler):
  protocol_version, svc, think = "HTTP/1.1", None, False
  def log_message(self, *a): pass

  def reply(self, code, data, kind="application/json"):
    data = data if isinstance(data, bytes) else json.dumps(data).encode()
    self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(data)))
    self.send_header("Connection", "close"); self.end_headers(); self.wfile.write(data); self.close_connection = True

  def do_HEAD(self): self.reply(200, b"")
  def do_GET(self):
    if self.svc.fault not in ("quiet", "mute") and self.svc.is_down() and self.fail(): return
    self.reply(200, {"object": "list", "data": [{"id": "fake", "object": "model", "type": "model", "display_name": "fake"}], "models": [{"name": "models/fake"}]})

  def fail(self):
    s = self.svc; s.hits += 1; s.log.append(round(time.time() - s.down, 1)); self.close_connection = True
    if s.fault == "refused": return True
    if s.fault == "silent":
      while s.is_down(): time.sleep(.5)
      return True
    code = int(s.fault); word = {529: "overloaded_error", 429: "rate_limit_error"}.get(code, "api_error")
    status = {429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}.get(code, "INTERNAL")
    self.reply(code, {"type": "error", "error": {"type": word, "message": "The service is down", "code": code if "v1beta" in self.path else word, "status": status}})
    return True

  def do_POST(self):
    s = self.svc
    if "chunked" in self.headers.get("Transfer-Encoding", ""):
      raw = b""
      while (n := int(self.rfile.readline().split(b";")[0], 16)): raw += self.rfile.read(n); self.rfile.readline()
      self.rfile.readline()
    else: raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
    enc = self.headers.get("Content-Encoding", "")
    if "gzip" in enc: import gzip; raw = gzip.decompress(raw)
    if "zstd" in enc:
      raw = subprocess.run(["zstd", "-dc"], input=raw, capture_output=True).stdout
    try: body = json.loads(raw or b"{}")
    except ValueError: body = {}
    text = raw.decode("utf-8", "replace")
    if os.environ.get("SHOW"): print("POST", self.path, len(raw), [n for n, _ in tools_of(body)][:12], file=sys.stderr)
    if "count_tokens" in self.path or "countTokens" in self.path:
      return self.reply(200, {"input_tokens": 100, "totalTokens": 100})
    model = re.search(r"/(messages|chat/completions|responses|models/[^/]*[gG]enerateContent)", self.path)
    if not model: return self.reply(200, {})   # telemetry and the like
    ran = re.search(r'"tool_result"|"function_call_output"|"custom_tool_call_output"|"role": ?"tool"|"functionResponse"|"shell_call_output"', text)
    if ran and s.down is None and s.fault != "none": s.down = time.time()
    if s.fault in ("quiet", "mute"):
      self.think = bool(ran and tools_of(body))
      if self.think: s.hits += 1; s.log.append(round(time.time() - s.down, 1))
      if self.think and (s.fault == "mute" or not (body.get("stream") or "stream" in self.path)): time.sleep(s.back); self.think = False
    elif s.is_down() and self.fail(): return
    call, say = None, "ok"
    if tools_of(body):
      s.calls += 1
      if not ran: call = shell_call(body, "echo started > started.txt")
      elif "COMPLETE_TASK_AND_SUBMIT" in text: call = shell_call(body, DONE_CMD)
      else: say = "ALLDONE"
      if not ran and not call: say = "no shell tool: " + ", ".join(n for n, _ in tools_of(body))
    getattr(self, {"m": "anthropic", "c": "chat", "r": "openai_responses"}.get(model[1][0] if "enerateContent" not in model[1] else "g", "gemini"))(body, call, say)

  def sse(self, events, named=False):
    line = lambda e: ((f"event: {e['type']}\n" if named else "") + "data: " + (e if isinstance(e, str) else json.dumps(e)) + "\n\n").encode()
    if not self.think: return self.reply(200, b"".join(map(line, events)), "text/event-stream")
    self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Connection", "close"); self.end_headers(); self.close_connection = True
    first = events[0]; end = time.time() + self.svc.back
    if "choices" in first: self.wfile.write(line({**first, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]}))
    elif named: self.wfile.write(line(events.pop(0)))
    while (left := end - time.time()) > 0:
      time.sleep(min(10, left))
      if first.get("type") == "message_start": self.wfile.write(line({"type": "ping"}))
    self.wfile.write(b"".join(map(line, events)))

  def anthropic(self, body, call, say):
    use = {"input_tokens": 10, "output_tokens": 5}
    block = {"type": "tool_use", "id": "toolu_1", "name": call[0], "input": call[1]} if call else {"type": "text", "text": say}
    msg = {"id": "msg_%d" % time.time_ns(), "type": "message", "role": "assistant", "model": body.get("model", "fake"), "content": [block], "stop_reason": "tool_use" if call else "end_turn", "stop_sequence": None, "usage": use}
    if not body.get("stream"): return self.reply(200, msg)
    start = {**block, "input": {}} if call else {"type": "text", "text": ""}
    delta = {"type": "input_json_delta", "partial_json": json.dumps(call[1])} if call else {"type": "text_delta", "text": say}
    self.sse([{"type": "message_start", "message": {**msg, "content": [], "stop_reason": None}}, {"type": "content_block_start", "index": 0, "content_block": start},
              {"type": "content_block_delta", "index": 0, "delta": delta}, {"type": "content_block_stop", "index": 0},
              {"type": "message_delta", "delta": {"stop_reason": msg["stop_reason"], "stop_sequence": None}, "usage": use}, {"type": "message_stop"}], named=True)

  def chat(self, body, call, say):
    fn = [{"index": 0, "id": "call_1", "type": "function", "function": {"name": call[0], "arguments": json.dumps(call[1])}}] if call else None
    msg = {"role": "assistant", "content": None if call else say, **({"tool_calls": fn} if call else {})}
    top = {"id": "c1", "created": int(time.time()), "model": body.get("model", "fake")}; end = "tool_calls" if call else "stop"
    use = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    if not body.get("stream"): return self.reply(200, {**top, "object": "chat.completion", "choices": [{"index": 0, "message": msg, "finish_reason": end}], "usage": use})
    top["object"] = "chat.completion.chunk"
    self.sse([{**top, "choices": [{"index": 0, "delta": msg, "finish_reason": None}]}, {**top, "choices": [{"index": 0, "delta": {}, "finish_reason": end}], "usage": use}, "[DONE]"])

  def openai_responses(self, body, call, say):
    item = ({"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": call[0], "arguments": json.dumps(call[1]), "status": "completed"} if call else
            {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": say, "annotations": []}]})
    r = {"id": "resp_%d" % time.time_ns(), "object": "response", "status": "completed", "model": body.get("model", "fake"), "output": [item], "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}}
    if not body.get("stream"): return self.reply(200, r)
    self.sse([{"type": "response.created", "response": {**r, "status": "in_progress", "output": []}}, {"type": "response.output_item.added", "output_index": 0, "item": item},
              {"type": "response.output_item.done", "output_index": 0, "item": item}, {"type": "response.completed", "response": r}], named=True)

  def gemini(self, body, call, say):
    part = {"functionCall": {"name": call[0], "args": call[1]}} if call else {"text": say}
    r = {"candidates": [{"index": 0, "content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15}, "modelVersion": "fake"}
    self.sse([r]) if "stream" in self.path else self.reply(200, r)


# name: (command, environment, {file under HOME: contents}); @@ is the address. Only the address is changed.
# A name with a + is the same agent with one setting changed.
AGENTS = {
  "claude": (["claude", "-p", "TASK", "--dangerously-skip-permissions"], {"ANTHROPIC_BASE_URL": "@@", "ANTHROPIC_API_KEY": "sk-ant-fake"}, {}),
  "codex": (["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", "TASK"], {"FAKE_KEY": "fake"}, {".codex/config.toml":
    'model = "gpt-5.5"\nmodel_provider = "fake"\n[model_providers.fake]\nname = "fake"\nbase_url = "@@/v1"\nwire_api = "responses"\nenv_key = "FAKE_KEY"\n'}),
  "claude+watchdog": (["claude", "-p", "TASK", "--dangerously-skip-permissions"], {"ANTHROPIC_BASE_URL": "@@", "ANTHROPIC_API_KEY": "sk-ant-fake", "CLAUDE_CODE_RETRY_WATCHDOG": "1"}, {}),
  "codex+retries": (["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", "TASK"], {"FAKE_KEY": "fake"}, {".codex/config.toml":
    'model = "gpt-5.5"\nmodel_provider = "fake"\n[model_providers.fake]\nname = "fake"\nbase_url = "@@/v1"\nwire_api = "responses"\nenv_key = "FAKE_KEY"\nrequest_max_retries = 100\nstream_max_retries = 100\n'}),
  "opencode": (["opencode", "run", "-m", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".config/opencode/opencode.json":
    json.dumps({"permission": "allow", "provider": {"anthropic": {"options": {"baseURL": "@@/v1", "apiKey": "fake"}}}})}),
  "gemini": (["gemini", "-p", "TASK", "--yolo", "--skip-trust"], {"GOOGLE_GEMINI_BASE_URL": "@@", "GEMINI_API_KEY": "fake"}, {".gemini/settings.json":
    json.dumps({"security": {"auth": {"selectedType": "gemini-api-key"}}})}),
  "qwen": (["qwen", "-p", "TASK", "--yolo", "--auth-type", "openai"], {"OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "OPENAI_MODEL": "fake"}, {}),
  "crush": (["crush", "run", "-m", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".config/crush/crush.json":
    json.dumps({"providers": {"anthropic": {"base_url": "@@", "api_key": "fake"}}})}),
  # +wait: each agent's own settings for a healthy model that thinks for long (faults quiet and mute)
  "claude+wait": (["claude", "-p", "TASK", "--dangerously-skip-permissions"], {"ANTHROPIC_BASE_URL": "@@", "ANTHROPIC_API_KEY": "sk-ant-fake", "CLAUDE_STREAM_IDLE_TIMEOUT_MS": "1800000", "API_FORCE_IDLE_TIMEOUT": "0", "API_TIMEOUT_MS": "3600000"}, {}),
  "codex+wait": (["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox", "TASK"], {"FAKE_KEY": "fake"}, {".codex/config.toml":
    'model = "gpt-5.5"\nmodel_provider = "fake"\n[model_providers.fake]\nname = "fake"\nbase_url = "@@/v1"\nwire_api = "responses"\nenv_key = "FAKE_KEY"\nstream_idle_timeout_ms = 3600000\n'}),
  "gemini+wait": (["gemini", "-p", "TASK", "--yolo", "--skip-trust"], {"GOOGLE_GEMINI_BASE_URL": "@@", "GEMINI_API_KEY": "fake"}, {".gemini/settings.json":
    json.dumps({"model": {"requestTimeoutMs": 3600000}, "security": {"auth": {"selectedType": "gemini-api-key"}}})}),
  "opencode+wait": (["opencode", "run", "-m", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".config/opencode/opencode.json":
    json.dumps({"permission": "allow", "provider": {"anthropic": {"options": {"baseURL": "@@/v1", "apiKey": "fake", "headerTimeout": False}}}})}),
  "qwen+wait": (["qwen", "-p", "TASK", "--yolo", "--auth-type", "openai"], {"OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "OPENAI_MODEL": "fake", "QWEN_STREAM_IDLE_TIMEOUT_MS": "0"}, {".qwen/settings.json":
    json.dumps({"model": {"generationConfig": {"timeout": 3600000}}})}),
  "mini+wait": (["mini", "-y", "--exit-immediately", "-c", "mini.yaml", "-c", "model.model_kwargs.timeout=3600", "-m", "openai/gpt-4o", "-t", "TASK"], {"OPENAI_API_BASE": "@@/v1", "OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "MSWEA_CONFIGURED": "true", "MSWEA_COST_TRACKING": "ignore_errors"}, {}),
  "crush+timeout": (["crush", "run", "-m", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".config/crush/crush.json":
    json.dumps({"options": {"request_timeout": 0}, "providers": {"anthropic": {"base_url": "@@", "api_key": "fake"}}})}),
  "pi": (["pi", "-p", "--model", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".pi/agent/models.json":
    json.dumps({"providers": {"anthropic": {"baseUrl": "@@"}}})}),
  "mini": (["mini", "-y", "--exit-immediately", "-m", "openai/gpt-4o", "-t", "TASK"], {"OPENAI_API_BASE": "@@/v1", "OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "MSWEA_CONFIGURED": "true", "MSWEA_COST_TRACKING": "ignore_errors"}, {}),
  "hermes": (["hermes", "chat", "-q", "TASK", "--yolo"], {"OPENAI_API_KEY": "fake"}, {".hermes/config.yaml":
    'model:\n  default: fake\n  provider: custom\n  base_url: @@/v1\n  api_key: fake\n'}),
  "claude+timeout": (["claude", "-p", "TASK", "--dangerously-skip-permissions"], {"ANTHROPIC_BASE_URL": "@@", "ANTHROPIC_API_KEY": "sk-ant-fake", "API_TIMEOUT_MS": "21600000"}, {}),
  "qwen+lifetime": (["qwen", "-p", "TASK", "--yolo", "--auth-type", "openai"], {"OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "OPENAI_MODEL": "fake", "QWEN_STREAM_MAX_LIFETIME_MS": "0"}, {}),
  "claude+sonnet": (["claude", "-p", "TASK", "--dangerously-skip-permissions", "--model", "sonnet"], {"ANTHROPIC_BASE_URL": "@@", "ANTHROPIC_API_KEY": "sk-ant-fake"}, {}),
  "gemini+model+retries": (["gemini", "-m", "gemini-2.5-pro", "-p", "TASK", "--yolo", "--skip-trust"], {"GOOGLE_GEMINI_BASE_URL": "@@", "GEMINI_API_KEY": "fake"}, {".gemini/settings.json":
    json.dumps({"general": {"maxAttempts": 10}, "security": {"auth": {"selectedType": "gemini-api-key"}}})}),
  "gemini+retries": (["gemini", "-p", "TASK", "--yolo", "--skip-trust"], {"GOOGLE_GEMINI_BASE_URL": "@@", "GEMINI_API_KEY": "fake"}, {".gemini/settings.json":
    json.dumps({"general": {"maxAttempts": 10}, "security": {"auth": {"selectedType": "gemini-api-key"}}})}),
  "qwen+retries": (["qwen", "-p", "TASK", "--yolo", "--auth-type", "openai"], {"OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "OPENAI_MODEL": "fake"}, {".qwen/settings.json":
    json.dumps({"model": {"generationConfig": {"maxRetries": 100}}})}),
  "pi+retries": (["pi", "-p", "--model", "anthropic/claude-haiku-5-5", "TASK"], {"ANTHROPIC_API_KEY": "fake"}, {".pi/agent/models.json":
    json.dumps({"providers": {"anthropic": {"baseUrl": "@@"}}}), ".pi/agent/settings.json": json.dumps({"retry": {"enabled": True, "maxRetries": 10}})}),
  "mini+retries": (["mini", "-y", "--exit-immediately", "-m", "openai/gpt-4o", "-t", "TASK"], {"OPENAI_API_BASE": "@@/v1", "OPENAI_BASE_URL": "@@/v1", "OPENAI_API_KEY": "fake", "MSWEA_CONFIGURED": "true", "MSWEA_COST_TRACKING": "ignore_errors", "MSWEA_MODEL_RETRY_STOP_AFTER_ATTEMPT": "100"}, {}),
  "hermes+retries": (["hermes", "chat", "-q", "TASK", "--yolo"], {"OPENAI_API_KEY": "fake"}, {".hermes/config.yaml":
    'model:\n  default: fake\n  provider: custom\n  base_url: @@/v1\n  api_key: fake\nagent:\n  api_max_retries: 100\n'}),
  "hermes+quiet": (["hermes", "chat", "-Q", "-q", "TASK", "--yolo"], {"OPENAI_API_KEY": "fake"}, {".hermes/config.yaml":
    'model:\n  default: fake\n  provider: custom\n  base_url: @@/v1\n  api_key: fake\n'}),
  "hermes+oneshot": (["hermes", "-z", "TASK", "--yolo"], {"OPENAI_API_KEY": "fake"}, {".hermes/config.yaml":
    'model:\n  default: fake\n  provider: custom\n  base_url: @@/v1\n  api_key: fake\n'}),
}
TASK = "Run the shell command: echo started > started.txt . Then say ALLDONE."


def main():
  name, fault = sys.argv[1:3]; cap = float(sys.argv[3]) if len(sys.argv) > 3 else 1800; back = float(sys.argv[4]) if len(sys.argv) > 4 else None
  svc = Service(fault, back); url = f"http://127.0.0.1:{svc.port}"; held = None
  if os.environ.get("HOLD"):   # put hold.py between the agent and the service
    held = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hold.py"), url, "0"], stdout=subprocess.PIPE, text=True)
    url = held.stdout.readline().split()[0]
  home = tempfile.mkdtemp(prefix=f"giveup-{name}-{fault}-", dir=os.environ.get("TMP_ROOT")); work = home + "/work"; os.mkdir(work)
  fill = lambda s: s.replace("@@", url).replace("HOME", home) if s != "TASK" else TASK
  cmd, env, files = AGENTS[name]
  for path, text in files.items():
    os.makedirs(os.path.dirname(f"{home}/{path}"), exist_ok=True); open(f"{home}/{path}", "w").write(text.replace("@@", url))
  env = {"PATH": os.environ["PATH"], "HOME": home, "TERM": "dumb", "LANG": "C.UTF-8", "NO_COLOR": "1", **{k: v.replace("@@", url) for k, v in env.items()}}
  cmd = [os.environ.get("BIN", cmd[0])] + [fill(c) for c in cmd[1:]]
  if name.startswith("opencode") and not os.environ.get("COLD"):
    # On first use OpenCode installs its plugin package into the config folder and stands still for minutes, retries included. Do that before the clock.
    v = subprocess.run([cmd[0], "--version"], env=env, capture_output=True, text=True).stdout.strip()
    subprocess.run(["npm", "install", "--silent", "--prefix", home + "/.config/opencode", "@opencode-ai/plugin@" + v], env=env, stdin=subprocess.DEVNULL, check=True)
  log = open(home + "/agent.log", "wb"); t0 = time.time()
  p = subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
  while p.poll() is None and time.time() - (svc.down or t0) < (cap if svc.down else max(cap, 300)): time.sleep(.05)
  end = time.time(); code = p.returncode
  try: os.killpg(p.pid, signal.SIGKILL)
  except OSError: pass
  if held: held.kill(); held = held.stdout.read()[-2000:]
  out = open(home + "/agent.log", errors="replace").read()
  row = {"agent": name, "fault": fault, "quit_after_s": round(end - svc.down, 1) if svc.down and code is not None and not back else None, "ran_s": round(end - t0, 1), "exit": code,
         "still_trying": code is None, "requests_while_down": svc.hits, "last_request_s": svc.log[-1] if svc.log else None, "request_times": svc.log[:60], "first_step_done": os.path.exists(work + "/started.txt"), "finished": code == 0 and "ALLDONE" in out.replace(TASK, ""), "back_s": back, "last_words": out.strip()[-300:], "hold_said": held, "home": home}
  print(json.dumps(row), flush=True)


if __name__ == "__main__": main()
