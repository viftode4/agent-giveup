"""python3 test_hold.py: hold.py against a small service that misbehaves in seven ways, or thinks for long. About two minutes, no network."""
import http.client, json, os, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
seen = {}
class S(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  def log_message(self, *a): pass
  def say(self, code, body=b"{}", **h):
    self.send_response(code); [self.send_header(k.replace("_", "-"), v) for k, v in h.items()]; self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
  def do_HEAD(self): self.send_response(200); self.send_header("Content-Length", "5"); self.end_headers()
  def do_POST(self):
    self.rfile.read(int(self.headers["Content-Length"])); how = self.path.split("/")[1]; n = seen[how] = seen.get(how, 0) + 1
    if how == "twice" and n < 3: return self.say(529)
    if how == "after" and n < 2: seen["t"] = time.time(); return self.say(429, retry_after="5")
    if how == "after": seen["t"] = time.time() - seen["t"]
    if how == "bad": return self.say(400, b'{"error":"bad"}')
    if how == "thenbad": return self.say(500 if n < 2 else 400, b'{"error":"bad"}')
    if how == "late" and n < 2: return self.say(500)
    if how == "late": time.sleep(5)
    if how == "slow" and n < 2: return self.say(500)
    if how == "slow": time.sleep(22)
    if how == "think": time.sleep(6)
    if how == "open":
      self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers(); self.close_connection = True
      self.wfile.write(b"data: start\n\n"); time.sleep(6); self.wfile.write(b"data: end\n\n"); return
    if how == "bare":
      self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers(); self.close_connection = True
      self.wfile.write(b'data: {"type":"message_start"}\n\n'); time.sleep(12); self.wfile.write(b'data: {"type":"content_block_start"}\n\n'); return
    if how == "cut": self.send_response(200); self.send_header("Content-Length", "100"); self.end_headers(); self.wfile.write(b"half"); self.close_connection = True; return
    self.say(200, b'{"ok":1}')
ThreadingHTTPServer.handle_error = lambda *a: None
s = ThreadingHTTPServer(("127.0.0.1", 0), S); threading.Thread(target=s.serve_forever, daemon=True).start()
h = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hold.py"), "http://127.0.0.1:%d" % s.server_port, "0"], stdout=subprocess.PIPE, text=True)
port = int(h.stdout.readline().split()[0].rsplit(":", 1)[1])
def ask(how, method="POST", stream=False, path="/v1/messages", patience=60, q=""):
  c = http.client.HTTPConnection("127.0.0.1", port, timeout=patience); c.request(method, "/" + how + path, json.dumps({"stream": stream, "q": q}) if method == "POST" else None); r = c.getresponse()
  try: return r.status, r.read()
  except http.client.IncompleteRead as e: return r.status, "CUT"
bad = 0
def check(name, ok, got): global bad; bad += not ok; print("ok  " if ok else "FAIL", name, got)
r = ask("fine"); check("a good answer passes unchanged", r == (200, b'{"ok":1}'), r)
r = ask("bad"); check("a real mistake (400) passes at once", r == (400, b'{"error":"bad"}'), r)
r = ask("twice"); check("two 529s, then the answer, still valid JSON", r[0] == 200 and json.loads(r[1]) == {"ok": 1} and seen["twice"] == 3, r)
r = ask("twice2".replace("2", ""), path="/v1/other"); seen["twice"] = 0; r = ask("twice", path="/v1/messages/count_tokens"); check("only model calls are held", r[0] == 529, r)
r = ask("after"); check("retry-after 5 is obeyed", seen["t"] >= 5, round(seen["t"], 1))
r = ask("thenbad"); check("held, then a 400: the answer is cut, never passed off as good", r == (200, "CUT"), r)
r = ask("cut"); check("an answer that breaks off stays broken off", r[1] == "CUT", r)
r = ask("slow", stream=True); check("signs of life while the service thinks for 22 s", r[1].count(b"ping") >= 3 and r[1].endswith(b'{"ok":1}'), r)
import hold; hold.SILENT, hold.BEAT = 2, 1; hold.Hold.up = hold.urllib.parse.urlsplit("http://127.0.0.1:%d" % s.server_port)
q = ThreadingHTTPServer(("127.0.0.1", 0), hold.Hold); threading.Thread(target=q.serve_forever, daemon=True).start(); first, port = port, q.server_port
r = ask("late"); check("a slow answer is waited for, not asked for twice", json.loads(r[1] if r[1] != "CUT" else "0") == {"ok": 1} and seen["late"] == 2, (r, seen["late"])); port = first
def hang_up(how, **k):
  try: ask(how, stream=True, patience=2, **k)
  except TimeoutError: pass
hang_up("think"); r = ask("think", stream=True); check("hung up after 2 s, asked again: same thought", r == (200, b'{"ok":1}') and seen["think"] == 1, (r, seen["think"]))
r = ask("think", stream=True); check("asked again after the answer was delivered: a new thought", seen["think"] == 2, seen["think"])
hang_up("think", q="a"); r = ask("think", stream=True, q="b"); check("another question gets its own answer", seen["think"] == 4, seen["think"])
two = [threading.Thread(target=ask, args=("think",), kwargs={"stream": True, "q": "c"}) for _ in "12"]; [x.start() for x in two]; [x.join() for x in two]; check("two at once stay two", seen["think"] == 6, seen["think"])
hang_up("open"); r = ask("open", stream=True); check("hung up halfway: the answer is replayed from its start", r == (200, b"data: start\n\ndata: end\n\n") and seen["open"] == 1, (r, seen["open"]))
r = ask("bare", stream=True); check("a reply that opens and says nothing is held back until its first content", r[1].startswith(b"event: ping") and r[1].endswith(b'message_start"}\n\ndata: {"type":"content_block_start"}\n\n'), r)
seen["slow"] = 1; r = ask("slow", stream=True, path="/v1beta/models/x:streamGenerateContent?alt=sse"); check("Gemini gets blank lines, no comments: its command-line agent chokes on them", r[1].startswith(b"\n\n") and r[1].strip() == b'{"ok":1}', r)
r = ask("x", "HEAD"); check("HEAD has no body", r == (200, b""), r)
h.kill(); print("all good" if not bad else "%d FAILED" % bad); sys.exit(bool(bad))
