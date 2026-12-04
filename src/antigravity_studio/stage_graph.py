"""Stage graph (WS5): which production step is done, waiting for a human, or out of date.

Nodes form a dependency graph. When an approved node is changed, every node that depends on it
(directly or through others) and has already started becomes ``stale`` so nothing built on old
work is shipped by accident. ``next_actions`` turns the graph into one plain-language next step
for the agent. Three modes decide which nodes need a human approval: ``director`` (all),
``producer`` (cast, storyboard_approval, final_cut) and ``auto`` (none; the gates still run).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from antigravity_studio import scene_breakdown
from antigravity_studio.errors import ErrorClass, StudioError, StudioFailure
from antigravity_studio.hashing import utc_now_iso
from antigravity_studio.tool_registry import studio_tool

NODES: tuple[str, ...] = (
    "story", "beat_sheet", "cast", "bible", "scene_breakdown", "keyframes", "storyboard_approval", "animation",
    "voice", "rough_cut", "director_cut", "final_cut", "export",
)
DEPENDS_ON: dict[str, tuple[str, ...]] = {
    "story": (),
    "beat_sheet": ("story",),
    "cast": ("beat_sheet",),
    "bible": ("beat_sheet",),
    "scene_breakdown": ("beat_sheet",),
    "keyframes": ("cast", "bible", "scene_breakdown"),
    "storyboard_approval": ("keyframes",),
    "animation": ("storyboard_approval",),
    "voice": ("beat_sheet",),
    "rough_cut": ("animation", "voice"),
    "director_cut": ("rough_cut",),
    "final_cut": ("director_cut",),
    "export": ("final_cut",),
}
STATES = ("todo", "running", "needs_approval", "approved", "failed", "stale")
MODES = ("director", "producer", "auto")
APPROVAL_NODES: dict[str, frozenset[str]] = {
    "director": frozenset(NODES),
    "producer": frozenset({"cast", "scene_breakdown", "storyboard_approval", "final_cut"}),
    "auto": frozenset(),
}
_DOING = {
    "story": "Write the story and the logline",
    "beat_sheet": "Break the story into beats with narration or dialogue",
    "cast": "Create the cast (studio_cast_create) and approve each character",
    "bible": "Create the style bible (studio_bible_create)",
    "scene_breakdown": "Write each scene's action and camera coverage with the person (studio_scene_breakdown "
                       "with write_template=true gives a skeleton) before any keyframes",
    "keyframes": "Generate and record the start and end keyframes for every shot",
    "storyboard_approval": "Show the storyboard to the human",
    "animation": "Animate the shots (Ken Burns for normal beats, image-to-video for hero beats)",
    "voice": "Record the voice track",
    "rough_cut": "Assemble the rough cut (studio_cut_rough)",
    "director_cut": "Apply the director's order and trims (studio_cut_director)",
    "final_cut": "Run the final cut with the mix and gates (studio_cut_final)",
    "export": "Package the deliverables for export",
}


def _items(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    raw = manifest.get("shots") if isinstance(manifest.get("shots"), list) else manifest.get("beats")
    return [x for x in raw or [] if isinstance(x, dict)]


def work_done(manifest: dict[str, Any]) -> dict[str, bool]:
    """Which stages' work visibly exists in the project (live E2E fix: the graph never moved on its own)."""
    items = _items(manifest)
    vault_data = manifest.get("asset_vault") or {}
    chars = [c for c in vault_data.get("characters") or [] if isinstance(c, dict)]
    faceless = manifest.get("kind") == "faceless" or "beats" in manifest and "shots" not in manifest
    keyframes = [((x.get("keyframe") or {}).get("start"), (x.get("keyframe") or {}).get("status")) for x in items]
    chosen = [any(isinstance(t, dict) and t.get("chosen") for t in x.get("takes") or []) for x in items]
    audio = manifest.get("audio") or {}
    return {
        "story": bool(items) or bool(str(manifest.get("logline") or "").strip()),
        "beat_sheet": bool(items) and all(str(x.get("prompt") or x.get("narration") or "").strip() for x in items),
        "cast": (bool(chars) and all(c.get("approved") for c in chars)) or (faceless and not chars),
        "bible": bool((vault_data.get("style_bible") or {}).get("approved")),
        "scene_breakdown": scene_breakdown.is_complete(manifest) or scene_breakdown.is_legacy(manifest),
        "keyframes": bool(items) and all(start for start, _ in keyframes),
        "storyboard_approval": bool(items) and all(status == "approved" for _, status in keyframes),
        "animation": bool(items) and all(chosen),
        "voice": bool(audio.get("keep_native_audio")) or not any(str(x.get("narration") or "").strip() for x in items),
    }


def _check_node(node: str) -> str:
    if node not in DEPENDS_ON:
        raise ValueError(f"Unknown stage '{node}'. Stages: {', '.join(NODES)}")
    return node


def requires_approval(mode: str, node: str) -> bool:
    return node in APPROVAL_NODES[mode]


def dependents(node: str) -> list[str]:
    """Every node that depends on ``node``, directly or through others, in pipeline order."""
    found: set[str] = set()
    frontier = [node]
    while frontier:
        current = frontier.pop()
        for name, deps in DEPENDS_ON.items():
            if current in deps and name not in found:
                found.add(name)
                frontier.append(name)
    return [n for n in NODES if n in found]


def _entry(raw: dict[str, Any] | None, node: str) -> dict[str, Any]:
    base = {"state": "todo", "updated_at": "", "depends_on": list(DEPENDS_ON[node])}
    return {**base, **(raw or {})}


def _load(project_dir: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    from antigravity_studio import vault

    try:
        manifest = vault.load_manifest(project_dir)
    except FileNotFoundError:
        return "director", {n: _entry(None, n) for n in NODES}
    mode = manifest.get("mode") or "director"
    graph = manifest.get("stage_graph") or {}
    return mode, {n: _entry(graph.get(n), n) for n in NODES}


def load_graph(project_dir: Path) -> dict[str, Any]:
    """{"mode": ..., "nodes": {node: {state, updated_at, depends_on}}} with defaults filled."""
    mode, nodes = _load(Path(project_dir).expanduser())
    return {"mode": mode, "nodes": nodes}


def _write(project_dir: Path, change: Any) -> dict[str, Any]:
    from antigravity_studio import vault

    def apply(manifest: dict[str, Any]) -> None:
        mode = manifest.get("mode") or "director"
        nodes = {n: _entry((manifest.get("stage_graph") or {}).get(n), n) for n in NODES}
        manifest["stage_graph"] = change(mode, nodes)

    return vault.update_manifest(Path(project_dir).expanduser(), apply, create=True)["stage_graph"]


def _stamp(entry: dict[str, Any], state: str) -> dict[str, Any]:
    return {**entry, "state": state, "updated_at": utc_now_iso()}


def _stale_dependents(nodes: dict[str, dict[str, Any]], node: str) -> dict[str, dict[str, Any]]:
    out = dict(nodes)
    for dep in dependents(node):
        if out[dep]["state"] != "todo":
            out[dep] = _stamp(out[dep], "stale")
    return out


def set_mode(project_dir: Path, mode: str) -> dict[str, Any]:
    from antigravity_studio import vault

    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")

    def apply(manifest: dict[str, Any]) -> None:
        manifest["mode"] = mode

    vault.update_manifest(Path(project_dir).expanduser(), apply, create=True)
    return load_graph(project_dir)


def set_state(project_dir: Path, node: str, state: str) -> dict[str, Any]:
    """Set a node's state. Leaving 'approved' (or restarting work) makes started dependents stale."""
    _check_node(node)
    if state not in STATES:
        raise ValueError(f"state must be one of {STATES}")

    def change(_mode: str, nodes: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        was = nodes[node]["state"]
        out = {**nodes, node: _stamp(nodes[node], state)}
        return _stale_dependents(out, node) if was == "approved" and state != "approved" else out

    return {"node": node, "state": state, "graph": _write(project_dir, change)}


def mark_changed(project_dir: Path, node: str) -> dict[str, Any]:
    """The node's content was edited: it needs work/approval again and started dependents go stale."""
    _check_node(node)

    def change(mode: str, nodes: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        state = "needs_approval" if requires_approval(mode, node) else "todo"
        return _stale_dependents({**nodes, node: _stamp(nodes[node], state)}, node)

    return {"node": node, "graph": _write(project_dir, change)}


def complete(project_dir: Path, node: str) -> dict[str, Any]:
    """The work for ``node`` finished: wait for a human, or approve straight away when the mode allows."""
    _check_node(node)

    def change(mode: str, nodes: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        state = "needs_approval" if requires_approval(mode, node) else "approved"
        return {**nodes, node: _stamp(nodes[node], state)}

    graph = _write(project_dir, change)
    return {"node": node, "state": graph[node]["state"], "graph": graph}


def observe(project_dir: Path) -> dict[str, dict[str, Any]]:
    """The graph as the project stands: every ready stage whose work exists is moved forward, in memory.

    Pure (no write): the derived states follow from the project's facts every time, so a read never
    rewrites the manifest. Only a human approval (stage approve) is stored.
    """
    from antigravity_studio import vault

    graph = load_graph(project_dir)
    mode, out = graph["mode"], dict(graph["nodes"])
    try:
        manifest = vault.load_manifest(Path(project_dir).expanduser())
    except (FileNotFoundError, ValueError):
        return out
    done = work_done(manifest)
    legacy = scene_breakdown.is_legacy(manifest)  # keyframes made before the stage existed: never block them
    for node in NODES:
        ready = all(out[d]["state"] == "approved" for d in DEPENDS_ON[node])
        if out[node]["state"] == "needs_approval" and not requires_approval(mode, node):
            out[node] = {**out[node], "state": "approved"}  # the mode changed: no human needed any more
        elif ready and done.get(node) and out[node]["state"] in ("todo", "failed"):  # stale: redo, never auto
            # `storyboard approve` already was the human approval; an old project has no breakdown to approve
            human_act = node == "storyboard_approval" or (node == "scene_breakdown" and legacy)
            state = "needs_approval" if requires_approval(mode, node) and not human_act else "approved"
            out[node] = {**out[node], "state": state}
    return out


_VAULT_FACT = {"cast": "approve every character with cast approve first",
               "bible": "approve the style bible with asset approve --kind bible first",
               "scene_breakdown": "finish the scene breakdown with scene breakdown first (every shot covered, "
                                  "three different angles in any scene with two or more characters)",
               "storyboard_approval": "approve the keyframes with storyboard approve first"}


def approve(project_dir: Path, node: str) -> dict[str, Any]:
    """A human approves a node that is waiting (needs_approval) or was re-opened (stale)."""
    from antigravity_studio import vault

    _check_node(node)
    current = observe(project_dir)[node]["state"]
    if current == "approved":
        return {"node": node, "state": "approved", "already": True}
    if node in _VAULT_FACT:
        try:
            facts = work_done(vault.load_manifest(Path(project_dir).expanduser()))
        except FileNotFoundError:
            facts = {}
        if not facts.get(node):
            raise ValueError(f"'{node}' cannot be approved yet: {_VAULT_FACT[node]}.")
    nodes = observe(project_dir)
    blockers = [d for d in DEPENDS_ON[node] if nodes[d]["state"] != "approved"]
    if blockers:  # review HIGH 9: never approve a stage built on unapproved work
        raise ValueError(f"'{node}' cannot be approved before {', '.join(blockers)}.")
    if current == "stale":
        raise ValueError(f"'{node}' is out of date because an earlier stage changed; redo it first.")
    if current != "needs_approval":
        raise ValueError(f"'{node}' is {current}; only a stage waiting for approval can be approved. "
                         f"Run stage next to see what to do first.")
    set_state(project_dir, node, "approved")
    return {"node": node, "state": "approved"}


def next_actions(project_dir: Path) -> dict[str, Any]:
    """Plain-language next step: do the first ready node, or ask the human to approve a waiting one."""
    nodes = observe(project_dir)
    mode = load_graph(project_dir)["mode"]
    actions: list[dict[str, str]] = []
    for node in NODES:
        state = nodes[node]["state"]
        blockers = [d for d in DEPENDS_ON[node] if nodes[d]["state"] != "approved"]
        if state == "needs_approval":
            text = f"Ask the human to approve '{node}', then run stage approve."
        elif state == "running":
            text = f"'{node}' is running; wait for it to finish."
        elif state in ("todo", "failed", "stale") and not blockers:
            lead = {"failed": "Retry", "stale": "Redo (an earlier step changed)"}.get(state, "Do")
            text = f"{lead}: {_DOING[node]}."
        else:
            continue
        actions.append({"node": node, "state": state, "action": text})
    done = all(n["state"] == "approved" for n in nodes.values())
    if done:
        return {"ok": True, "mode": mode, "done": True, "next": "Every stage is approved. Nothing is left to do.",
                "actions": []}
    nxt = actions[0]["action"] if actions else "Nothing can start: an earlier stage is blocked. Check failed nodes."
    return {"ok": True, "mode": mode, "done": False, "next": nxt, "actions": actions}


def touch(project_dir: Path, node: str) -> None:
    """Vault/cut tools call this after an edit; it is a no-op when the project has no stage graph yet."""
    mode_nodes = _load(Path(project_dir).expanduser())[1]
    if any(e["updated_at"] for e in mode_nodes.values()):
        mark_changed(project_dir, node)


# --------------------------------------------------------------------------- tools


@studio_tool("studio_stage_next", ("stage", "next"))
def studio_stage_next(*, project_dir: str) -> dict[str, Any]:
    """Say, in plain language, what the agent should do next and which stages wait for a human."""
    from antigravity_studio.conversation import conversation_state

    return {**next_actions(Path(project_dir)), "conversation": conversation_state(Path(project_dir))}


def _plain(exc: ValueError) -> StudioError:
    return StudioError(StudioFailure(ErrorClass.FIX_INPUT, "stage_not_ready", str(exc),
                                     "Run stage next to see what to do first.", {"kind": "edit_input"}))


@studio_tool("studio_stage_approve", ("stage", "approve"))
def studio_stage_approve(*, project_dir: str, node: str) -> dict[str, Any]:
    """A human approves one stage (for example cast, storyboard_approval or final_cut)."""
    try:
        result = approve(Path(project_dir), node)
    except ValueError as exc:
        raise _plain(exc) from exc
    return {"ok": True, **result, "next": next_actions(Path(project_dir))["next"]}


@studio_tool("studio_stage_mode", ("stage", "mode"))
def studio_stage_mode(*, project_dir: str, mode: str = "director") -> dict[str, Any]:
    """Choose how much the human approves: director (everything), producer (cast, storyboard, final) or auto."""
    try:
        return {"ok": True, **set_mode(Path(project_dir), mode)}
    except ValueError as exc:
        raise _plain(exc) from exc
