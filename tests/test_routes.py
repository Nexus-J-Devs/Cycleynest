import json
from api import index as app

def test_every_vercel_rewrite_maps_to_its_path():
    for rule in json.load(open("vercel.json"))["rewrites"]:
        assert app._route(rule["destination"]) == rule["source"]
        assert app._route(rule["source"]) == rule["source"]
