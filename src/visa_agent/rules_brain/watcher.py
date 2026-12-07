"""Rules Watcher: checks every official source page behind our rules for changes.

It never edits a rule. It only says "this page changed since we last looked";
a visa expert then reads the page, updates the YAML and bumps the version.

Run daily (cron or a scheduled task):  visa-agent watch-rules
Exit code 1 means at least one page changed, so a scheduler can alert someone.
"""
from __future__ import annotations

import hashlib
import html
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from ..collection.store import default_data_dir
from .loader import RulesBrain

Fetch = Callable[[str], str]


def fetch_url(url: str) -> str:
    if not url.startswith("https://"):            # rules files may only point at web pages
        raise ValueError("only https:// sources are checked")
    req = urllib.request.Request(url, headers={"User-Agent": "VisaAgentRulesWatcher/0.1 (+rules review)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        charset = r.headers.get_content_charset() or "utf-8"
        return r.read(3_000_000).decode(charset, errors="replace")


def page_text(raw: str) -> str:
    """Visible text only, so ads, scripts and timestamps in markup cause fewer false alarms."""
    raw = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?s)<!--.*?-->", " ", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(raw)
    return re.sub(r"\s+", " ", text).strip()


def snapshot_path() -> Path:
    return default_data_dir() / "rules_watch.json"


def _docs(path: Optional[Path]):
    from ..db import JsonDoc, use_postgres
    if path is None and use_postgres():
        return JsonDoc("rules_watch"), JsonDoc("rules_watch_report")
    path = path or snapshot_path()
    return JsonDoc("rules_watch", path), JsonDoc("rules_watch_report", path.parent / "rules_watch_report.json")


TEXT_KEEP = 200_000      # characters of page text kept, so the rules agent can see what changed

OnChange = Callable[[str, str, str, list[str]], None]   # (url, old_text, new_text, corridor ids@versions)


def run(brain: RulesBrain, fetch: Fetch = fetch_url, path: Optional[Path] = None,
        on_change: Optional[OnChange] = None) -> list[dict]:
    snap_doc, report_doc = _docs(path)
    old = snap_doc.load({})
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    sources: dict[str, dict] = {}
    for c in brain.corridors():
        for src in c.sources:
            entry = sources.setdefault(src.url, {"title": src.title, "corridors": []})
            entry["corridors"].append(f"{c.id}@{c.version}")

    # Fetch every page at once: a serverless cron job has about a minute.
    from concurrent.futures import ThreadPoolExecutor

    def grab(url):
        try:
            return url, page_text(fetch(url)), None
        except Exception as e:   # network errors, 403s
            return url, None, e

    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = {u: (t, e) for u, t, e in pool.map(grab, sorted(sources))}

    report = []
    new_snap = dict(old)
    for url, meta in sorted(sources.items()):
        row = {"url": url, "title": meta["title"], "corridors": meta["corridors"], "checked_at": now}
        try:
            text, err = fetched[url]
            if err is not None:
                raise err
            digest = hashlib.sha256(text.encode()).hexdigest()
            prev = old.get(url)
            if prev is None:
                row["status"] = "new"
            elif prev["hash"] == digest:
                row["status"] = "same"
            else:
                row["status"] = "changed"
                row["previous_check"] = prev.get("checked_at")
                row["length_change"] = len(text) - prev.get("length", 0)
            new_snap[url] = {"hash": digest, "checked_at": now, "length": len(text), "text": text[:TEXT_KEEP],
                             "last_changed": now if row["status"] in ("new", "changed") else (prev or {}).get("last_changed", now)}
            if row["status"] == "changed" and on_change is not None and prev.get("text"):
                try:
                    on_change(url, prev["text"], text[:TEXT_KEEP], meta["corridors"])
                except Exception as e:     # the agent failing must not stop the watcher
                    row["agent_error"] = str(e)[:200]
        except Exception as e:   # network errors, 403s: report, keep the old snapshot
            row["status"] = "error"
            row["error"] = str(e)[:200]
        report.append(row)

    snap_doc.save(new_snap)
    report_doc.save(report)
    return report


def last_report() -> list[dict]:
    return _docs(None)[1].load([])
