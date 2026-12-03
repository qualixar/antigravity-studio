"""Live Gemini model discovery (``GET /v1beta/models``) with a small on-disk cache.

The API key travels only in the ``x-goog-api-key`` header, never in the URL, and is never written
to disk: the cache stores a 12-character SHA-256 fingerprint so a different key invalidates it.
Keys are not checked by prefix, because Google's newer auth keys do not look like legacy ones.
"""

from __future__ import annotations

import hashlib
import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import read_json, write_json_atomic
from antigravity_studio.paths import user_data_dir
from antigravity_studio.retry import DEFAULT_POLICY, RetryPolicy, run_with_retry

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
PAGE_SIZE = 1000
MAX_PAGES = 20
REQUEST_TIMEOUT_SEC = 30.0
DEFAULT_MAX_AGE_SEC = 86400
FAMILIES = ("text", "image", "video", "tts", "music", "embedding", "other")
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Ids whose supported methods Google does not document in the model list: family and the methods
# we assume. Matched by id prefix.
BUNDLED_FAMILIES: dict[str, tuple[str, tuple[str, ...]]] = {
    "gemini-omni": ("video", ("generateContent",)),
    "veo": ("video", ("predictLongRunning",)),
    "lyria": ("music", ("predictLongRunning",)),
}


@dataclass(frozen=True)
class ModelInfo:
    name: str
    display_name: str
    methods: tuple[str, ...]
    input_token_limit: int | None
    output_token_limit: int | None
    family: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "display_name": self.display_name, "methods": list(self.methods),
            "input_token_limit": self.input_token_limit, "output_token_limit": self.output_token_limit,
            "family": self.family,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ModelInfo:
        return cls(
            str(raw["name"]), str(raw.get("display_name", "")), tuple(raw.get("methods", ())),
            raw.get("input_token_limit"), raw.get("output_token_limit"), str(raw["family"]),
        )


@dataclass(frozen=True)
class Catalog:
    models: tuple[ModelInfo, ...]
    cached: bool
    fetched_at: float
    warnings: tuple[str, ...] = ()


def _bundled(name: str) -> tuple[str, tuple[str, ...]] | None:
    for prefix, entry in BUNDLED_FAMILIES.items():
        if name.startswith(prefix):
            return entry
    return None


def derive_family(name: str, methods: tuple[str, ...]) -> str:
    """Work out what a model makes from its id and supported methods."""
    low = name.lower()
    if "embedding" in low or "embedContent" in methods:
        return "embedding"
    if "lyria" in low:
        return "music"
    if "tts" in low:
        return "tts"
    if "omni" in low or "veo" in low:
        return "video"
    if "image" in low or "imagen" in low or "nano-banana" in low:
        return "image"
    if "generateContent" in methods:
        return "text"
    return "other"


def model_info_from_api(raw: dict[str, Any]) -> ModelInfo:
    """Build a ModelInfo from one entry of the API's ``models`` array."""
    name = str(raw.get("name", "")).removeprefix("models/")
    methods = tuple(raw.get("supportedGenerationMethods") or raw.get("supported_actions") or ())
    bundled = _bundled(name)
    if not methods and bundled is not None:
        methods = bundled[1]
    family = derive_family(name, methods)
    if family == "other" and bundled is not None:
        family = bundled[0]
    return ModelInfo(
        name=name,
        display_name=str(raw.get("displayName") or raw.get("display_name") or name),
        methods=methods,
        input_token_limit=raw.get("inputTokenLimit"),
        output_token_limit=raw.get("outputTokenLimit"),
        family=family,
    )


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- HTTP


def _bad_response(detail: str) -> StudioError:
    return StudioError(StudioFailure(
        ErrorClass.INTERNAL, "bad_catalog_response",
        "Google sent back a model list the studio could not read.",
        "Try again in a moment; if it keeps happening, report it.",
        {"kind": "report_bug"}, None, detail,
    ))


def _check_base_url(base_url: str) -> None:
    parts = urllib.parse.urlparse(base_url)
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS):
        return
    raise StudioError(StudioFailure(
        ErrorClass.FIX_INPUT, "insecure_base_url",
        "The studio only sends your API key over https.",
        "Use an https address for the model service.", {"kind": "edit_input"},
    ))


def _fetch_page(key: str, url: str, opener: Any) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"x-goog-api-key": key, "Accept": "application/json"})
    with opener.open(request, timeout=REQUEST_TIMEOUT_SEC) as response:
        raw = response.read()
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _bad_response(f"not JSON: {type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise _bad_response("top level is not an object")
    return payload


def _page_url(base_url: str, token: str | None) -> str:
    query = {"pageSize": str(PAGE_SIZE)}
    if token:
        query["pageToken"] = token
    return f"{base_url.rstrip('/')}/models?{urllib.parse.urlencode(query)}"


def list_models(
    key: str,
    *,
    opener: Any = None,
    base_url: str = DEFAULT_BASE_URL,
    policy: RetryPolicy = DEFAULT_POLICY,
    sleep: Callable[[float], None] = time.sleep,
) -> list[ModelInfo]:
    """Fetch every model the key can see, following ``nextPageToken``. Retries 429/5xx."""
    _check_base_url(base_url)
    http = opener if opener is not None else urllib.request.build_opener()
    models: list[ModelInfo] = []
    token: str | None = None
    for _ in range(MAX_PAGES):
        url = _page_url(base_url, token)
        page = run_with_retry(lambda url=url: _fetch_page(key, url, http), policy=policy, sleep=sleep)
        models.extend(model_info_from_api(m) for m in page.get("models", []) if isinstance(m, dict))
        token = page.get("nextPageToken") or None
        if not token:
            return models
    raise _bad_response(f"more than {MAX_PAGES} pages of models")


def _family_counts(models: list[ModelInfo] | tuple[ModelInfo, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for model in models:
        counts[model.family] = counts.get(model.family, 0) + 1
    return counts


def validate_key(key: str, **kwargs: Any) -> dict[str, Any]:
    """One list call: proves the key works. Raises StudioError (AUTH on 401/403) otherwise."""
    models = list_models(key, **kwargs)
    return {"ok": True, "models": len(models), "families": _family_counts(models)}


# --------------------------------------------------------------------------- cache


def _cache_path() -> Path:
    return user_data_dir() / "cache" / "models.json"


def _read_cache(key: str) -> Catalog | None:
    path = _cache_path()
    try:
        raw = read_json(path)
        if raw["key_fingerprint"] != key_fingerprint(key):
            return None
        models = tuple(ModelInfo.from_dict(m) for m in raw["models"])
        return Catalog(models, True, float(raw["fetched_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None  # missing, unreadable or malformed cache: treated as a miss and refetched


def cached_catalog(key: str) -> Catalog | None:
    """The cached catalog for this key at any age, with no network call; None when absent."""
    return _read_cache(key)


def _write_cache(key: str, models: list[ModelInfo], fetched_at: float) -> tuple[str, ...]:
    payload = {
        "fetched_at": fetched_at,
        "key_fingerprint": key_fingerprint(key),
        "models": [m.to_dict() for m in models],
    }
    try:
        write_json_atomic(_cache_path(), payload)
    except OSError:
        return ("The model list could not be cached on disk; it will be fetched again next time.",)
    return ()


def get_catalog(
    key: str,
    *,
    refresh: bool = False,
    max_age_sec: float = DEFAULT_MAX_AGE_SEC,
    now: float | None = None,
    **kwargs: Any,
) -> Catalog:
    """Return the model catalog, from cache when it is fresh and was fetched with this key."""
    moment = now if now is not None else time.time()
    if not refresh:
        hit = _read_cache(key)
        if hit is not None and 0 <= moment - hit.fetched_at <= max_age_sec:
            return hit
    models = list_models(key, **kwargs)
    warnings = _write_cache(key, models, moment)
    return Catalog(tuple(models), False, moment, warnings)
