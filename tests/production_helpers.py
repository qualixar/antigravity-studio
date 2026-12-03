"""Shared fakes for the storyboard / shot / Lane K tests: a local Google, a vault, a face backend.

Nothing here touches the real Google API, keychain or network beyond 127.0.0.1.
"""

from __future__ import annotations

import base64
import io
import json
import re
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from PIL import Image

from antigravity_studio import identity
from tests.access_helpers import FAKE_KEY

ANCHOR_SIZE = (64, 64)


def png_bytes(color: tuple[int, int, int] = (200, 40, 40), size: tuple[int, int] = (96, 54)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def save_png(path: Path, color: tuple[int, int, int] = (200, 40, 40), size: tuple[int, int] = (96, 54)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png_bytes(color, size))
    return path


# --------------------------------------------------------------------------- fake Google


class FakeGoogle:
    """POST /v1beta/interactions with a scripted queue per kind; GET files and interactions."""

    def __init__(self, video_bytes: bytes = b"", base_ref: list[str] | None = None) -> None:
        self.video_bytes = video_bytes
        self.queue: dict[str, list[tuple[int, dict[str, Any]]]] = {"image": [], "video": [], "text": []}
        self.requests: list[dict[str, Any]] = []
        self.files_polls = 0
        self.processing_polls = 0
        self.inline_video = False
        self.stored: dict[str, dict[str, Any]] = {}
        self.text_reply = '{"status": "PASS", "reason": "matches the references", "timestamp": null}'
        self.base = ""
        self._server: HTTPServer | None = None

    # -- responses ---------------------------------------------------------
    def _default(self, kind: str, rid: str) -> dict[str, Any]:
        if kind == "image":
            part = {"type": "image", "mime_type": "image/png",
                    "data": base64.b64encode(png_bytes((10, 120, 200), (160, 90))).decode()}
        elif kind == "video":
            part = ({"type": "video", "mime_type": "video/mp4",
                     "data": base64.b64encode(self.video_bytes).decode()} if self.inline_video else
                    {"type": "video", "mime_type": "video/mp4",
                     "uri": f"{self.base}/files/vid-{rid}:download?alt=media"})
        else:
            part = {"type": "text", "text": self.text_reply}
        return {"id": f"v1_{rid}", "status": "completed", "object": "interaction",
                "steps": [{"type": "model_output", "content": [part]}]}

    def respond(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        fmt = (body.get("response_format") or {}).get("type", "text")
        kind = fmt if fmt in ("image", "video") else "text"
        rid = f"{len(self.requests):03d}"
        if self.queue[kind]:
            return self.queue[kind].pop(0)
        resp = self._default(kind, rid)
        self.stored[resp["id"]] = resp
        return 200, resp

    def count(self, kind: str) -> int:
        return sum(1 for r in self.requests if r["method"] == "POST" and r["kind"] == kind)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> FakeGoogle:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # silence
                return

            def _send(self, status: int, payload: bytes, ctype: str = "application/json",
                      extra: dict[str, str] | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(payload)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                fmt = (body.get("response_format") or {}).get("type", "text")
                kind = fmt if fmt in ("image", "video") else "text"
                fake.requests.append({"method": "POST", "path": self.path, "kind": kind, "body": body,
                                      "key": self.headers.get("x-goog-api-key"),
                                      "revision": self.headers.get("Api-Revision")})
                status, resp = fake.respond(body)
                extra = {"Retry-After": "0"} if status == 429 else None
                self._send(status, json.dumps(resp).encode(), extra=extra)

            def do_GET(self) -> None:
                fake.requests.append({"method": "GET", "path": self.path, "kind": "get", "body": None,
                                      "key": self.headers.get("x-goog-api-key"), "revision": None})
                if ":download" in self.path:
                    self._send(200, fake.video_bytes, "video/mp4")
                elif "/files/" in self.path:
                    fake.files_polls += 1
                    state = "PROCESSING" if fake.files_polls <= fake.processing_polls else "ACTIVE"
                    self._send(200, json.dumps({"state": state}).encode())
                else:
                    rid = re.search(r"/interactions/([^/?]+)", self.path)
                    found = fake.stored.get(rid.group(1)) if rid else None
                    self._send(200 if found else 404, json.dumps(found or {"error": "nf"}).encode())

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self._server.server_port}/v1beta"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()


def error_body(status: str, message: str) -> dict[str, Any]:
    return {"error": {"code": 0, "message": message, "status": status}}


def isolate_google(monkeypatch: Any, tmp_path: Path, fake: FakeGoogle) -> None:
    from antigravity_studio import google_media, retry

    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GOOGLE_API_KEY", FAKE_KEY)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv(google_media.ENV_BASE_URL, fake.base)
    monkeypatch.setattr(google_media, "RETRY_POLICY", retry.RetryPolicy(4, 0.0, 0.0, 30.0))
    monkeypatch.setattr(google_media, "_sleep", lambda _s: None)


# --------------------------------------------------------------------------- fake face backend


class FakeFaceBackend:
    """Embeds an image as one face. ``vec_for(img)`` decides the identity vector."""

    def __init__(self, vec_for: Any) -> None:
        self.vec_for = vec_for
        self.calls = 0

    def embed(self, img: Image.Image) -> list[identity.FaceEmbedding]:
        self.calls += 1
        return [identity.FaceEmbedding((0.0, 0.0, 100.0, 100.0), 0.99, tuple(self.vec_for(img)))]


A_VEC = (1.0, 0.0, 0.0, 0.0)
B_VEC = (0.0, 1.0, 0.0, 0.0)
GOOD_CAL = identity.Calibration(tau=0.5, delta=0.0, far=0.0, recall=1.0, n_pos=30, n_neg=30)


def anchor_matching_backend(frames_match: bool = True) -> FakeFaceBackend:
    """Anchor plates (64x64) are identity A; every other image is A (match) or B (mismatch)."""
    return FakeFaceBackend(lambda img: A_VEC if img.size == ANCHOR_SIZE or frames_match else B_VEC)


def install_face(monkeypatch: Any, backend: FakeFaceBackend) -> None:
    from antigravity_studio import identity_gate

    monkeypatch.setattr(identity_gate, "make_identity",
                        lambda: identity.FaceIdentity(backend=backend))


# --------------------------------------------------------------------------- fake vault + project


def _read(project_dir: Path) -> dict[str, Any]:
    return json.loads((Path(project_dir) / "movie.manifest.json").read_text())


def _write(project_dir: Path, data: dict[str, Any]) -> None:
    (Path(project_dir) / "movie.manifest.json").write_text(json.dumps(data, indent=2))


def _shot(data: dict[str, Any], shot_id: str) -> dict[str, Any]:
    return next(s for s in data["shots"] if s["id"] == shot_id)


def build_fake_vault() -> types.ModuleType:
    mod = types.ModuleType("antigravity_studio.vault")

    def character(project_dir: Path, cid: str) -> dict[str, Any]:
        return next(c for c in _read(project_dir)["asset_vault"]["characters"] if c["id"] == cid)

    def product(project_dir: Path, pid: str) -> dict[str, Any]:
        return next(p for p in _read(project_dir)["asset_vault"]["products"] if p["id"] == pid)

    def style_bible(project_dir: Path) -> dict[str, Any]:
        return _read(project_dir)["asset_vault"].get("style_bible", {})

    def shot_refs(project_dir: Path, shot_id: str) -> dict[str, Any]:
        data = _read(project_dir)
        vault, shot = data["asset_vault"], _shot(data, shot_id)
        chars = {cid: [character(project_dir, cid)["views"]["front"]] for cid in shot.get("characters", [])}
        prods = [product(project_dir, p)["views"]["front"] for p in shot.get("products", [])]
        locs = [p for loc in vault.get("locations", []) if loc["id"] == shot.get("location")
                for p in loc["plates"]]
        return {"characters": chars, "products": prods, "locations": locs,
                "style": list(vault.get("style_bible", {}).get("plates", []))}

    def identity_block(project_dir: Path, shot_id: str) -> str:
        data = _read(project_dir)
        texts = [character(project_dir, c)["identity_block"] for c in _shot(data, shot_id).get("characters", [])]
        return "\n".join(texts)

    def anchors(project_dir: Path) -> dict[str, list[str]]:
        return {c["id"]: [c["views"]["front"]] for c in _read(project_dir)["asset_vault"]["characters"]}

    def record_keyframe(project_dir: Path, shot_id: str, which: str, rel: str, status: str) -> dict[str, Any]:
        data = _read(project_dir)
        kf = _shot(data, shot_id).setdefault("keyframe", {"start": None, "end": None, "status": "todo",
                                                          "candidates": []})
        kf[which] = rel
        kf["status"] = status
        _write(project_dir, data)
        return kf

    def record_take(project_dir: Path, shot_id: str, take: dict[str, Any]) -> dict[str, Any]:
        data = _read(project_dir)
        _shot(data, shot_id).setdefault("takes", []).append(take)
        _write(project_dir, data)
        return take

    def choose_take(project_dir: Path, shot_id: str, take_id: str) -> dict[str, Any]:
        data = _read(project_dir)
        for t in _shot(data, shot_id).get("takes", []):
            t["chosen"] = t["id"] == take_id
        _write(project_dir, data)
        return {"chosen": take_id}

    def load_vault(project_dir: Path) -> dict[str, Any]:
        return _read(project_dir)["asset_vault"]

    def load_state(project_dir: Path) -> dict[str, Any]:
        return {}

    def image_verified(project_dir: Path, state: dict[str, Any], rel: str | None) -> tuple[bool, str]:
        return (bool(rel) and (Path(project_dir) / str(rel)).is_file()), "stub: file exists"

    registered: list[dict[str, Any]] = []

    def register_image(project_dir: Path, rel: str, *, artifact_id: str, stage: str, **extra: Any) -> dict[str, Any]:
        entry = {"rel": rel, "artifact_id": artifact_id, "stage": stage, **extra}
        registered.append(entry)
        return entry

    def make_artifact_id(prefix: str, *parts: str) -> str:
        return "_".join((prefix, *parts)).lower()

    for fn in (character, product, style_bible, shot_refs, identity_block, anchors, record_keyframe,
               record_take, choose_take, load_vault, load_state, image_verified, register_image,
               make_artifact_id):
        setattr(mod, fn.__name__, fn)
    mod.registered = registered
    return mod


def install_vault(monkeypatch: Any) -> types.ModuleType:
    import antigravity_studio

    mod = build_fake_vault()
    monkeypatch.setitem(sys.modules, "antigravity_studio.vault", mod)
    monkeypatch.setattr(antigravity_studio, "vault", mod, raising=False)
    return mod


def make_project(tmp_path: Path, *, shots: int = 2, with_product: bool = False) -> Path:
    """A movie project with one character (anchor plate), a location, a style plate and N shots."""
    root = tmp_path / "proj"
    save_png(root / "cast" / "rudra_front.png", (255, 0, 0), ANCHOR_SIZE)
    save_png(root / "locations" / "dam.png", (30, 90, 30))
    save_png(root / "style" / "look.png", (60, 60, 200))
    products = []
    if with_product:
        save_png(root / "products" / "bottle.png", (20, 200, 200), (128, 128))
        products = [{"id": "bottle", "views": {"front": "products/bottle.png"},
                     "watch_box": [0.25, 0.25, 0.75, 0.75]}]
    shot_rows = []
    for n in range(1, shots + 1):
        shot_rows.append({
            "id": f"s{n:02d}", "order": n, "duration_sec": 6.0, "characters": ["rudra"],
            "products": ["bottle"] if with_product else [], "location": "dam",
            "prompt": f"Rudra walks along the dam wall in monsoon light, shot {n}.",
            "chain_from_shot": None,
            "keyframe": {"start": None, "end": None, "status": "todo", "candidates": []}, "takes": [],
        })
    manifest = {
        "schema_version": "2.0.0", "title": "Test", "forbidden_terms": ["Real Person"],
        "asset_vault": {
            "style_bible": {"text": "grainy monsoon film", "plates": ["style/look.png"]},
            "characters": [{"id": "rudra", "name": "RUDRA", "identity_block": "RUDRA: tall, grey beard.",
                            "views": {"front": "cast/rudra_front.png"}}],
            "products": products,
            "locations": [{"id": "dam", "plates": ["locations/dam.png"]}],
        },
        "identity": {"calibration": GOOD_CAL.to_dict()},
        "shots": shot_rows,
    }
    _write(root, manifest)
    return root
