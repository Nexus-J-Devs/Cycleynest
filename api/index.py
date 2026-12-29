"""Cycleynest API: Telegram-authenticated, account-scoped cycle tracking."""
import hashlib, hmac, json, os, secrets, time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from statistics import mean
from urllib.parse import parse_qs, parse_qsl, urlparse
from zoneinfo import ZoneInfo
import requests

BOT_TOKEN=os.environ.get("CYCLEY_NEST_BOT_TOKEN","")
WEBHOOK_SECRET=os.environ.get("CYCLEY_NEST_WEBHOOK_SECRET","")
CRON_SECRET=os.environ.get("CRON_SECRET","")
APP_URL=os.environ.get("CYCLEY_NEST_APP_URL","").rstrip("/")
REDIS_URL=os.environ.get("CYCLEY_NEST_REDIS_URL","")
REDIS_TOKEN=os.environ.get("CYCLEY_NEST_REDIS_TOKEN","")
KEY_PREFIX="cycleynest:user:"
MAX_AUTH_AGE=86400
MAX_PROFILES=12
MAX_PERIODS=120
MAX_CHECKINS=730
APP_HTML=(Path(__file__).resolve().parent.parent/"web"/"app.html").read_text(encoding="utf-8")

MOODS={"good","okay","low","stressed","tired","happy","calm","irritable","anxious"}
SYMPTOMS={"cramps","headache","bloating","tenderness","acne","fatigue","nausea","backache","cravings",
          "insomnia","dizziness","diarrhea","constipation","spotting"}
CHOICES={"flow":{"","light","medium","heavy"},"discharge":{"","dry","sticky","creamy","eggwhite","unusual"},
         "sex":{"","none","protected","unprotected"}}
NUMBERS={"pain":(0,5),"temp":(34,42),"weight":(25,300),"sleep":(0,24),"water":(0,30)}
GOALS={"track","conceive","pregnant"}

def _redis(*cmd):
    if not REDIS_URL or not REDIS_TOKEN: raise RuntimeError("Cycleynest storage is not configured")
    r=requests.post(REDIS_URL,headers={"Authorization":f"Bearer {REDIS_TOKEN}"},json=list(cmd),timeout=8)
    r.raise_for_status()
    return r.json().get("result")

def _key(uid): return KEY_PREFIX+str(int(uid))
def _default_profile():
    return {"name":"My Cycle","starts":[],"ends":{},"cycle_length":28,"period_length":5,"goal":"track",
            "remind":False,"remind_fertile":False,"remind_log":False,"onboarded":False,"checkins":[],"journal":[]}
def _empty_account(): return {"schema_version":1,"active_profile_id":"default","profiles":{"default":_default_profile()}}
def _load_raw(uid): return _redis("GET",_key(uid))
def _decode(raw):
    if not raw: return _empty_account()
    d=json.loads(raw)
    if d.get("schema_version")!=1 or not isinstance(d.get("profiles"),dict) or "default" not in d["profiles"]:
        raise ValueError("Invalid account record")
    return d
_CAS="""local current=redis.call('GET',KEYS[1]); if (current or '')~=ARGV[1] then return 0 end; redis.call('SET',KEYS[1],ARGV[2]); return 1"""
def _save(uid,old,d):
    encoded=json.dumps(d,separators=(",",":"),ensure_ascii=False)
    return int(_redis("EVAL",_CAS,1,_key(uid),old or "",encoded))==1
def _delete(uid): _redis("DEL",_key(uid))

def verify_init_data(raw):
    if not BOT_TOKEN or not raw: return None
    try:
        pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True)
        data=dict(pairs); supplied=data.pop("hash",None)
        if not supplied: return None
        now=int(time.time()); auth_date=int(data.get("auth_date","0"))
        if auth_date>now+30 or now-auth_date>MAX_AUTH_AGE: return None
        check="\n".join(f"{k}={v}" for k,v in sorted(data.items()))
        secret=hmac.new(b"WebAppData",BOT_TOKEN.encode(),hashlib.sha256).digest()
        expected=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,supplied): return None
        uid=int(json.loads(data["user"])["id"])
        return uid if uid>0 else None
    except (ValueError,TypeError,KeyError): return None

def _today(): return date.today()
def _zone_today(tz):
    try: return datetime.now(ZoneInfo(tz)).date()
    except Exception: return _today()
def _client_today(b):
    """The viewer's local date; the server runs on UTC, which lags Lagos by an hour."""
    base=_today()
    try: d=date.fromisoformat(b["today"])
    except (KeyError,ValueError,TypeError): return base
    return d if abs((d-base).days)<=1 else base

def predict(p,today):
    """Calendar-method estimate. Mirrors derive() in web/app.html."""
    starts=sorted(set(p.get("starts") or []))
    gaps=[(date.fromisoformat(b)-date.fromisoformat(a)).days for a,b in zip(starts,starts[1:])]
    gaps=[n for n in gaps if 15<=n<=60][-6:]
    cycle=round(mean(gaps)+1e-9) if gaps else int(p.get("cycle_length",28))
    if not starts: return {"cycle":cycle,"next":None}
    nxt=date.fromisoformat(starts[-1])+timedelta(days=cycle); ov=nxt-timedelta(days=14)
    return {"cycle":cycle,"next":nxt,"days":(nxt-today).days,"fertile_start":ov-timedelta(days=5),"ovulation":ov}

def _state(account,today):
    pid=account.get("active_profile_id","default"); profiles=account["profiles"]
    p={**_default_profile(),**profiles[pid]}
    p["starts"]=sorted(set(p["starts"]))
    if p["starts"]: p["onboarded"]=True
    return {**p,"today":today.isoformat(),"profile_id":pid,"profile_name":p["name"],
            "profiles":[{"id":k,"name":v.get("name","Profile")} for k,v in profiles.items()]}

def _name_error(profiles,name,skip=None):
    if not name or len(name)>30: return "invalid_profile_name"
    if name.casefold() in {p.get("name","").casefold() for k,p in profiles.items() if k!=skip}: return "duplicate_profile_name"

def _past(value,today,limit=1100):
    d=date.fromisoformat(str(value))
    if d>today: raise ValueError("future")
    if (today-d).days>limit: raise ValueError("too_old")
    return d

def _add_start(p,d):
    starts=p.setdefault("starts",[])
    if d.isoformat() in starts: return
    if any(abs((d-date.fromisoformat(s)).days)<10 for s in starts): raise ValueError("too_close")
    starts.append(d.isoformat()); starts.sort(); del starts[:-MAX_PERIODS]

def _checkin(p,b,today):
    dt=_past(b.get("date",today.isoformat()),today).isoformat()
    old=next((e for e in p.get("checkins",[]) if e.get("date")==dt),{})
    e={"date":dt,"mood":"","symptoms":[],"flow":"","pain":0,"discharge":"","sex":"","temp":None,
       "weight":None,"sleep":None,"water":None,"notes":"",**old}
    if "mood" in b:
        if b["mood"] not in MOODS|{""}: raise ValueError("invalid_checkin")
        e["mood"]=b["mood"]
    if "symptoms" in b:
        s=b["symptoms"]
        if not isinstance(s,list) or any(x not in SYMPTOMS for x in s): raise ValueError("invalid_checkin")
        e["symptoms"]=sorted(set(s))
    for k,allowed in CHOICES.items():
        if k in b:
            if b[k] not in allowed: raise ValueError("invalid_checkin")
            e[k]=b[k]
    for k,(lo,hi) in NUMBERS.items():
        if k not in b: continue
        if b[k] in (None,""): e[k]=0 if k=="pain" else None; continue
        n=float(b[k])
        if not lo<=n<=hi: raise ValueError("invalid_checkin")
        e[k]=int(n) if n.is_integer() else round(n,2)
    if "notes" in b: e["notes"]=str(b["notes"])[:500]
    entries=[x for x in p.get("checkins",[]) if x.get("date")!=dt]+[e]
    p["checkins"]=sorted(entries,key=lambda x:x["date"])[-MAX_CHECKINS:]

def _mutate(account,b,today=None):
    today=today or _client_today(b)
    action=b.get("action"); profiles=account["profiles"]; active=account.get("active_profile_id","default")
    if active not in profiles: active="default"; account["active_profile_id"]=active
    fail=lambda error,status=400:(status,{"error":error},False)
    ok=(200,None,True)
    if action=="state":
        tz=str(b.get("tz",""))[:64]
        if tz and tz!=account.get("tz"): account["tz"]=tz; return ok
        return 200,None,False
    if action=="create_profile":
        name=str(b.get("name","")).strip(); error=_name_error(profiles,name)
        if error: return fail(error)
        if len(profiles)>=MAX_PROFILES: return fail("profile_limit")
        pid=secrets.token_urlsafe(12); profiles[pid]={**_default_profile(),"name":name,"created_at":today.isoformat()}
        account["active_profile_id"]=pid; return ok
    if action=="switch_profile":
        pid=str(b.get("profile_id",""))
        if pid not in profiles: return fail("profile_not_found",404)
        account["active_profile_id"]=pid; return ok
    p=profiles[active]
    try:
        if action=="rename_profile":
            name=str(b.get("name","")).strip(); error=_name_error(profiles,name,active)
            if error: return fail(error)
            p["name"]=name
        elif action=="delete_profile":
            if active=="default": return fail("cannot_delete_default")
            del profiles[active]; account["active_profile_id"]="default"
        elif action=="log":
            _add_start(p,_past(b.get("date"),today)); p["onboarded"]=True
        elif action=="end_period":
            d=_past(b.get("date",today.isoformat()),today)
            start=max((s for s in p.get("starts",[]) if s<=d.isoformat()),default=None)
            if not start or (d-date.fromisoformat(start)).days>13: return fail("no_open_period")
            p.setdefault("ends",{})[start]=d.isoformat()
        elif action in {"delete_period","undo"}:
            starts=p.setdefault("starts",[])
            start=str(b.get("date","")) if action=="delete_period" else (starts[-1] if starts else "")
            if start in starts: starts.remove(start)
            p.setdefault("ends",{}).pop(start,None)
        elif action in {"settings","onboard"}:
            cycle=int(b.get("cycle_length",p.get("cycle_length",28))); plen=int(b.get("period_length",p.get("period_length",5)))
            goal=b.get("goal",p.get("goal","track"))
            flags={k:b[k] for k in ("remind","remind_fertile","remind_log") if k in b}
            if not 20<=cycle<=45 or not 2<=plen<=10 or goal not in GOALS or any(not isinstance(v,bool) for v in flags.values()):
                return fail("invalid_settings")
            if action=="onboard" and b.get("last_period"): _add_start(p,_past(b["last_period"],today,300))
            p.update(cycle_length=cycle,period_length=plen,goal=goal,**flags)
            if action=="onboard": p["onboarded"]=True
        elif action=="checkin": _checkin(p,b,today)
        elif action=="delete_checkin":
            dt=str(b.get("date","")); p["checkins"]=[e for e in p.get("checkins",[]) if e.get("date")!=dt]
        elif action=="journal_add":
            note=str(b.get("text","")).strip()
            if not note or len(note)>500: return fail("invalid_journal_entry")
            entries=p.setdefault("journal",[]); entries.append({"id":secrets.token_urlsafe(12),"date":today.isoformat(),"text":note}); p["journal"]=entries[-100:]
        elif action=="journal_delete":
            ident=str(b.get("id","")); p["journal"]=[e for e in p.get("journal",[]) if e.get("id")!=ident]
        else: return fail("bad_action")
    except (ValueError,TypeError) as exc:
        code=str(exc)
        return fail(code if code in {"future","too_old","too_close"} else "invalid_checkin" if action=="checkin" else "invalid_input")
    return ok

def _cell(v):
    s="" if v is None else str(v)
    if s[:1] in ("=","+","-","@","\t","\r"): s="'"+s   # no spreadsheet formula injection
    return '"'+s.replace('"','""')+'"'

def export_csv(p):
    cols=["date","mood","flow","pain","symptoms","discharge","sex","temp","weight","sleep","water","notes"]
    rows=[["type"]+cols]
    for s in sorted(p.get("starts",[])):
        rows.append(["period_start",s]+[""]*(len(cols)-1))
        if p.get("ends",{}).get(s): rows.append(["period_end",p["ends"][s]]+[""]*(len(cols)-1))
    for e in p.get("checkins",[]):
        rows.append(["log"]+[" ".join(e.get(c,[])) if c=="symptoms" else e.get(c) for c in cols])
    for j in p.get("journal",[]):
        rows.append(["journal",j.get("date")]+[""]*(len(cols)-2)+[j.get("text")])
    return "\n".join(",".join(map(_cell,r)) for r in rows)

def _telegram(method,**kwargs):
    r=requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",timeout=8,**kwargs)
    r.raise_for_status(); return r.json()

def rpc(raw_body,init_data):
    uid=verify_init_data(init_data)
    if uid is None: return 401,{"error":"unauthorized"}
    try:
        body=json.loads(raw_body or b"{}")
        if not isinstance(body,dict): return 400,{"error":"bad_request"}
        today=_client_today(body); action=body.get("action")
        if action=="delete_account":
            if body.get("confirm")!="DELETE": return 400,{"error":"confirmation_required"}
            _delete(uid); return 200,_state(_empty_account(),today)
        for _ in range(4):
            old=_load_raw(uid); account=_decode(old)
            if action=="export":
                p=account["profiles"].get(account.get("active_profile_id"),account["profiles"]["default"])
                _telegram("sendDocument",data={"chat_id":uid,"caption":"Your Cycleynest data. Keep it private."},
                          files={"document":("cycleynest-data.csv",export_csv(p).encode("utf-8-sig"),"text/csv")})
                return 200,{"sent":True}
            status,error,changed=_mutate(account,body,today)
            if error: return status,error
            if changed and not _save(uid,old,account): continue
            return 200,_state(account,today)
        return 409,{"error":"conflict_retry"}
    except Exception: return 500,{"error":"server_error"}

def _send(chat_id,text,keyboard=None):
    if not BOT_TOKEN: return
    payload={"chat_id":chat_id,"text":text}
    if keyboard: payload["reply_markup"]={"inline_keyboard":keyboard}
    _telegram("sendMessage",json=payload)

def _open_button():
    return [[{"text":"Open Cycleynest","web_app":{"url":APP_URL+"/app"}}]] if APP_URL else None

def _status_text(uid):
    account=_decode(_load_raw(uid)); p=account["profiles"]["default"]
    today=_zone_today(account.get("tz","Africa/Lagos")); info=predict(p,today)
    if p.get("goal")=="pregnant": return "Pregnancy mode is on. Open the app to see your week."
    if not info["next"]: return "No period logged yet. Open the app to add one."
    d=info["days"]; when=f"in {d} day(s)" if d>0 else "around today" if d==0 else f"{-d} day(s) ago (may be late)"
    return f"Next period estimated {when}: {info['next']:%d %b}. Estimates can be wrong."

def handle_update(update):
    msg=update.get("message") or {}; text=str(msg.get("text","")).strip()
    chat=(msg.get("chat") or {}).get("id"); sender=(msg.get("from") or {}).get("id")
    if not chat or not sender or int(chat)!=int(sender): return
    command=text.split(maxsplit=1)[0].split("@")[0] if text else ""
    if command=="/start":
        try:
            uid=int(sender)
            for _ in range(4):
                old=_load_raw(uid); account=_decode(old); account["telegram_chat_id"]=int(chat)
                if _save(uid,old,account): break
        except Exception:
            pass
        if APP_URL: _send(chat,"Welcome to Cycleynest. Open your private tracker below.",_open_button())
        else: _send(chat,"Cycleynest is being configured. Please try again shortly.")
    elif command=="/status": _send(chat,_status_text(int(sender)),_open_button())
    elif command=="/help":
        _send(chat,"/status - your next period estimate\n/start - open the tracker\nTurn reminders on under More in the app.",_open_button())

def reminders_for(p,today):
    out=[]; info=predict(p,today); pregnant=p.get("goal")=="pregnant"
    if info["next"] and not pregnant:
        if p.get("remind"):
            out+={1:["Your next period is estimated for tomorrow."],0:["Your period is estimated around today."],
                  -3:["Your period may be later than estimated. Cycle dates can vary."]}.get(info["days"],[])
        if p.get("remind_fertile") and today==info["fertile_start"]:
            out.append("Your estimated fertile window starts today. This is not contraception advice.")
    if p.get("remind_log") and not any(e.get("date")==today.isoformat() for e in p.get("checkins",[])):
        out.append("How are you today? Take a moment to log it.")
    return out

def run_reminders():
    cursor="0"; sent=0
    while True:
        result=_redis("SCAN",cursor,"MATCH",KEY_PREFIX+"*","COUNT",100)
        cursor=str(result[0]); keys=result[1] or []
        for key in keys:
            try:
                raw=_redis("GET",key)
                if not raw: continue
                account=_decode(raw); chat=account.get("telegram_chat_id")
                if not chat: continue
                today=_zone_today(account.get("tz","Africa/Lagos"))
                lines=[f"{p.get('name','My Cycle')}: {m}" for p in account["profiles"].values() for m in reminders_for(p,today)]
                # One message per user per day, even if the job is triggered twice.
                if not lines or _redis("SET",f"cycleynest:sent:{int(chat)}:{today}",1,"NX","EX",172800)!="OK": continue
                _send(chat,"\n".join(lines),_open_button()); sent+=1
            except Exception:
                continue
        if cursor=="0": break
    return sent

def _route(path):
    # Vercel rewrites pass "?r=webhook" (no slash); direct requests pass "/webhook".
    parsed=urlparse(path)
    route="/"+parse_qs(parsed.query).get("r",[parsed.path])[0].strip("/")
    return {"/manifest":"/manifest.webmanifest","/sw":"/sw.js"}.get(route,route)

def setup_webhook():
    # Takes no caller input: only ever registers this app's own URL with its own secret.
    report={"configured":bool(BOT_TOKEN and WEBHOOK_SECRET and APP_URL),"redis":False,"webhook":False}
    try: report["redis"]=_redis("PING")=="PONG"
    except Exception: pass
    if not report["configured"]: return report
    api=f"https://api.telegram.org/bot{BOT_TOKEN}/"
    try:
        res=requests.post(api+"setWebhook",json={"url":APP_URL+"/webhook","secret_token":WEBHOOK_SECRET,"allowed_updates":["message"]},timeout=8).json()
        report["webhook"]=bool(res.get("ok")); report["detail"]=res.get("description")
        info=requests.get(api+"getWebhookInfo",timeout=8).json().get("result",{})
        for k in ("url","pending_update_count","last_error_message"): report[k]=info.get(k)
        requests.post(api+"setChatMenuButton",json={"menu_button":{"type":"web_app","text":"Tracker","web_app":{"url":APP_URL+"/app"}}},timeout=8)
        requests.post(api+"setMyCommands",json={"commands":[{"command":"start","description":"Open your tracker"},{"command":"status","description":"Next period estimate"},{"command":"help","description":"Help"}]},timeout=8)
    except Exception: report["detail"]="telegram_request_failed"
    return report

class handler(BaseHTTPRequestHandler):
    def _reply(self,status,body,ctype="application/json"):
        payload=body if isinstance(body,bytes) else str(body).encode()
        self.send_response(status); self.send_header("Content-Type",ctype); self.send_header("Content-Length",str(len(payload)))
        self.send_header("Cache-Control","no-store"); self.send_header("X-Content-Type-Options","nosniff"); self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self' 'unsafe-inline' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors https://web.telegram.org https://telegram.org; base-uri 'self'; form-action 'self'")
        self.end_headers(); self.wfile.write(payload)
    def do_POST(self):
        route=_route(self.path)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if size>65536: return self._reply(413,json.dumps({"error":"payload_too_large"}))
            raw=self.rfile.read(size) if size else b""
            if route=="/rpc":
                status,out=rpc(raw,self.headers.get("X-Init-Data","")); return self._reply(status,json.dumps(out),"application/json; charset=utf-8")
            if route=="/webhook":
                supplied=self.headers.get("X-Telegram-Bot-Api-Secret-Token","")
                if not WEBHOOK_SECRET or not hmac.compare_digest(supplied,WEBHOOK_SECRET): return self._reply(403,"forbidden","text/plain")
                try: handle_update(json.loads(raw or b"{}"))
                except Exception: pass   # a non-200 would make Telegram retry the same update forever
                return self._reply(200,"ok","text/plain")
            return self._reply(404,"not found","text/plain")
        except Exception: return self._reply(400,json.dumps({"error":"bad_request"}))
    def do_GET(self):
        route=_route(self.path)
        if route in {"/app","/web"}: return self._reply(200,APP_HTML,"text/html; charset=utf-8")
        if route=="/manifest.webmanifest":
            return self._reply(200,json.dumps({"name":"Cycleynest","short_name":"Cycleynest","start_url":"/web","scope":"/","display":"standalone","background_color":"#fff8fb","theme_color":"#fff7fa"}),"application/manifest+json")
        if route=="/sw.js":
            worker="const CACHE='cycleynest-guest-v1';self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.add('/web')).then(()=>self.skipWaiting())));self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));self.addEventListener('fetch',e=>{if(e.request.method!=='GET'||new URL(e.request.url).origin!==location.origin)return;if(e.request.mode==='navigate')e.respondWith(fetch(e.request).then(r=>{if(r.ok){const c=r.clone();caches.open(CACHE).then(x=>x.put('/web',c))}return r}).catch(()=>caches.match('/web')))});"
            return self._reply(200,worker,"application/javascript; charset=utf-8")
        if route=="/cron":
            auth=self.headers.get("Authorization","")
            if not CRON_SECRET or not hmac.compare_digest(auth,"Bearer "+CRON_SECRET):
                return self._reply(401,"unauthorized","text/plain")
            try: return self._reply(200,json.dumps({"sent":run_reminders()}))
            except Exception: return self._reply(500,json.dumps({"error":"reminder_job_failed"}))
        if route=="/setup": return self._reply(200,json.dumps(setup_webhook()))
        if route=="/healthz": return self._reply(200,json.dumps({"app":"Cycleynest","status":"ok"}))
        return self._reply(404,"not found","text/plain")
