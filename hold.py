#!/usr/bin/env python3
"""hold.py UPSTREAM [PORT] [HOURS]: keeps a coding agent waiting while its model service is down.

  python3 hold.py https://api.anthropic.com 8788      then  ANTHROPIC_BASE_URL=http://127.0.0.1:8788 claude -p "..."

Everything passes through unchanged. When the service refuses the connection or answers 429, 5xx or 529, the agent does not
hear about it: the proxy answers 200, sends something harmless every 10 seconds (the protocol's own empty event, or a space before JSON),
asks the service again, and passes the real answer on when it comes. It gives up after HOURS (default 6).
Listens on 127.0.0.1 only. Writes no request, key or answer anywhere. Python 3, nothing to install. Made by SLIME.
"""
import http.client, select, socket, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

AGAIN = {408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade", "host", "content-length", "accept-encoding"}
BEAT, SILENT = 10, 600      # seconds between signs of life; seconds a started stream may say nothing
KEEP = 60, 15, 4            # look for a dead line after 60 quiet seconds, every 15 seconds, 4 times
# A request that streams nothing may take longer than SILENT and is never sent twice for being slow, only when the line is dead.

# Many clients count events, not bytes, and quit after five minutes without one. Each protocol has an event that means nothing.
EMPTY = [("/messages", b'event: ping\ndata: {"type":"ping"}\n\n'), ("/responses", b'event: keepalive\ndata: {"type":"keepalive"}\n\n'),
         ("/completions", b'data: {"id":"wait","object":"chat.completion.chunk","created":0,"model":"wait","choices":[]}\n\n')]


def watch(s):
  """The system asks the other machine now and then whether the line still exists, and breaks it off when nothing comes back."""
  s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
  for names, value in zip((("TCP_KEEPIDLE", "TCP_KEEPALIVE"), ("TCP_KEEPINTVL",), ("TCP_KEEPCNT",)), KEEP):
    for n in names:
      if hasattr(socket, n): s.setsockopt(socket.IPPROTO_TCP, getattr(socket, n), value); break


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

  def ask(self, raw):
    """One try at the service. Returns (connection, response)."""
    u = self.up; kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    c = kind(u.hostname, u.port, timeout=30)
    heads = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
    heads["Accept-Encoding"] = "identity"                        # we may have promised plain text already
    if raw or self.command != "GET": heads["Content-Length"] = str(len(raw))
    got = []
    def go():
      try:
        c.connect(); s = c.sock; s.settimeout(SILENT if self.sse else self.hours * 3600); watch(s)
        c.request(self.command, u.path.rstrip("/") + self.path, raw, heads); got.append(c.getresponse())
      except Exception as e: got.append(e)
    t = threading.Thread(target=go, daemon=True); t.start()
    try:
      while t.join(BEAT) or t.is_alive(): self.beat()           # the service is thinking, or hangs
    except Gone:
      if c.sock: c.sock.close()
      raise
    if isinstance(got[0], Exception): c.close(); raise got[0]
    return c, got[0]

  def beat(self):
    """While the agent has already been told 200: a sign of life. Before that: only look whether it is still there."""
    try:
      if self.started: self.wfile.write(b"%x\r\n%s\r\n" % (len(self.sign), self.sign)); self.wfile.flush()
      elif select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK): raise Gone
    except OSError: raise Gone

  def start(self):
    self.started = True; self.send_response(200)
    self.send_header("Content-Type", "text/event-stream" if self.sse else "application/json")
    self.send_header("Transfer-Encoding", "chunked"); self.send_header("Connection", "close"); self.end_headers(); self.beat()

  def handle_any(self):
    self.close_connection = True; self.started = False; raw = self.body(); begin = time.time(); wait = 1
    model = self.command == "POST" and any(w in self.path for w in ("/messages", "/completions", "/responses", "enerateContent")) and "ount" not in self.path
    self.sse = b'"stream":true' in raw.replace(b" ", b"") or "alt=sse" in self.path or "text/event-stream" in self.headers.get("Accept", "")
    self.sign = next((sign for part, sign in EMPTY if part in self.path), b": waiting\n\n") if self.sse else b" "
    try:
      while True:
        c, r, why, after = None, None, "", 0
        try: c, r = self.ask(raw)
        except (OSError, http.client.HTTPException) as e: why = type(e).__name__
        if r is not None and r.status not in AGAIN: break
        if r is not None:
          why = "HTTP %d" % r.status; ra = r.getheader("retry-after") or ""; after = float(ra) if ra.isdigit() else 0
        if not model or time.time() - begin > self.hours * 3600: break
        if c: c.close()
        if not self.started: self.start(); print(time.strftime("%H:%M:%S"), why + ", holding the agent", flush=True)
        end = time.time() + max(wait, after); wait = min(wait * 2, 30)
        while time.time() < end: time.sleep(min(BEAT, max(0, end - time.time()))); self.beat()
      if self.started: print(time.strftime("%H:%M:%S"), "answered after %d s" % (time.time() - begin) if r is not None and r.status not in AGAIN else "gave up: " + why, flush=True)
      if r is None:
        if not self.started: self.send_error(502, why)
        return                                                    # cut the stream: the agent sees a broken answer, not a finished one
      if self.started and r.status != 200: r.read(); c.close(); return
      bare = self.command == "HEAD" or r.status in (204, 304)
      if not self.started:
        self.send_response(r.status)
        for k, v in r.getheaders():
          if k.lower() not in HOP: self.send_header(k, v)
        if not bare: self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close"); self.end_headers()
      while (d := r.read1(65536)): self.wfile.write(b"%x\r\n%s\r\n" % (len(d), d)); self.wfile.flush()
      if not r.length and not bare: self.wfile.write(b"0\r\n\r\n")             # an answer that broke off stays broken off
      c.close()
    except (Gone, OSError, http.client.HTTPException): pass

  do_GET = do_POST = do_HEAD = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = handle_any


if __name__ == "__main__":
  if len(sys.argv) < 2: sys.exit(__doc__)
  Hold.up = urllib.parse.urlsplit(sys.argv[1]); Hold.hours = float(sys.argv[3]) if len(sys.argv) > 3 else 6.0
  s = ThreadingHTTPServer(("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 8788), Hold); s.daemon_threads = True
  print("http://127.0.0.1:%d -> %s" % (s.server_port, sys.argv[1]), flush=True); s.serve_forever()
