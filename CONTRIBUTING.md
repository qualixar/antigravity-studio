# Contributing to Antigravity Studio

Thanks for helping. The most useful contributions are, in order: a gate that passed something it should have
failed (or the reverse), a project that broke the studio (with the manifest and the doctor output), a fix that
makes a gate catch more, and new original movie templates.

## Report a problem

Open an issue with the **Bug** template. Include the command or MCP tool you ran, the full JSON output, your OS,
the host app, and `agstudio doctor --json`. For gate disputes, attach `exports/gates.json` and the evidence image
it names (contact sheet, drift strip or seam frame).

## Change the code

1. Fork, then branch from `main`.
2. Set up: `uv sync --extra dev`.
3. Write the test first. Every gate change needs a test that fails on the old behaviour.
4. Run everything before opening a pull request:
   ```bash
   uv run ruff check src tests
   uv run pytest --cov=antigravity_studio --cov-fail-under=80
   node npm/bin/antigravity-studio.js doctor --json
   ```
5. Update `CHANGELOG.md` under an "Unreleased" heading, and the matching page in `docs/` if behaviour changed.
6. Open a pull request using the template.

## Rules for the codebase

- **Fail closed.** A gate that cannot measure something reports FAIL with the reason, never PASS.
- **Hash before you trust.** New artifacts get SHA-256 receipts; derived deliverables go in `receipts/derived/`
  so they never invalidate a verified master.
- **Silent stdout in `mcp` mode.** Nothing imported by the server may print.
- **Never alter a voice.** No filter may mute, replace or time-stretch an avatar's native audio.
- **Original content only.** Templates, examples and tests must pass Gate 7. No franchise names, logos or
  commercial music.
- **Small files.** Keep modules under 800 lines and functions focused.
- **Licences.** Only MIT, Apache-2.0, BSD or similar dependencies. FFmpeg is used as an external program.
- **No personal data.** No absolute paths from your machine, tokens or private names in commits.

## New movie templates

Add a builder next to `src/antigravity_studio/movie_template.py`, register it in `TEMPLATES`, and add a test
that it validates, stays within 2–6 characters and 30 shots, and passes Gate 7.

By contributing you agree that your work is released under the MIT licence of this repository.
