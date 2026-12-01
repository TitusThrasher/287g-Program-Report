"""Pull scripts, tested against a fake HTTP opener (no network)."""
import io
import json
import urllib.error
import urllib.parse
import zipfile
from email.message import Message

import pytest

from pipeline.geo.match import read_gazetteer
from pipeline.pull import common
from pipeline.pull_acs import PER_STATE, api_url


class FakeResp(io.BytesIO):
    def __init__(self, body: bytes, last_modified="Tue, 01 Oct 2024 00:00:00 GMT"):
        super().__init__(body)
        self.headers = Message()
        self.headers["Last-Modified"] = last_modified
        self.headers["ETag"] = '"abc"'

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def opener_for(responses):
    calls = []

    def opener(url, timeout):
        calls.append(url)
        r = responses[url] if isinstance(responses, dict) else responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return FakeResp(r)
    opener.calls = calls
    return opener


def http_error(code):
    return urllib.error.HTTPError("u", code, "x", {}, None)


@pytest.fixture
def run(tmp_path):
    return common.run_folder("gazetteer", "2024", "2026-12-01", raw=tmp_path)


def test_fetch_writes_file_and_manifest(run):
    e = common.fetch(run, "a.zip", "https://x/a.zip", opener=opener_for({"https://x/a.zip": b"hello"}))
    assert e.status == "ok" and e.bytes == 5 and e.last_modified and e.etag == '"abc"'
    assert (run.folder / "a.zip").read_bytes() == b"hello"
    assert common.finish(run) == 0
    m = json.loads((run.folder / "manifest.json").read_text())
    assert m["files"][0]["sha256"] == common.sha256(run.folder / "a.zip")


def test_existing_file_is_never_overwritten(run):
    (run.folder / "a.zip").write_bytes(b"original")
    op = opener_for({"https://x/a.zip": b"new"})
    e = common.fetch(run, "a.zip", "https://x/a.zip", opener=op)
    assert e.status == "skipped_existing" and op.calls == []
    assert (run.folder / "a.zip").read_bytes() == b"original"


def test_resume_keeps_earlier_manifest_entries(tmp_path):
    r1 = common.run_folder("acs", "2024", "2026-12-01", raw=tmp_path)
    common.fetch(r1, "one.json", "https://x/1", opener=opener_for([b"[]"]))
    common.finish(r1)
    r2 = common.run_folder("acs", "2024", "2026-12-01", raw=tmp_path)
    common.fetch(r2, "one.json", "https://x/1", opener=opener_for([]))  # must not call out
    common.fetch(r2, "two.json", "https://x/2", opener=opener_for([b"[]"]))
    common.finish(r2)
    names = [f["name"] for f in json.loads((r2.folder / "manifest.json").read_text())["files"]]
    assert names == ["one.json", "two.json"]


def test_404_fails_fast_and_is_reported(run):
    op = opener_for([http_error(404), b"never"])
    e = common.fetch(run, "gone.zip", "https://x/gone.zip", opener=op, sleep=lambda s: None)
    assert e.status == "failed" and e.error == "HTTP 404" and len(op.calls) == 1
    assert not (run.folder / "gone.zip").exists()
    assert common.finish(run) == 1


def test_transient_errors_retry_then_succeed(run):
    op = opener_for([urllib.error.URLError("reset"), http_error(503), b"ok"])
    e = common.fetch(run, "a.zip", "https://x/a.zip", opener=op, sleep=lambda s: None)
    assert e.status == "ok" and len(op.calls) == 3


def test_interrupted_download_leaves_no_real_file(run):
    class Broken(FakeResp):
        def read(self, n=-1):
            raise OSError("connection lost")
    op = lambda url, timeout: Broken(b"")
    e = common.fetch(run, "a.zip", "https://x/a.zip", opener=op, retries=1, sleep=lambda s: None)
    assert e.status == "failed" and not (run.folder / "a.zip").exists()


def test_api_key_is_redacted_from_manifest(run, monkeypatch):
    monkeypatch.setenv("CENSUS_API_KEY", "SECRET123")
    url = api_url("https://api.census.gov/data/2024/acs/acs5", ["B01003_001E"], "county:*", "state:*")
    assert "key=SECRET123" in url
    common.fetch(run, "c.json", url, opener=opener_for([b"[]"]))
    common.finish(run)
    assert "SECRET123" not in (run.folder / "manifest.json").read_text()


def test_api_url_encodes_school_district_geography(monkeypatch):
    monkeypatch.delenv("CENSUS_API_KEY", raising=False)
    for_, in_ = PER_STATE["sd_unified"]
    url = api_url("https://api.census.gov/data/2024/acs/acs5", ["NAME", "B01003_001E"], for_, in_.format(fips="40"))
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["for"] == ["school district (unified):*"] and q["in"] == ["state:40"]
    for_, in_ = PER_STATE["cousub"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(api_url("e", ["NAME"], for_, in_.format(fips="40"))).query)
    assert q["in"] == ["state:40", "county:*"]


def test_sources_are_https_census_urls():
    for source, vintages in common.SOURCES.items():
        if source.startswith("_"):
            continue
        for v, cfg in vintages.items():
            for key in ("base", "endpoint"):
                if key in cfg:
                    assert cfg[key].startswith(("https://www2.census.gov/", "https://api.census.gov/")), (source, v)


def test_read_gazetteer_from_zip(tmp_path):
    src = (common.ROOT / "tests/fixtures/gaz_counties_2024_sample.txt").read_text()
    z = tmp_path / "2024_Gaz_counties_national.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("2024_Gaz_counties_national.txt", src)
    assert read_gazetteer(z).loc[lambda d: d["NAME"] == "Leon County", "GEOID"].item() == "12073"
