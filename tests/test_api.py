import json
from datetime import date
from unittest.mock import patch
from api import index as app

def test_user_namespaces_are_disjoint():
    assert app._key(101) == "cycleynest:user:101"
    assert app._key(202) == "cycleynest:user:202"

def test_profile_and_cycle_records_are_private_to_authenticated_user():
    records={}
    def load(uid): return json.dumps(records[uid],separators=(",",":"),ensure_ascii=False) if uid in records else None
    def save(uid,old,value):
        current=load(uid)
        if (current or "") != (old or ""): return False
        records[uid]=value
        return True
    with patch.object(app,"verify_init_data",side_effect=int), patch.object(app,"_load_raw",side_effect=load), patch.object(app,"_save",side_effect=save), patch.object(app,"_today",return_value=date(2026,12,28)):
        status,a=app.rpc(json.dumps({"action":"create_profile","name":"Friend A"}).encode(),"101")
        assert status==200 and a["profile_name"]=="Friend A"
        pid=a["profile_id"]
        app.rpc(json.dumps({"action":"switch_profile","profile_id":"default"}).encode(),"101")
        app.rpc(json.dumps({"action":"log","date":"2026-12-20"}).encode(),"101")
        app.rpc(json.dumps({"action":"switch_profile","profile_id":pid}).encode(),"101")
        app.rpc(json.dumps({"action":"log","date":"2026-12-22"}).encode(),"101")
        status,b=app.rpc(b'{"action":"state"}',"202")
        assert status==200 and b["starts"]==[] and len(b["profiles"])==1
        status,denied=app.rpc(json.dumps({"action":"switch_profile","profile_id":pid}).encode(),"202")
        assert status==404 and denied["error"]=="profile_not_found"
        assert records[101]["profiles"]["default"]["starts"]==["2026-12-20"]
        assert records[101]["profiles"][pid]["starts"]==["2026-12-22"]

def test_profile_limit_and_duplicate_names():
    d=app._empty_account()
    assert app._mutate(d,{"action":"create_profile","name":"My Cycle"})[0]==400
    for i in range(11): assert app._mutate(d,{"action":"create_profile","name":f"Friend {i}"})[0]==200
    assert app._mutate(d,{"action":"create_profile","name":"Too many"})[0]==400

def test_bad_settings_and_checkins_are_rejected():
    d=app._empty_account()
    assert app._mutate(d,{"action":"settings","cycle_length":99,"period_length":5})[0]==400
    assert app._mutate(d,{"action":"checkin","mood":"unknown","symptoms":[]})[0]==400

def test_telegram_auth_is_required():
    with patch.object(app,"verify_init_data",return_value=None):
        assert app.rpc(b'{"action":"state"}',"")[0]==401

def test_reminders_and_webhook_are_scoped_to_private_account_records():
    import inspect
    src=inspect.getsource(app)
    assert 'KEY_PREFIX="cycleynest:user:"' in src
    assert 'int(chat)!=int(sender)' in src
    assert 'if not CRON_SECRET or not hmac.compare_digest' in src
    assert 'def run_reminders()' in src

def test_period_start_can_be_removed_without_affecting_other_dates():
    d=app._empty_account()
    d["profiles"]["default"]["starts"]=["2026-10-01","2026-11-01","2026-12-01"]
    status,_,changed=app._mutate(d,{"action":"delete_period_start","date":"2026-11-01"})
    assert status==200 and changed
    assert d["profiles"]["default"]["starts"]==["2026-10-01","2026-12-01"]
    assert app._mutate(d,{"action":"delete_period_start","date":"2026-09-01"})[0]==404

def test_vercel_rewrite_paths_are_normalized():
    assert app._route("/api/index?r=webhook")=="/webhook"
    assert app._route("/api/index?r=manifest")=="/manifest.webmanifest"
    assert app._route("/api/index?r=sw")=="/sw.js"
    assert app._route("/webhook")=="/webhook"

def test_export_requires_verified_telegram_user_and_omits_chat_id():
    account=app._empty_account()
    account["telegram_chat_id"]=123456
    account["profiles"]["default"]["starts"]=["2026-12-01"]
    raw=json.dumps(account,separators=(",",":"),ensure_ascii=False)
    with patch.object(app,"verify_init_data",side_effect=int), patch.object(app,"_load_raw",return_value=raw), patch.object(app,"_today",return_value=date(2026,12,29)):
        status,out=app.rpc(b'{"action":"export"}',"101")
    assert status==200 and out["format"]=="cycleynest-backup-v1"
    assert out["profiles"]["default"]["starts"]==["2026-12-01"]
    assert "telegram_chat_id" not in out and "telegram_chat_id" not in out["profiles"]["default"]
    with patch.object(app,"verify_init_data",return_value=None):
        assert app.rpc(b'{"action":"export"}',"")[0]==401

def test_authenticated_user_can_delete_all_cycleynest_data():
    with patch.object(app,"verify_init_data",side_effect=int), patch.object(app,"_redis",return_value=1) as redis:
        status,out=app.rpc(b'{"action":"delete_account"}',"101")
    assert status==200 and out=={"deleted":True}
    redis.assert_called_once_with("DEL","cycleynest:user:101")
    with patch.object(app,"verify_init_data",return_value=None), patch.object(app,"_redis") as redis:
        assert app.rpc(b'{"action":"delete_account"}',"")[0]==401
        redis.assert_not_called()
