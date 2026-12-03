"""E6 character library (vault faked) and E7 per-character voices (a local fake HTTP server, never Google)."""

from __future__ import annotations

import base64
import json
import sys
import threading
import types
import wave
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from antigravity_studio import character_library, voices
from antigravity_studio.character_library import (
    studio_library_list,
    studio_library_save,
    studio_library_use,
)
from antigravity_studio.errors import ErrorClass, StudioError
from antigravity_studio.retry import RetryPolicy
from antigravity_studio.voices import studio_voice_line, studio_voice_map
from tests.access_helpers import FAKE_KEY, make_isolated


def _fail(fn, **kw):
    with pytest.raises(StudioError) as exc:
        fn(**kw)
    return exc.value.failure


# --------------------------------------------------------------------------- library


ENTRY = {"id": "rudra", "name": "RUDRA", "approved": True, "turnaround_sheet": "cast/rudra_turnaround.png",
         "views": {"front": "cast/rudra_front.png", "profile": "art/rudra_front.png", "extra": ""},
         "outfits": [{"id": "default", "plate": "cast/rudra_outfit.png"}, "junk", {"id": "x"}]}


@pytest.fixture()
def library_env(tmp_path, monkeypatch):
    make_isolated(tmp_path, monkeypatch)
    project = tmp_path / "proj"
    for rel, data in (("cast/rudra_turnaround.png", b"T"), ("cast/rudra_front.png", b"F"),
                      ("art/rudra_front.png", b"P"), ("cast/rudra_outfit.png", b"O")):
        (project / rel).parent.mkdir(parents=True, exist_ok=True)
        (project / rel).write_bytes(data)
    entries = {"rudra": dict(ENTRY)}

    def character(project_dir, cid):
        return entries[cid]

    fake = types.SimpleNamespace(character=character)
    monkeypatch.setitem(sys.modules, "antigravity_studio.vault", fake)
    return project, entries, tmp_path


def test_save_list_use_roundtrip(library_env):
    project, _, tmp = library_env
    saved = studio_library_save(project_dir=str(project), cid="rudra")
    manifest = json.loads((character_library.library_root() / "rudra/library.json").read_text(encoding="utf-8"))
    names = sorted(f["name"] for f in manifest["files"])
    assert saved["files"] == 4 and names == ["rudra_front.png", "rudra_front_2.png", "rudra_outfit.png",
                                              "rudra_turnaround.png"]
    assert all(len(f["sha256"]) == 64 for f in manifest["files"])
    assert manifest["entry"]["views"]["profile"] == "cast/rudra_front_2.png"
    assert studio_library_list()["characters"] == [
        {"cid": "rudra", "name": "RUDRA", "saved_at": manifest["saved_at"], "files": 4}]

    other = tmp / "other"
    other.mkdir()
    used = studio_library_use(project_dir=str(other), cid="rudra")
    assert used["ok"] and min(used["files"]) == "cast/rudra_front.png"
    assert (other / "cast/rudra_front_2.png").read_bytes() == b"P"
    assert used["entry"]["turnaround_sheet"] == "cast/rudra_turnaround.png"
    assert used["register"]["command"].startswith("agstudio cast create --project-dir ")
    assert not list(other.glob("*.manifest.json"))  # the manifest belongs to the vault module
    again = studio_library_use(project_dir=str(other), cid="rudra")  # identical files already there: fine
    assert again["ok"]


def test_save_refusals(library_env):
    project, entries, _ = library_env
    assert _fail(studio_library_save, project_dir=str(project), cid="Bad Id").code == "bad_character_id"
    assert _fail(studio_library_save, project_dir=str(project), cid="ghost").code == "unknown_character"
    entries["rudra"] = {**ENTRY, "approved": False}
    assert _fail(studio_library_save, project_dir=str(project), cid="rudra").code == "character_not_approved"
    entries["rudra"] = dict(ENTRY)
    (project / "cast/rudra_front.png").unlink()
    assert _fail(studio_library_save, project_dir=str(project), cid="rudra").code == "missing_character_file"


def test_use_refusals(library_env):
    project, _, tmp = library_env
    other = tmp / "other"
    other.mkdir()
    assert _fail(studio_library_use, project_dir=str(other), cid="rudra").code == "not_in_library"
    studio_library_save(project_dir=str(project), cid="rudra")
    (other / "cast").mkdir()
    (other / "cast/rudra_front.png").write_bytes(b"different")
    assert _fail(studio_library_use, project_dir=str(other), cid="rudra").code == "cast_file_exists"
    (other / "cast/rudra_front.png").unlink()
    stored = character_library.library_root() / "rudra/files/rudra_outfit.png"
    stored.write_bytes(b"tampered")
    assert _fail(studio_library_use, project_dir=str(other), cid="rudra").code == "library_file_changed"
    manifest_path = character_library.library_root() / "rudra/library.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["files"][0]["name"] = "../escape.png"
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    assert _fail(studio_library_use, project_dir=str(other), cid="rudra").code == "library_file_changed"


def test_list_skips_foreign_folders_and_empty_library(library_env):
    assert studio_library_list() == {"ok": True, "characters": []}
    root = character_library.library_root()
    (root / "junk").mkdir(parents=True)
    (root / "list").mkdir()
    (root / "list/library.json").write_text("[]", encoding="utf-8")
    (root / "stray.txt").write_text("x", encoding="utf-8")
    assert studio_library_list()["characters"] == []


# --------------------------------------------------------------------------- voices


class _Fake:
    """Local stand-in for the speech endpoint: scripted statuses, then a reply; records every request."""

    def __init__(self, statuses, reply):
        self.statuses, self.reply, self.requests = list(statuses), reply, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.requests.append({"path": self.path, "key": self.headers.get("x-goog-api-key"),
                                      "revision": self.headers.get("Api-Revision"), "body": json.loads(body)})
                status = fake.statuses.pop(0) if fake.statuses else 200
                payload = fake.reply if status == 200 else {"error": {"status": "UNAVAILABLE"}}
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1beta"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _reply(audio: bytes):
    return {"steps": [{"type": "user_input"},
                      {"type": "model_output", "content": [{"type": "audio", "data": base64.b64encode(audio).decode()}]}]}


@pytest.fixture()
def tts(tmp_path, monkeypatch):
    make_isolated(tmp_path, monkeypatch)
    monkeypatch.setenv("GOOGLE_API_KEY", FAKE_KEY)
    monkeypatch.setattr(voices, "POLICY", RetryPolicy(max_attempts=3, base_delay_sec=0.0, max_delay_sec=0.0))
    made = []

    def start(statuses=(), reply=None):
        fake = _Fake(statuses, reply if reply is not None else _reply(b"\x01\x00\x02\x00" * 2400))
        made.append(fake)
        monkeypatch.setattr(voices, "BASE_URL", fake.url)
        return fake

    project = tmp_path / "proj"
    project.mkdir()
    yield project, start
    for fake in made:
        fake.close()


def test_voice_line_writes_a_24k_mono_wav_and_keeps_the_key_out_of_the_url(tts):
    project, start = tts
    fake = start()
    studio_voice_map(project_dir=str(project), character="rudra", voice_name="Charon")
    out = studio_voice_line(project_dir=str(project), character="rudra", text="Namaste", lang="hi")
    sent = fake.requests[0]
    assert sent["path"] == "/v1beta/interactions" and sent["key"] == FAKE_KEY and FAKE_KEY not in sent["path"]
    assert sent["body"]["generation_config"]["speech_config"] == [{"voice": "Charon"}]
    assert sent["body"]["response_format"] == {"type": "audio", "mime_type": "audio/l16", "sample_rate": 24000}
    assert sent["body"]["input"][0]["content"][0]["text"] == "Namaste"
    with wave.open(out["path"], "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 24000, 4800)
    assert out["voice_name"] == "Charon" and out["lang"] == "hi" and len(out["sha256"]) == 64
    assert "free tier" in out["notice"]
    assert json.loads((project / "voices.json").read_text(encoding="utf-8")) == {
        "characters": {"rudra": {"voice_name": "Charon"}}}


def test_default_voice_explicit_voice_out_path_and_riff_passthrough(tts):
    project, start = tts
    riff = b"RIFF....WAVEdata"
    fake = start(reply=_reply(riff))
    out = studio_voice_line(project_dir=str(project), character="maya", text="Hi", voice_name="Puck",
                            out="audio/custom.wav")
    assert Path(out["path"]).as_posix().endswith("audio/custom.wav") and (project / "audio/custom.wav").read_bytes() == riff
    assert fake.requests[0]["body"]["generation_config"]["speech_config"] == [{"voice": "Puck"}]
    studio_voice_line(project_dir=str(project), character="maya", text="Hi again")
    assert fake.requests[1]["body"]["generation_config"]["speech_config"] == [{"voice": voices.DEFAULT_VOICE}]


def test_retries_rate_limit_then_succeeds(tts):
    project, start = tts
    fake = start(statuses=[429, 503])
    studio_voice_line(project_dir=str(project), character="maya", text="Hi")
    assert len(fake.requests) == 3


def test_gives_up_with_taxonomy_failure(tts):
    project, start = tts
    start(statuses=[503, 503, 503])
    f = _fail(studio_voice_line, project_dir=str(project), character="maya", text="Hi")
    assert f.error_class is ErrorClass.RETRYABLE and "attempts=3" in f.detail


def test_bad_replies_are_internal_failures(tts):
    project, start = tts
    for reply, detail in ((b"not json", "not JSON"), ({"steps": []}, "no audio"),
                          ({"steps": [{"type": "model_output", "content": [{"type": "audio", "data": "!!"}]}]},
                           "base64")):
        start(reply=reply)
        f = _fail(studio_voice_line, project_dir=str(project), character="maya", text="Hi")
        assert f.code == "bad_tts_response" and detail in f.detail


def test_candidates_shape_and_odd_pcm_length_are_accepted(tts):
    project, start = tts
    data = base64.b64encode(b"\x01\x00\x02").decode()
    start(reply={"candidates": [{"content": {"parts": [{"inlineData": {"data": data}}, {"text": "x"}]}}, "junk"]})
    out = studio_voice_line(project_dir=str(project), character="maya", text="Hi")
    with wave.open(out["path"], "rb") as wav:
        assert wav.getnframes() == 1  # the dangling odd byte is dropped


def test_input_validation_and_missing_key(tts, monkeypatch):
    project, start = tts
    start()
    p = str(project)
    assert _fail(studio_voice_line, project_dir=p, character="Maya!", text="x").code == "bad_character_id"
    assert _fail(studio_voice_line, project_dir=p, character="maya", text="x", lang="fr").code == "bad_language"
    assert _fail(studio_voice_line, project_dir=p, character="maya", text="  ").code == "bad_text"
    assert _fail(studio_voice_line, project_dir=p, character="maya", text="x" * 2001).code == "bad_text"
    assert _fail(studio_voice_line, project_dir=p, character="maya", text="x", voice_name="bad name").code == "bad_voice_name"
    assert _fail(studio_voice_map, project_dir=p, character="maya", voice_name="a-b").code == "bad_voice_name"
    assert _fail(studio_voice_map, project_dir=p, character="Maya", voice_name="Kore").code == "bad_character_id"
    monkeypatch.delenv("GOOGLE_API_KEY")
    assert _fail(studio_voice_line, project_dir=p, character="maya", text="x").code == "no_api_key"


def test_corrupt_voices_file_and_insecure_base_url(tts, monkeypatch):
    project, start = tts
    start()
    (project / "voices.json").write_text("{nope", encoding="utf-8")
    assert _fail(studio_voice_line, project_dir=str(project), character="maya", text="x").code == "bad_voices_file"
    (project / "voices.json").write_text('{"characters": 5}', encoding="utf-8")
    assert _fail(studio_voice_map, project_dir=str(project), character="maya", voice_name="Kore").code == "bad_voices_file"
    (project / "voices.json").unlink()
    monkeypatch.setattr(voices, "BASE_URL", "http://example.com/v1beta")
    assert _fail(studio_voice_line, project_dir=str(project), character="maya", text="x").code == "insecure_base_url"
