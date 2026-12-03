# Gemini app (macOS) setup

Antigravity Studio runs inside the Gemini app for Mac as a **Local MCP connector**: the app starts the studio on
your Mac and Gemini calls its `studio_*` tools. This page covers the whole path, from install to the first
`studio_doctor`, plus the one setting most people miss: **Task mode**.

> **Windows:** the Gemini app for Windows also has Chat and Task modes, but its Task mode does not offer Local MCP
> connectors or local folders yet (December 2026). On Windows, run the studio from Google Antigravity or Claude
> Code ([Installation by host](installation.md)); everything else in the studio works the same.

## Chat mode and Task mode

The Gemini app for Mac has a **Chat | Task** switch just below the "Ask Gemini" message box.

| Mode | Where it runs | Local MCP tools (`studio_*`) | Skills |
|---|---|---|---|
| **Chat** | Google's cloud | Never loaded | Yes |
| **Task** | Your Mac, inside a folder you attach | Loaded | Yes |

So the studio only works in **Task** mode. If Gemini says it has no `studio_*` tools, you are almost certainly in
Chat mode. Switch with the Chat | Task switch, the keyboard shortcut **⌘.**, or the View menu.

## Before you start

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`). FFmpeg is bundled with
the package, so there is nothing else to install. We recommend a permanent install, so the command you paste
into Gemini never changes when you upgrade:

```bash
uv tool install antigravity-studio
```

## Step by step

1. Print your exact values. This shows the connector name, the description, the command for your Mac, and
   where the skill file lives:

   ```bash
   agstudio install-plugin --target gemini-app
   ```

   (Without the permanent install, `uvx antigravity-studio install-plugin --target gemini-app` prints a
   version-pinned command instead.)

2. In the Gemini app, open **Customise** in the left sidebar, then **Connectors → + Custom → Local MCP**. Menu
   names can differ slightly between app versions.

3. Fill in the form with the printed values:

   | Field | Value |
   |---|---|
   | Name | `Antigravity Studio` |
   | Description | `Verified AI video, movie and Shorts studio (Google Flow, Flow Music, Genie, Stitch, HyperFrames, FFmpeg) with 7 fail-closed reliability gates and a YouTube copyright pre-flight gate.` |
   | Command | the printed `Command:` line, for example `<your home folder>/.local/share/uv/tools/antigravity-studio/bin/agstudio mcp` |

4. Tick **Allow full file access** only if you want the studio to read new files in `~/Downloads` (Flow, Flow
   Music, Genie and Stitch intake) and write the finished launch package to `~/Desktop`. Save.

5. Optional but recommended: add the skill. In **Customise → Skills**, add the contents of the printed
   `SKILL.md`. It teaches Gemini the studio's workflow and rules (gates first, never mute an avatar voice, no
   franchise names), and it tells Gemini to send you to Task mode if the tools are missing.

6. Start a new chat and switch from **Chat** to **Task** (the switch under the message box, or **⌘.**).

7. In Task mode, click the **Folders** chip and pick your project folder: the folder that holds, or will hold,
   your studio project. This gives the Task a workspace on your Mac.

8. Ask Gemini: **"Run studio_doctor."** A healthy answer reports `ok: true`, the version, which FFmpeg is in use
   (bundled or system) and whether Hindi captions can be shaped.

Then describe what you want to make. The studio starts in Director Mode and pauses for your approval after every
step.

## Upgrading

| You pasted | After an upgrade |
|---|---|
| The permanent `agstudio mcp` path (`uv tool install`) | Run `uv tool upgrade antigravity-studio`. The path stays the same, so there is nothing to re-paste. |
| A `uvx ... antigravity-studio==<version> ...` command | That command is pinned to one version. Run `install-plugin --target gemini-app` again and paste the new Command. |
| An `npx ... @qualixar/antigravity-studio@<version> ...` command | Same as uvx: re-run and re-paste. |

## When something goes wrong

| What you see | Fix |
|---|---|
| Gemini says it has no `studio_*` tools | Switch to **Task** mode (⌘.). Chat mode never loads Local MCP servers. Then check that the connector is switched on in Customise → Connectors. |
| No Folders chip | It appears in Task mode. Switch to Task first. |
| The connector fails to start | Re-run `agstudio install-plugin --target gemini-app` and paste the new Command. The command must be an absolute path, because Mac apps start servers without your shell's PATH. |
| Downloads intake or Desktop export is refused | Allow full file access on the connector. Intake reads `~/Downloads` and the package is written to `~/Desktop`, both outside the project folder. |
| `studio_doctor` says Hindi captions need FriBiDi | `brew install fribidi`, then ask again. |
| No Local MCP option in Customise | Your app version may not offer it yet. Add the Skill, and use Google Antigravity for the tools (see [Installation by host](installation.md)). |

## What Google documents, and what we tested

Google documents Skills for the Gemini app on Mac, and remote MCP connectors for the Gemini web app. The Local MCP
connector and the Chat/Task behaviour above were tested on the Mac app in December 2026; they are not yet in
Google's public docs, so labels can change between app versions. If yours differ, please open an issue with your
app version.
