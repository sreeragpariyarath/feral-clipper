"""Gemini calls that take VIDEO: upload a file, ask about it, return JSON.

Used by the watch step (a whole stream, cut into chunks) and the clip check (one 30-60 s clip).
Everything goes through the Gemini REST API with urllib; the key is read from the environment and sent in a
header, so it never appears in a URL or a log. Errors become ProviderError (see clipper.ai.providers).

    upload(path) -> Uploaded(name, uri)         wait_active(name)       delete(name)
    ask(system, parts, schema, cfg) -> Reply    (parts = file refs, inline clips and text)
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .providers import ProviderError, Reply

API = "https://generativelanguage.googleapis.com"
INLINE_LIMIT = 15 * 1024 * 1024        # bigger files go through the Files API (the request limit is 20 MB)
RETRY_CODES = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class Uploaded:
    name: str          # "files/abc123", used to poll and delete
    uri: str           # what generateContent refers to


def _key() -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise ProviderError("GEMINI_API_KEY is missing from .env")
    return key


def _request(url: str, *, data: bytes | None = None, headers: dict | None = None, method: str = "GET",
             timeout: float = 120, want_headers: bool = False):
    """One HTTP call with the key header. Retries rate limits and server errors a few times."""
    hdrs = {"x-goog-api-key": _key(), **(headers or {})}
    last: Exception | None = None
    for attempt in range(3):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                return (body, dict(r.headers)) if want_headers else body
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            last = ProviderError(f"HTTP {e.code}: {detail}")
            if e.code not in RETRY_CODES:
                raise last from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = ProviderError(f"cannot reach Gemini: {e}")
        time.sleep(2 ** attempt * 2)
    raise last or ProviderError("Gemini request failed")


# ------------------------------------------------------------------ Files API
def upload(path: Path, mime: str = "video/mp4") -> Uploaded:
    path = Path(path)
    size = path.stat().st_size
    start_body = json.dumps({"file": {"display_name": path.name}}).encode("utf-8")
    _, hdrs = _request(f"{API}/upload/v1beta/files", data=start_body, method="POST", want_headers=True, headers={
        "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(size), "X-Goog-Upload-Header-Content-Type": mime,
        "Content-Type": "application/json"})
    url = next((v for k, v in hdrs.items() if k.lower() == "x-goog-upload-url"), "")
    if not url:
        raise ProviderError("Gemini did not return an upload address")
    body = _request(url, data=path.read_bytes(), method="POST", timeout=600, headers={
        "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize", "Content-Length": str(size)})
    info = json.loads(body.decode("utf-8")).get("file") or {}
    if not info.get("name") or not info.get("uri"):
        raise ProviderError(f"upload gave no file: {str(info)[:200]}")
    return Uploaded(info["name"], info["uri"])


def wait_active(name: str, timeout: float = 600) -> None:
    """Gemini processes an uploaded video before it can be used; poll until it is ACTIVE."""
    end = time.time() + timeout
    while time.time() < end:
        info = json.loads(_request(f"{API}/v1beta/{name}").decode("utf-8"))
        state = info.get("state", "")
        if state == "ACTIVE":
            return
        if state == "FAILED":
            raise ProviderError(f"Gemini could not process the video: {info.get('error')}")
        time.sleep(4)
    raise ProviderError("Gemini took too long to process the video")


def delete(name: str) -> None:
    try:
        _request(f"{API}/v1beta/{name}", method="DELETE", timeout=30)
    except ProviderError:
        pass                                # files expire by themselves after 48 hours


# ------------------------------------------------------------------ generateContent
def file_part(up: Uploaded, mime: str = "video/mp4") -> dict:
    return {"fileData": {"mimeType": mime, "fileUri": up.uri}}


def inline_part(path: Path, mime: str = "video/mp4") -> dict:
    data = Path(path).read_bytes()
    if len(data) > INLINE_LIMIT:
        raise ProviderError(f"{Path(path).name} is too big to send inline ({len(data) >> 20} MB)")
    return {"inlineData": {"mimeType": mime, "data": base64.b64encode(data).decode("ascii")}}


def ask(system: str, parts: list[dict], schema: dict | None, cfg: dict, *, resolution: str = "low",
        max_out: int = 8000, timeout: float = 600) -> Reply:
    """Send the parts (video + text) and return the model's JSON text."""
    models = [m for m in (cfg.get("gemini_model"), cfg.get("gemini_fallback")) if m]
    if not models:
        raise ProviderError("set gemini_model in config.json")
    last: ProviderError | None = None
    for model in models:                    # the main model can be busy (503) or retired (404): try the fallback
        try:
            return _ask_model(model, system, parts, schema, resolution, max_out, timeout)
        except ProviderError as e:
            last = e
            if not any(code in str(e) for code in ("HTTP 503", "HTTP 429", "HTTP 404", "empty reply")):
                raise
    raise last


def _ask_model(model: str, system: str, parts: list[dict], schema: dict | None, resolution: str,
               max_out: int, timeout: float) -> Reply:
    gen: dict = {"responseMimeType": "application/json", "maxOutputTokens": max_out, "temperature": 0.3,
                 "mediaResolution": {"low": "MEDIA_RESOLUTION_LOW", "medium": "MEDIA_RESOLUTION_MEDIUM"}[resolution]}
    if schema:
        gen["responseSchema"] = schema
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}], "generationConfig": gen}
    data = json.loads(_request(f"{API}/v1beta/models/{model}:generateContent", data=json.dumps(body).encode("utf-8"),
                               method="POST", timeout=timeout, headers={"Content-Type": "application/json"}).decode("utf-8"))
    cand = (data.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [])
    if not text.strip():
        raise ProviderError(f"empty reply from Gemini (finish: {cand.get('finishReason')}, "
                            f"feedback: {str(data.get('promptFeedback'))[:120]})")
    usage = data.get("usageMetadata") or {}
    return Reply(text, int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0)), model)
