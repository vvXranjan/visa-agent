"""Open a GitHub pull request for a rules proposal. Only the REST API, no git on the server.

Needs GITHUB_TOKEN (a fine-grained token with Contents: read/write and Pull requests: read/write
on this one repository) and GITHUB_REPO (owner/name). The base branch is GITHUB_BASE_BRANCH or main.
A pull request is a proposal: merging it is the expert's decision, made on GitHub.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from typing import Callable, Optional

Transport = Callable[[str, str, Optional[dict], dict], dict]   # (method, url, json body, headers) -> json

API = "https://api.github.com"


def _http(method: str, url: str, body: Optional[dict], headers: dict) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (fixed https API host)
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"GitHub {method} {url.replace(API, '')}: {e.code} {e.read()[:300]!r}") from None


def configured() -> bool:
    return bool(os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPO"))


def open_pr(path_in_repo: str, new_text: str, title: str, body: str, branch: str,
            transport: Optional[Transport] = None) -> str:
    """Create a branch, commit one file to it, open a pull request. Returns the PR URL."""
    repo = os.environ["GITHUB_REPO"]
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("GITHUB_REPO must look like owner/name")
    base = os.environ.get("GITHUB_BASE_BRANCH", "main")
    call = transport or _http
    h = {"authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "accept": "application/vnd.github+json",
         "x-github-api-version": "2022-11-28", "content-type": "application/json", "user-agent": "visa-agent-rules-agent"}
    r = f"{API}/repos/{repo}"
    base_sha = call("GET", f"{r}/git/ref/heads/{base}", None, h)["object"]["sha"]
    call("POST", f"{r}/git/refs", {"ref": f"refs/heads/{branch}", "sha": base_sha}, h)
    current = call("GET", f"{r}/contents/{path_in_repo}?ref={branch}", None, h)
    call("PUT", f"{r}/contents/{path_in_repo}", {
        "message": title, "branch": branch, "sha": current["sha"],
        "content": base64.b64encode(new_text.encode()).decode()}, h)
    pr = call("POST", f"{r}/pulls", {"title": title, "head": branch, "base": base, "body": body,
                                      "maintainer_can_modify": True, "draft": False}, h)
    return pr["html_url"]
