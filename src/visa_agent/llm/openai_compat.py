"""A small client for any OpenAI-compatible chat server (Ollama, vLLM, LM Studio, llama.cpp server).

Text tasks (the rules agent) use VISA_AGENT_LLM_URL / VISA_AGENT_LLM_MODEL, and fall back to the
vision settings, so one Ollama model can do both:

    export VISA_AGENT_LLM_URL=http://localhost:11434/v1
    export VISA_AGENT_LLM_MODEL=gemma3:4b
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.request
from dataclasses import dataclass
from typing import Callable, Optional

log = logging.getLogger("visa_agent.llm")

Transport = Callable[[str, dict, dict], dict]


def _http(url: str, body: dict, headers: dict) -> dict:
    if not url.startswith(("http://", "https://")):
        raise ValueError("model URL must be http(s)")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=int(os.environ.get("VISA_AGENT_LLM_TIMEOUT", "180"))) as r:  # noqa: S310
        return json.loads(r.read())


@dataclass
class TextModel:
    url: str
    model: str
    key: str = ""
    transport: Optional[Transport] = None

    @classmethod
    def from_env(cls) -> Optional["TextModel"]:
        url = os.environ.get("VISA_AGENT_LLM_URL") or os.environ.get("VISA_AGENT_VISION_URL")
        model = os.environ.get("VISA_AGENT_LLM_MODEL") or os.environ.get("VISA_AGENT_VISION_MODEL")
        if not (url and model):
            return None
        return cls(url=url, model=model, key=os.environ.get("VISA_AGENT_LLM_KEY") or os.environ.get("VISA_AGENT_VISION_KEY", ""))

    @property
    def name(self) -> str:
        return self.model

    def chat_json(self, system: str, user: str, max_tokens: int = 1200) -> Optional[dict]:
        """One request; the answer must contain a JSON object. None on any failure."""
        body = {"model": self.model, "temperature": 0, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        headers = {"authorization": f"Bearer {self.key}"} if self.key else {}
        try:
            resp = (self.transport or _http)(self.url.rstrip("/") + "/chat/completions", body, headers)
            text = resp["choices"][0]["message"]["content"]
        except Exception as e:
            log.warning("model call failed: %s", e)
            return None
        return parse_json(text if isinstance(text, str) else json.dumps(text))


def parse_json(text: str) -> Optional[dict]:
    """The first JSON object in a reply (models often wrap it in prose or ``` fences)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        out = json.loads(text[start:i + 1])
                        return out if isinstance(out, dict) else None
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return None
