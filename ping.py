#!/usr/bin/env python3
"""ping.py QUIET [TIMEOUT]: Crush and a healthy model that is quiet for QUIET seconds. The answer starts, then only Anthropic's own ping every 10 s, then the text.
Prints when Crush asked, and what Crush said in the end. TIMEOUT sets request_timeout in its crush.json (0 is off). No key, no cost."""
import json, os, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
quiet = float(sys.argv[1]); t0 = time.time(); asks = []
class H(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  def log_message(self, *a): pass
  def ev(self, t, d): b = f"event: {t}\ndata: {json.dumps({'type': t, **d})}\n\n".encode(); self.wfile.write(b"%x\r\n%s\r\n" % (len(b), b)); self.wfile.flush()
  def do_GET(self): self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers()
  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); main = bool(body.get("tools"))
    if main: asks.append(round(time.time() - t0, 1)); print("asked at", asks[-1], "s", flush=True)
    self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
    try:
      self.ev("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": body["model"], "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 1}}})
      end = time.time() + (quiet if main else 0)
      while time.time() < end: time.sleep(min(10, max(0, end - time.time()))); self.ev("ping", {})
      self.ev("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}})
      self.ev("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": "HERE IS THE ANSWER"}})
      self.ev("content_block_stop", {"index": 0}); self.ev("message_delta", {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}}); self.ev("message_stop", {})
      self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
    except OSError: print("hung up at", round(time.time() - t0, 1), "s", flush=True)
s = ThreadingHTTPServer(("127.0.0.1", 0), H); s.daemon_threads = True; threading.Thread(target=s.serve_forever, daemon=True).start()
home = tempfile.mkdtemp(prefix="ping-", dir=os.environ.get("TMP_ROOT")); os.makedirs(home + "/.config/crush"); os.mkdir(home + "/work")
json.dump({**({"options": {"request_timeout": int(sys.argv[2])}} if len(sys.argv) > 2 else {}), "providers": {"anthropic": {"base_url": f"http://127.0.0.1:{s.server_port}", "api_key": "fake"}}}, open(home + "/.config/crush/crush.json", "w"))
p = subprocess.run([os.environ.get("BIN", "crush"), "run", "-m", "anthropic/claude-haiku-5-5", "Think, then answer."], cwd=home + "/work", env={"PATH": os.environ["PATH"], "HOME": home, "NO_COLOR": "1", "TERM": "dumb"}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
print(f"quiet {quiet:.0f} s: exit {p.returncode} after {time.time() - t0:.0f} s, asked {len(asks)} times, answer {'delivered' if 'HERE IS THE ANSWER' in p.stdout else 'NOT delivered'}\n{(p.stderr or p.stdout).strip()[-300:]}")
