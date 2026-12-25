#!/usr/bin/env python3
"""hold.py UPSTREAM [PORT] [HOURS]: keeps a coding agent waiting while its model service is down, or thinks for long.

  python3 hold.py https://api.anthropic.com 8788      then  ANTHROPIC_BASE_URL=http://127.0.0.1:8788 claude -p "..."

Everything passes through unchanged. When the service refuses the connection or answers 429, 5xx or 529, the agent does not
hear about it: the proxy answers 200, sends something harmless every 10 seconds (the protocol's own empty event, or a space before JSON),
asks the service again, and passes the real answer on when it comes. It gives up after HOURS (default 6).
The same signs of life go out while a healthy model thinks. If the agent hangs up all the same and asks the same question again,
it gets the thought already under way, not a new one.
Listens on 127.0.0.1 only. Writes no request, key or answer anywhere. Python 3, nothing to install. Made by SLIME.
"""
import hashlib, http.client, select, socket, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AGAIN = {408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}
BEAT, EARLY = 10, 20        # seconds between signs of life; seconds without an answer before the first one
SILENT = 1080               # seconds a stream may say nothing at all before the service is asked again
LINGER = 300                # seconds a request stays open after the agent hung up, so that it can be joined
KEEP = 60, 15, 4            # look for a dead line after 60 quiet seconds, every 15 seconds, 4 times
# A request that does not stream may take longer than SILENT and is never sent twice for being slow, only when the line is dead.

# Crush waits five minutes for a reply to open and two for its first words, so a reply that has opened and says nothing yet is held back.
# Many clients count events, not bytes, and quit after five minutes without one. Each protocol has an event that means nothing.
EMPTY = [("/messages", b'event: ping\ndata: {"type":"ping"}\n\n'), ("/responses", b'event: keepalive\ndata: {"type":"keepalive"}\n\n'),
         ("/completions", b'data: {"id":"wait","object":"chat.completion.chunk","created":0,"model":"wait","choices":[]}\n\n')]
OPEN, LOCK = {}, threading.Lock()


def say(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)


def watch(s):
  """The system asks the other machine now and then whether the line still exists, and breaks it off when nothing comes back."""
  s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
  for names, value in zip((("TCP_KEEPIDLE", "TCP_KEEPALIVE"), ("TCP_KEEPINTVL",), ("TCP_KEEPCNT",)), KEEP):
    for n in names:
      if hasattr(socket, n): s.setsockopt(socket.IPPROTO_TCP, getattr(socket, n), value); break


class Thought(threading.Thread):
  """One question to the service. It lasts until the answer is there, also when the agent that asked has hung up."""
  def __init__(self, agent, key, raw, model, sse):
    super().__init__(daemon=True)
    self.up, self.hours, self.command, self.path = agent.up, agent.hours, agent.command, agent.path
    self.agent, self.key, self.raw, self.model, self.sse = agent, key, raw, model, sse
    self.heads = {k: v for k, v in agent.headers.items() if k.lower() not in HOP}
    self.heads["Accept-Encoding"] = "identity"                   # we may have promised plain text already
    if raw or self.command != "GET": self.heads["Content-Length"] = str(len(raw))
    self.news = threading.Condition(); self.why, self.held, self.dropped, self.c = "", False, False, None
    self.r, self.data, self.over, self.whole, self.given = None, b"", False, False, 0
    self.begin = time.time()

  def tell(self, **k):
    with self.news: self.__dict__.update(k); self.news.notify_all()

  def ask(self):
    u = self.up; kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    self.c = c = kind(u.hostname, u.port, timeout=30); c.connect()
    c.sock.settimeout(SILENT if self.sse else self.hours * 3600); self.sock = c.sock; watch(c.sock)
    c.request(self.command, u.path.rstrip("/") + self.path, self.raw, self.heads)
    return c.getresponse()

  def run(self):
    wait, r = 1, None
    try:
      while not self.dropped:
        r, after = None, 0
        try: r = self.ask()
        except (OSError, http.client.HTTPException) as e: self.why = type(e).__name__
        if r is not None and r.status not in AGAIN: break
        if r is not None:
          self.why = "HTTP %d" % r.status; ra = r.getheader("retry-after") or ""; after = float(ra) if ra.isdigit() else 0
        if not self.model or time.time() - self.begin > self.hours * 3600: break
        self.c.close()
        if not self.held and not self.dropped: say(self.why + ", holding the agent")
        self.tell(held=True); end = time.time() + max(wait, after); wait = min(wait * 2, 30)
        while time.time() < end and not self.dropped: time.sleep(min(1, max(0, end - time.time())))
      if self.held and not self.dropped: say("answered after %d s" % (time.time() - self.begin) if r is not None and r.status not in AGAIN else "gave up: " + self.why)
      if r is None: return
      self.tell(r=r); bare = self.command == "HEAD" or r.status in (204, 304)
      while (d := r.read1(65536)): self.tell(data=self.data + d)
      self.whole = bare or not r.length
    except (OSError, http.client.HTTPException, ValueError, AttributeError): pass
    finally: self.c.close(); self.tell(over=True)

  def left(self, agent):
    """The agent hung up. Wait a while for it to ask the same again."""
    with LOCK:
      if self.agent is not agent: return                         # it already has
      self.agent = None
    if not self.model: return self.drop()
    say("the agent hung up after %d s; keeping its question open for %d s" % (time.time() - self.begin, LINGER))
    t = threading.Timer(LINGER, lambda: self.agent is None and self.drop()); t.daemon = True; t.start()

  def drop(self):
    self.dropped = True; self.forget()
    try: self.sock.shutdown(socket.SHUT_RDWR)
    except (OSError, AttributeError): pass

  def forget(self):
    with LOCK:
      if OPEN.get(self.key) is self: del OPEN[self.key]


class Gone(Exception): "the agent hung up"


class Hold(BaseHTTPRequestHandler):
  protocol_version = "HTTP/1.1"
  up, hours = None, 6.0
  def log_message(self, *a): pass

  def body(self):
    if "chunked" not in self.headers.get("Transfer-Encoding", "").lower():
      return self.rfile.read(int(self.headers.get("Content-Length") or 0))
    raw = b""
    while (n := int(self.rfile.readline().split(b";")[0], 16)): raw += self.rfile.read(n); self.rfile.readline()
    self.rfile.readline(); return raw

  def gone(self):
    try: return bool(select.select([self.connection], [], [], 0)[0]) and not self.connection.recv(1, socket.MSG_PEEK)
    except (OSError, ValueError): return True

  def send(self, d): self.wfile.write(b"%x\r\n%s\r\n" % (len(d), d)); self.wfile.flush(); self.last = time.time()

  def handle_any(self):
    self.close_connection = True; raw = self.body()
    model = self.command == "POST" and any(w in self.path for w in ("/messages", "/completions", "/responses", "enerateContent")) and "ount" not in self.path
    sse = b'"stream":true' in raw.replace(b" ", b"") or "alt=sse" in self.path or "text/event-stream" in self.headers.get("Accept", "")
    sign = next((sign for part, sign in EMPTY if part in self.path), b"\n\n") if sse else b" "   # Gemini CLI reads no comments: blank lines
    key = self.command, self.path, sse, hashlib.sha256(raw).digest()
    with LOCK:
      t = OPEN.get(key)
      if t and not (t.over and t.given == len(t.data)) and (t.agent is None or t.agent.gone()): t.agent = self; say("asked again after %d s: same thought" % (time.time() - t.begin))
      else:
        t = Thought(self, key, raw, model, sse)
        if model: OPEN[key] = t
        t.start()
    try: self.follow(t, model, sse, sign); t.forget()
    except (Gone, OSError): t.left(self)

  def follow(self, t, model, sse, sign):
    begin, sent, seen, promised, headed = time.time(), 0, 0, False, False   # promised: we said 200 before the service did
    while True:
      with t.news:
        if not (t.over or len(t.data) > seen or (t.r or t.held and not promised) and not headed): t.news.wait(1)
        r, data, over = t.r, t.data, t.over; seen = len(data)
      if not sent and not over and sse and "/messages" in self.path and b'"content_block' not in data and b'"error"' not in data: data = b""
      if r and not headed:
        if promised and r.status != 200: return                    # cut the stream: the agent sees a broken answer, not a finished one
        headed = True; bare = self.command == "HEAD" or r.status in (204, 304)
        if not promised:
          self.send_response(r.status)
          for k, v in r.getheaders():
            if k.lower() not in HOP: self.send_header(k, v)
          if not bare: self.send_header("Transfer-Encoding", "chunked")
          self.send_header("Connection", "close"); self.end_headers(); self.last = time.time()
      if len(data) > sent: self.send(data[sent:]); t.given = sent = len(data)
      elif over:
        if not r and not promised: self.send_error(502, t.why)
        if r and t.whole and not bare: self.wfile.write(b"0\r\n\r\n")   # an answer that broke off stays broken off
        return
      elif self.gone(): raise Gone
      elif not headed and not promised:
        if model and (t.held or time.time() - begin >= EARLY):
          promised = True; self.send_response(200)
          self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
          self.send_header("Transfer-Encoding", "chunked"); self.send_header("Connection", "close"); self.end_headers(); self.send(sign)
      elif time.time() - self.last >= BEAT and (promised and not sent or sse and r and r.status == 200 and (not data or data.endswith((b"\n\n", b"\r\n\r\n")))): self.send(sign)

  do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = handle_any


if __name__ == "__main__":
  if len(sys.argv) < 2: sys.exit(__doc__)
  Hold.up = urllib.parse.urlsplit(sys.argv[1]); Hold.hours = float(sys.argv[3]) if len(sys.argv) > 3 else 6.0
  s = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 8788), Hold); s.daemon_threads = True
  print("http://127.0.0.1:%d -> %s" % (s.server_port, sys.argv[1]), flush=True); s.serve_forever()
