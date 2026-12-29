from api import index as app

def test_guest_mode_uses_local_browser_storage():
    assert "indexedDB.open('cycleynest_guest_v1'" in app.APP_HTML
    assert "if(GUEST_MODE)return guestRpc(body)" in app.APP_HTML
    assert "Guest profiles are not accounts" in app.APP_HTML
    assert "Clearing browser data or losing this device can erase it." in app.APP_HTML

def test_standalone_and_mini_app_routes_are_present():
    import inspect
    source=inspect.getsource(app.handler)
    assert '"/app","/web"' in source or '"/app", "/web"' in source
    assert "manifest.webmanifest" in source and '"/sw.js"' in source

def test_guest_mode_supports_removing_a_specific_period_start():
    assert "delete_period_start" in app.APP_HTML
    assert "p.starts.splice(i,1)" in app.APP_HTML
