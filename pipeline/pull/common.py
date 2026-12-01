"""Shared download plumbing for the pull scripts.

Rules every pull script follows:
- Network only. No parsing or interpretation (that's the build layer's job).
- Each run writes to raw/<source>/<vintage>/<fetch-date>/ and records every file
  in manifest.json: URL, sha256, byte size, HTTP Last-Modified and ETag.
- A file that already exists is never overwritten. Re-running the same day
  resumes: files already on disk are skipped and kept in the manifest.
- Failures are listed at the end and make the script exit non-zero, so a
  missing or renamed Census file is never silently skipped.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "raw"
SOURCES = json.loads((Path(__file__).with_name("sources.json")).read_text())
USER_AGENT = "287g-program-report-pipeline (+https://github.com/TitusThrasher/287g-Program-Report)"


@dataclass
class Entry:
    name: str
    url: str
    sha256: str = ""
    bytes: int = 0
    last_modified: str = ""
    etag: str = ""
    fetched_at: str = ""
    status: str = "ok"          # ok | skipped_existing | failed
    error: str = ""


@dataclass
class Run:
    source: str
    vintage: str
    folder: Path
    entries: list[Entry] = field(default_factory=list)

    def write_manifest(self) -> Path:
        path = self.folder / "manifest.json"
        body = {"source": self.source, "vintage": self.vintage,
                "folder": str(self.folder.relative_to(ROOT)) if self.folder.is_relative_to(ROOT) else str(self.folder),
                "written_at": now(), "files": [asdict(e) for e in self.entries]}
        path.write_text(json.dumps(body, indent=2) + "\n")
        return path

    @property
    def failed(self) -> list[Entry]:
        return [e for e in self.entries if e.status == "failed"]


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def run_folder(source: str, vintage: str, fetch_date: str | None = None, raw: Path = RAW) -> Run:
    folder = raw / source / vintage / (fetch_date or dt.date.today().isoformat())
    folder.mkdir(parents=True, exist_ok=True)
    run = Run(source, vintage, folder)
    old = folder / "manifest.json"
    if old.exists():  # resuming today's run: keep what was recorded
        for f in json.loads(old.read_text())["files"]:
            if f["status"] != "failed":
                run.entries.append(Entry(**f))
    return run


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _open(url: str, timeout: int):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch(run: Run, name: str, url: str, *, retries: int = 4, timeout: int = 120,
          opener=_open, sleep=time.sleep) -> Entry:
    """Download url to run.folder/name unless it is already there."""
    dest = run.folder / name
    done = {e.name: e for e in run.entries}
    if dest.exists():
        if name in done:
            return done[name]
        e = Entry(name, redact(url), sha256(dest), dest.stat().st_size, fetched_at=now(), status="skipped_existing")
        run.entries.append(e)
        return e

    last_err = ""
    for attempt in range(retries):
        try:
            with opener(url, timeout) as resp:
                tmp = dest.with_suffix(dest.suffix + ".part")
                with open(tmp, "wb") as f:
                    while chunk := resp.read(1 << 20):
                        f.write(chunk)
                tmp.rename(dest)  # only a complete download gets the real name
                headers = resp.headers
                e = Entry(name, redact(url), sha256(dest), dest.stat().st_size,
                          headers.get("Last-Modified", "") or "", headers.get("ETag", "") or "", now())
                run.entries.append(e)
                return e
        except urllib.error.HTTPError as err:
            last_err = f"HTTP {err.code}"
            if err.code in (400, 403, 404):  # won't fix itself; don't hammer
                break
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_err = f"{type(err).__name__}: {err}"
        sleep(min(2 ** attempt * 5, 60))
    e = Entry(name, redact(url), fetched_at=now(), status="failed", error=last_err)
    run.entries.append(e)
    return e


def redact(url: str) -> str:
    """Keep API keys out of manifests that get committed."""
    key = os.environ.get("CENSUS_API_KEY", "")
    return url.replace(key, "REDACTED") if key else url


def finish(run: Run) -> int:
    path = run.write_manifest()
    ok = sum(e.status in ("ok", "skipped_existing") for e in run.entries)
    print(f"{run.source}/{run.vintage}: {ok} files in {run.folder} ({path.name} written)")
    for e in run.failed:
        print(f"  FAILED {e.name}: {e.error}  <- {e.url}", file=sys.stderr)
    return 1 if run.failed else 0
