"""Minimal auditable DeepSeek client. Only visible completions enter the evidence archive."""
from datetime import datetime, timezone
from pathlib import Path
from urllib import request, error
import hashlib
import json
import os
import re
import time

ALIAS = "deepseek-flash"
MAPPING = {"checked_utc": "2026-12-14", "version": "DeepSeek-V4.1-Flash-1017",
           "source": "https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"}
KEY = Path.home()/".config/gvm-thesis/deepseek.key"


def save(path, obj):
    with path.open("x", encoding="utf-8") as fp:
        json.dump(obj, fp, ensure_ascii=False, indent=2)
        fp.write("\n")


def now():
    return datetime.now(timezone.utc).isoformat()


def payload(messages, max_tokens):
    if not 1 <= max_tokens <= 4096:
        raise ValueError("Completion limit out of range")
    body = dict(model=ALIAS, messages=messages, max_tokens=max_tokens, temperature=0,
                stream=False, thinking={"type": "disabled"}, response_format={"type": "json_object"})
    wire = json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
    if len(wire) > 80000 or re.search(rb"sk-[A-Za-z0-9_-]{16,}|BEGIN [A-Z ]*PRIVATE KEY|Bearer +\S+", wire):
        raise ValueError("Request too large or contains a credential pattern")
    return wire


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def complete(out, messages, max_tokens=1024):
    wire = payload(messages, max_tokens)
    if KEY.is_symlink() or KEY.stat().st_uid != os.getuid() or KEY.stat().st_mode & 0o077:
        raise PermissionError("Use an owner-only API key file")
    key = KEY.read_text().strip()
    if not key or key.encode() in wire:
        raise ValueError("Empty or exposed key")
    out = Path(out)
    out.mkdir(mode=0o700)
    (out/"request.json").write_bytes(wire)
    meta = dict(start=now(), service="https://api.deepseek.com/chat/completions",
                requested=ALIAS, documented_mapping=MAPPING, sha256=hashlib.sha256(wire).hexdigest())
    meta["mapping_verified_for_request_date"] = meta["start"][:10] == MAPPING["checked_utc"]
    req = request.Request(meta["service"], data=wire, headers={
        "Content-Type": "application/json", "Authorization": "Bearer "+key})
    t0 = time.monotonic()
    try:
        with request.build_opener(NoRedirect).open(req, timeout=120) as response:
            meta["http_status"] = response.status
            meta["request_id"] = response.headers.get("x-request-id")
            response_data = json.load(response)
        for name in ("id", "created", "model", "system_fingerprint", "usage"):
            meta[name] = response_data.get(name)
        first = response_data["choices"][0]
        meta["finish_reason"] = first["finish_reason"]
        visible = first["message"]["content"]
        save(out/"response.json", {"content": visible})
        if meta["finish_reason"] != "stop":
            raise ValueError("Incomplete response")
        result = json.loads(visible)
        if not isinstance(result, dict):
            raise ValueError("Expected a JSON object")
        return result
    except error.HTTPError as exc:
        meta["http_status"] = exc.code
        meta["failure"] = "balance" if exc.code == 402 else "http"
        raise RuntimeError(f"DeepSeek HTTP {exc.code}") from None
    except Exception as exc:
        meta["failure"] = type(exc).__name__
        raise
    finally:
        meta.update(end=now(), elapsed_s=round(time.monotonic()-t0, 4))
        save(out/"metadata.json", meta)
