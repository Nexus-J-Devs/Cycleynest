import json
from datetime import date
from unittest.mock import patch
from api import index as app

TODAY=date(2026,12,29)

def run(account,**body): return app._mutate(account,body,TODAY)

def profile(a): return a["profiles"][a["active_profile_id"]]

def test_onboarding_period_end_and_delete():
    a=app._empty_account()
    assert run(a,action="onboard",last_period="2026-12-01",cycle_length=30,period_length=4,goal="conceive")[0]==200
    assert profile(a)["onboarded"] and app.predict(profile(a),TODAY)["next"]==date(2026,12,31)
    assert run(a,action="end_period",date="2026-12-05")[0]==200
    assert profile(a)["ends"]=={"2026-12-01":"2026-12-05"}
    assert run(a,action="log",date="2026-12-04")[1]["error"]=="too_close"
    assert run(a,action="delete_period",date="2026-12-01")[0]==200 and profile(a)["ends"]=={}

def test_future_dates_and_client_timezone():
    a=app._empty_account()
    assert run(a,action="log",date="2026-12-30")[1]["error"]=="future"
    with patch.object(app,"_today",return_value=date(2026,12,28)):
        assert app._client_today({"today":"2026-12-29"})==TODAY
        assert app._client_today({"today":"2030-01-01"})==date(2026,12,28)

def test_partial_checkin_keeps_other_fields_and_validates():
    a=app._empty_account()
    run(a,action="checkin",date="2026-12-29",mood="good",temp="36.62",sex="protected")
    run(a,action="checkin",date="2026-12-29",symptoms=["spotting"])
    e=profile(a)["checkins"][0]
    assert (e["mood"],e["temp"],e["symptoms"])==("good",36.62,["spotting"])
    for bad in ({"temp":99},{"temp":"nan"},{"sex":"x"},{"symptoms":["nope"]},{"mood":["good"]}):
        assert run(a,action="checkin",date="2026-12-29",**bad)[0]==400

def test_profiles_rename_and_delete():
    a=app._empty_account()
    assert run(a,action="delete_profile")[0]==400
    run(a,action="create_profile",name="Ada")
    assert run(a,action="rename_profile",name="my cycle")[1]["error"]=="duplicate_profile_name"
    assert run(a,action="delete_profile")[0]==200 and list(a["profiles"])==["default"]

def test_old_records_still_load():
    old={"schema_version":1,"active_profile_id":"default","profiles":{"default":{"name":"My Cycle","starts":["2026-12-10"],"cycle_length":28,"period_length":5,"remind":False,"checkins":[],"journal":[]}}}
    state=app._state(app._decode(json.dumps(old)),TODAY)
    assert state["onboarded"] and state["ends"]=={} and state["goal"]=="track"

def test_reminders_respect_settings():
    p={**app._default_profile(),"starts":["2026-12-02"]}
    assert app.reminders_for(p,TODAY)==[]
    p["remind"]=p["remind_log"]=True
    assert len(app.reminders_for(p,TODAY))==2
    p["goal"]="pregnant"
    assert len(app.reminders_for(p,TODAY))==1

def test_export_escapes_formulas_and_delete_needs_confirmation():
    p={**app._default_profile(),"journal":[{"date":"2026-12-29","text":"=HYPERLINK(1)"}]}
    assert "\"'=HYPERLINK(1)\"" in app.export_csv(p)
    with patch.object(app,"verify_init_data",return_value=5), patch.object(app,"_delete") as delete:
        assert app.rpc(b'{"action":"delete_account"}',"x")[0]==400
        assert app.rpc(b'{"action":"delete_account","confirm":"DELETE"}',"x")[0]==200
        delete.assert_called_once_with(5)
