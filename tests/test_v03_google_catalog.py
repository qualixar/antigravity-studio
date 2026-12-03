"""google_catalog against a local fake of GET /v1beta/models (no real Google endpoint is ever contacted)."""

from __future__ import annotations

import json
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from antigravity_studio import google_catalog as gc
from antigravity_studio.errors import ErrorClass, StudioError
from tests.access_helpers import FAKE_KEY, OTHER_KEY

PAGE1 = {
    "models": [
        {"name": "models/gemini-3.1-pro", "displayName": "Gemini 3.1 Pro",
         "supportedGenerationMethods": ["generateContent", "countTokens"],
         "inputTokenLimit": 1000000, "outputTokenLimit": 65536},
        {"name": "models/gemini-nano-banana-2.1", "displayName": "Nano Banana 2.1",
         "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 65536,
         "outputTokenLimit": 32768},
        {"name": "models/gemini-omni-1.2-flash", "displayName": "Omni"},
    ],
    "nextPageToken": "tok2",
}
PAGE2 = {
    "models": [
        {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-3.1-flash-tts", "supported_actions": ["generateContent"]},
        {"name": "models/lyria-3"},
        {"name": "models/veo-3.1-fast"},
    ],
}


class FakeServer:
    def __init__(self, script):
        self.script = list(script)  # list of (status, body, headers) consumed per request
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.requests.append({"path": self.path, "headers": dict(self.headers)})
                status, body, headers = outer.script.pop(0) if outer.script else (500, {}, {})
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}/v1beta"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture()
def server():
    created: list[FakeServer] = []

    def make(script):
        fake = FakeServer(script)
        created.append(fake)
        return fake

    yield make
    for fake in created:
        fake.close()


@pytest.fixture()
def opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never use a system proxy


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


def _no_sleep(_seconds):
    return None


def test_paginates_and_derives_families(server, opener):
    fake = server([(200, PAGE1, {}), (200, PAGE2, {})])
    models = gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    by_name = {m.name: m for m in models}
    assert len(models) == 7
    assert by_name["gemini-3.1-pro"].family == "text"
    assert by_name["gemini-3.1-pro"].display_name == "Gemini 3.1 Pro"
    assert by_name["gemini-3.1-pro"].methods == ("generateContent", "countTokens")
    assert by_name["gemini-3.1-pro"].input_token_limit == 1000000
    assert by_name["gemini-nano-banana-2.1"].family == "image"  # Nano Banana ids carry no "image" word
    assert by_name["gemini-omni-1.2-flash"].family == "video"
    assert by_name["gemini-embedding-001"].family == "embedding"
    assert by_name["gemini-3.1-flash-tts"].family == "tts"
    assert by_name["gemini-3.1-flash-tts"].methods == ("generateContent",)  # accepted from supported_actions
    assert by_name["lyria-3"].family == "music"
    assert by_name["veo-3.1-fast"].family == "video"
    second = parse_qs(urlparse(fake.requests[1]["path"]).query)
    assert second["pageToken"] == ["tok2"] and second["pageSize"] == ["1000"]


def test_key_is_only_in_the_header_never_the_url(server, opener):
    fake = server([(200, PAGE2, {})])
    gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    request = fake.requests[0]
    assert FAKE_KEY not in request["path"] and "key=" not in request["path"]
    assert {k.lower(): v for k, v in request["headers"].items()}["x-goog-api-key"] == FAKE_KEY


def test_unauthorized_is_classified_as_auth_and_leaks_no_key(server, opener):
    fake = server([(401, {"error": {"status": "UNAUTHENTICATED", "message": f"bad {FAKE_KEY}"}}, {})])
    with pytest.raises(StudioError) as exc:
        gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    failure = exc.value.failure
    assert failure.error_class is ErrorClass.AUTH
    assert FAKE_KEY not in failure.detail and FAKE_KEY not in failure.message


def test_forbidden_is_auth_too(server, opener):
    fake = server([(403, {"error": {"status": "PERMISSION_DENIED"}}, {})])
    with pytest.raises(StudioError) as exc:
        gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    assert exc.value.failure.error_class is ErrorClass.AUTH


def test_429_then_200_is_retried(server, opener):
    fake = server([(429, {"error": {"status": "RESOURCE_EXHAUSTED"}}, {"Retry-After": "2"}), (200, PAGE2, {})])
    waits: list[float] = []
    models = gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=waits.append)
    assert len(models) == 4 and len(fake.requests) == 2
    assert waits and waits[0] >= 2.0


@pytest.mark.parametrize("body", [b"<html>not json</html>", b"[1, 2]"])
def test_bad_json_body_is_a_plain_internal_failure(body):
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return body

    class Opener:
        def open(self, request, timeout=None):
            return Resp()

    with pytest.raises(StudioError) as exc:
        gc.list_models(FAKE_KEY, opener=Opener(), sleep=_no_sleep)
    assert exc.value.failure.code == "bad_catalog_response"


def test_text_models_default_family_and_image_by_id():
    assert gc.derive_family("gemini-3.1-flash-image", ("generateContent",)) == "image"
    assert gc.derive_family("gemini-3.1-pro", ("generateContent",)) == "text"


def test_refuses_plain_http_to_a_remote_host():
    with pytest.raises(StudioError) as exc:
        gc.list_models(FAKE_KEY, base_url="http://example.invalid/v1beta", sleep=_no_sleep)
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT


def test_page_loop_is_bounded(server, opener):
    page = {"models": [{"name": "models/a"}], "nextPageToken": "again"}
    fake = server([(200, page, {})] * (gc.MAX_PAGES + 5))
    with pytest.raises(StudioError) as exc:
        gc.list_models(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    assert exc.value.failure.code == "bad_catalog_response"


def test_bundled_families_cover_undocumented_ids():
    info = gc.model_info_from_api({"name": "models/gemini-omni-9"})
    assert info.family == "video" and info.methods == gc.BUNDLED_FAMILIES["gemini-omni"][1]
    assert gc.model_info_from_api({"name": "models/veo-4"}).family == "video"
    assert gc.model_info_from_api({"name": "models/lyria-9"}).family == "music"
    assert gc.model_info_from_api({"name": "models/imagen-4"}).family == "image"
    assert gc.model_info_from_api({"name": "models/gemini-3-pro-image"}).family == "image"
    assert gc.model_info_from_api({"name": "models/aqa", "supportedGenerationMethods": ["generateAnswer"]}
                                  ).family == "other"
    assert gc.model_info_from_api({"name": "models/mystery"}).family == "other"


def test_validate_key_counts_families(server, opener):
    fake = server([(200, PAGE1, {}), (200, PAGE2, {})])
    out = gc.validate_key(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)
    assert out == {"ok": True, "models": 7,
                   "families": {"embedding": 1, "image": 1, "music": 1, "text": 1, "tts": 1, "video": 2}}


def test_validate_key_propagates_auth(server, opener):
    fake = server([(401, {"error": {"status": "UNAUTHENTICATED"}}, {})])
    with pytest.raises(StudioError):
        gc.validate_key(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep)


# --------------------------------------------------------------------------- cache


def test_cache_is_used_when_fresh_and_never_stores_the_key(server, opener, data_dir):
    fake = server([(200, PAGE2, {})])
    first = gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=1000.0)
    assert first.cached is False and len(first.models) == 4
    second = gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=1500.0)
    assert second.cached is True and second.models == first.models and len(fake.requests) == 1
    raw = (data_dir / "cache" / "models.json").read_text(encoding="utf-8")
    assert FAKE_KEY not in raw and gc.key_fingerprint(FAKE_KEY) in raw
    assert len(gc.key_fingerprint(FAKE_KEY)) == 12


def test_stale_cache_refetches(server, opener):
    fake = server([(200, PAGE2, {}), (200, PAGE2, {})])
    gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=0.0)
    again = gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=90000.0)
    assert again.cached is False and len(fake.requests) == 2


def test_refresh_flag_and_other_key_bypass_the_cache(server, opener):
    fake = server([(200, PAGE2, {})] * 3)
    gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=0.0)
    gc.get_catalog(FAKE_KEY, refresh=True, opener=opener, base_url=fake.base, sleep=_no_sleep, now=1.0)
    other = gc.get_catalog(OTHER_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=2.0)
    assert other.cached is False and len(fake.requests) == 3


def test_corrupt_cache_is_ignored(server, opener, data_dir):
    cache = data_dir / "cache"
    cache.mkdir(parents=True)
    (cache / "models.json").write_text("{not json", encoding="utf-8")
    fake = server([(200, PAGE2, {})])
    out = gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=5.0)
    assert out.cached is False and len(out.models) == 4


def test_cached_catalog_reads_without_network_regardless_of_age(server, opener):
    fake = server([(200, PAGE2, {})])
    assert gc.cached_catalog(FAKE_KEY) is None
    gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=0.0)
    old = gc.cached_catalog(FAKE_KEY)
    assert old is not None and old.cached is True and len(old.models) == 4
    assert gc.cached_catalog(OTHER_KEY) is None


def test_unwritable_cache_does_not_fail_the_call(server, opener, data_dir, monkeypatch):
    monkeypatch.setattr(gc, "write_json_atomic", lambda *a: (_ for _ in ()).throw(OSError("read-only")))
    fake = server([(200, PAGE2, {})])
    out = gc.get_catalog(FAKE_KEY, opener=opener, base_url=fake.base, sleep=_no_sleep, now=0.0)
    assert len(out.models) == 4 and out.warnings


def test_bundled_table_can_name_a_family_the_id_patterns_miss(monkeypatch):
    monkeypatch.setitem(gc.BUNDLED_FAMILIES, "genie", ("video", ("generateContent",)))
    info = gc.model_info_from_api({"name": "models/genie-3", "supportedGenerationMethods": ["countTokens"]})
    assert info.family == "video"
