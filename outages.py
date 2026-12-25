#!/usr/bin/env python3
"""outages.py [YEAR]: how long the model services' own status pages say their incidents lasted. No key; about five minutes.

Counts incidents with errors, slowness or downtime in the Claude API or Claude Code (status.claude.com), and in OpenAI's Chat
Completions, Responses and Codex (status.openai.com). Left out by name: logins, connectors, files, admin pages.
Length: the hours the page itself states, where it does; else from opened to resolved, which runs long.
An incident usually fails some requests, not all. This is how long an agent may have to wait, not how often it dies. Made by SLIME.
"""
import json, re, sys, time, urllib.request
from datetime import datetime as D

def g(u):
  for k in range(5):
    try: return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "outages/1.0"}), timeout=30))
    except Exception as e: time.sleep(3 * (k + 1)); err = e
  raise err

def fetch(year):
  out = {}; p = 1
  while True:
    ms = g("https://status.claude.com/history.json?page=%d" % p)["months"]; p += 1
    for m in ms:
      for i in m["incidents"] if m["year"] == year else []:
        out[i["code"]] = g("https://status.claude.com/incidents/%s.json" % i["code"]); print("\r%d incidents" % len(out), end="", file=sys.stderr); time.sleep(.1)
    if min(m["year"] for m in ms) < year: break
  end = min("%d-12-31T23:59:59Z" % year, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
  print(file=sys.stderr); return out, g("https://status.openai.com/proxy/status.openai.com/component_impacts?start_at=%d-01-01T00:00:00Z&end_at=%s" % (year, end))

NOT=re.compile(r'connector|log.?in|sign.?in|auth|usage data|credential|vault|console|purchas|skill|plugin|files? |admin|analytics|billing|github|desktop|mobile',re.I)   # not about answers from the model
T=lambda s: D.fromisoformat(s.replace('Z','+00:00')).timestamp()/60
BAD=re.compile(r'error|unavailab|outage|degrad|down\b|fail|timeout|timing out|latency|availability',re.I)
PT=re.compile(r'\d?\d:\d\d(?:\s*[AaPp]\.?[Mm]\.?)?\s*P[SD]?T(?:\s+on \w+ \d+)?\s*/?\s*')
W=re.compile(r'(\d?\d):(\d\d)\s*(?:UTC)?(?:\s+on \w+ \d+)?\s*(?:to|through to|through|until|and|–|-|—)\s*(?:approximately\s*)?(\d?\d):(\d\d)\s*UTC')
def stated(i):
  a,b=T(i['created_at']),T(i['resolved_at'] or i['updated_at'])
  if b-a>1440: return None
  for u in i['incident_updates']:
    m=W.findall(PT.sub('',u['body']))
    if m:
      n=sum(((int(c)*60+int(d))-(int(x)*60+int(y)))%1440 for x,y,c,d in m); return n if 0<n<=b-a+360 else None
def claude(f):
  for c,i in f.items():
    if BAD.search(i['name']) and not NOT.search(i['name']) and {'Claude API (api.anthropic.com)','Claude Code'}&{x['name'] for x in i['components']}:
      a=T(i['created_at']); r=T(i['resolved_at'] or i['updated_at']); s=stated(i); fix=T(i['monitoring_at'])-a if i.get('monitoring_at') else None
      yield dict(id=c,name=i['name'],start=a,opened=r-a,stated=s,fix=fix,major=any(x['new_status']=='major_outage' for u in i['incident_updates'] for x in u.get('affected_components') or []))
def openai(f):
  d=f; names={x['id']:x['name'] for x in d['incident_links']}; keep={'01JMXBRMFE6N2NNT7DG6XZQ6PW','01JP8CD9JR3HR6Y7G4Q75N4DVW','01KMP3KP5MGE23B80K1EK4S8PV','01KMKFAMWKNQ84Z1766MV08ZDE'}  # Chat Completions, Responses, Codex API, Codex CLI
  g={}
  for c in d['component_impacts']:
    if c['component_id'] in keep and c['end_at']: g.setdefault(c['status_page_incident_id'],[]).append(c)
  for k,v in g.items():
    n=names.get(k,'?')
    if BAD.search(n) and not NOT.search(n):
      a=min(T(c['start_at']) for c in v); b=max(T(c['end_at']) for c in v); yield dict(id=k,name=n,start=a,opened=b-a,stated=None,fix=None,major=any('outage' in c['status'] for c in v))
def show(t,x):
  x=sorted(x); n=len(x); q=lambda p:x[min(n-1,int(p*n))]
  print(f'{t:44s} n {n:3d}  quarter {q(.25):4.0f}  half {q(.5):4.0f}  9 of 10 {q(.9):5.0f} min | over by:',' '.join(f'{w}min {100*sum(v<=w for v in x)/n:.0f}%' for w in (4.5,5,30,60,120,360)))
def hours(r):
  e=0;tot=0
  for a,b in sorted((i['start'],i['start']+(i['stated'] or i['opened'])) for i in r): tot+=max(0,b-max(a,e)); e=max(e,b)
  return tot/60

if __name__=='__main__':
  a, b = fetch(int(sys.argv[1]) if len(sys.argv) > 1 else time.gmtime().tm_year)
  c, o = list(claude(a)), list(openai(b))
  show('Anthropic', [i['stated'] or i['opened'] for i in c]); show('  only those with stated hours', [i['stated'] for i in c if i['stated']])
  show('OpenAI', [i['opened'] for i in o]); print('hours with one open: Anthropic %.0f, OpenAI %.0f' % (hours(c), hours(o)))
