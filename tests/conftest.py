import json, sys, pytest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bdagent.config import Settings, load_industries
from bdagent.db import Database, now, new_id
from bdagent.fetcher import Page
from bdagent.providers.base import Candidate

SITE_HTML = """Sri Sai Auto Care - Multi brand car workshop Hyderabad
Welcome to Sri Sai Auto Care, a multi-brand car service workshop in Kondapur since 2009.
Our team of 14 technicians handles engine overhaul, brake and suspension repair, AC service, denting and painting,
wheel alignment and balancing, and clutch and gearbox work. We have 6 service bays and 2 branches.
Owner: Ramesh Reddy
Workshop Manager: Suresh Kumar
Call us: +91 98480 12345 or 040 2345 6789. Email: care@srisaiauto.example.in
Last updated for 2026. © 2026 Sri Sai Auto Care"""

def page(text, url="https://srisaiauto.example.in/", title="Sri Sai Auto Care", links=None):
    return Page(url, 200, text, title, links or [], None)

@pytest.fixture
def settings(tmp_path):
    s = Settings(); s.db_path = str(tmp_path / "t.sqlite"); s.test_recipients = ["qa-inbox@example.com"]
    s.google_key = s.serper_key = s.tavily_key = s.brave_key = ""
    return s

@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "t.sqlite"))

@pytest.fixture
def cfg():
    return load_industries()["car_garage"]

@pytest.fixture
def run(db):
    rid = new_id("run")
    db.x("INSERT INTO runs(id,industry,sub_industry,city,target,params_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
         (rid, "Repair and Servicing", "garages", "Hyderabad", 5, json.dumps({"industry_key": "car_garage"}), "queued", now(), now()))
    return rid

def cand(name, ref, phone=None, website=None, lat=17.46, lng=78.36, provider="osm", address="Kondapur, Hyderabad 500084"):
    return Candidate(provider=provider, ref=ref, name=name, phone=phone, website=website, lat=lat, lng=lng, address=address,
                     url=f"https://www.openstreetmap.org/{ref}")
