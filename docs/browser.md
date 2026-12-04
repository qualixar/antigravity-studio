# Lane F: Google Flow through your own Chrome

Lane F lets the studio fill in Google Flow for you, using your own Flow subscription, so you do not need an API
key for images and video. It runs in a separate Chrome window you sign in to yourself. The studio never sees your
password.

## The studio Chrome profile

`agstudio browser setup` finds the Chrome you already have installed and opens it with a separate, dedicated
profile stored in the studio's data folder (not your everyday profile). It opens a normal Chrome window. The
studio does not add automation flags to that window, and it records the local port it uses to talk to it, on
`127.0.0.1` only.

You sign in to Google **once, by hand, in that window**. The login lives in that profile on your computer, so the
next run starts already signed in. The studio never opens a Google sign-in page for you and never types a
username, password or code. If Flow shows a sign-in page later, the studio stops and asks you to sign in.

Your Google login stays in your own browser. It is not copied into the studio, an API key or a config file.

## Assisted by default

In the default mode, **you click Generate**. For each shot the studio:

1. opens Flow,
2. sets Video, Ingredients, the aspect ratio, the model (Omni 1.2 Flash by default), 720p, the length
   (3 to 15 seconds) and one output, so it never spends credits on extra variants,
3. pins assets you already saved in Flow, such as your avatar (`--flow-assets "Me Avatar"`),
4. pastes the checked prompt,
5. moves focus to Start generation, and tells you it is waiting.

Flow only accepts new image files through your computer's file dialog, so the studio lists the approved
reference plates it wants and you drop them into the prompt box. Because a person has to do that step,
auto-submit refuses to run while files are waiting to be dropped in.

You press Start generation. The studio then waits until the new clip has finished rendering (a card that still
shows a percentage does not count), clicks Download the way you would, takes the finished file from the studio
Chrome's download folder (normally Downloads) and files it in your project with a SHA-256 receipt, ready for the
identity checks. If Flow ever offers only a paid 4K upscale, the studio stops and tells
you instead of spending credits.

## Auto-submit is opt-in

`agstudio lanes configure --lane-f-mode auto_submit` lets the studio press Generate itself. It does one request
at a time, with at least 20 seconds between them, and moves the pointer like a person would. Leave it off unless
you want it, and watch your Flow credits.

## Frames or ingredients

`--reference-mode` is `frames`, `ingredients` or `auto` (the default). In Frames mode the studio switches Flow to
Frames and puts the shot's approved start keyframe in the Start slot, and its end keyframe in the End slot when the
shot has one, using the same SHA-256 upload names as ingredients. Auto picks Frames exactly when the shot has an
approved start keyframe and falls back to ingredients otherwise. The result says which mode ran and why. Frames mode
sends no vault references, because the keyframe already carries the cast.

## Quiet runs

An auto-submit run stays in the background: the Chrome window is not brought forward, the tab is kept running at
full speed, and the studio takes no screenshots. Assisted runs still bring Chrome forward once, when you need to
press Generate. `--no-background` makes an auto-submit run bring the window up once at the start. A Google check
always brings it forward, because a person has to deal with it.

If a browser step fails for a passing reason, `flow generate` fills the page in once more before giving up (it never
presses Generate twice) and reports `attempts`. Browser errors carry a short, cleaned `detail` (home folders shown as
`~`, tokens and cookies removed) so the cause can be diagnosed.

## Waves

`agstudio flow wave` makes many shots with Lane F in auto-submit mode (it refuses otherwise and says how to switch).
It takes the shots you name with `--shot-ids`, or every shot with an approved keyframe and no chosen take. Each wave
submits up to `--wave-size` shots (3 by default), at least `--spacing-sec` apart (22 by default, never under 20), then
waits once for the results and downloads each clip by finding its prompt card, running the usual take checks. A
failed shot is listed with its reason and the run carries on with the next wave. Progress is kept in the project, so
a rerun skips shots already downloaded and collects clips that were submitted but not ready, without submitting them
again. Running `flow generate` for a shot by hand starts that shot over. A Google check or a spent quota stops the
whole run.

The studio finds a clip by scrolling Flow's results list in steps until the card with the shot's prompt shows, and
takes the button labelled exactly "Download". If that card shows Retry, Flow could not make the clip: the studio says
so at once (`flow_generation_failed`) instead of waiting, and never presses Retry, because a retry spends credits.

## Length, clearing and the edit page

Without `--duration-sec` the clip length is the shot's own `duration_sec` (rounded to whole seconds; a shot under 3 s
is made at Flow's 3 s minimum, and a shot over 15 s is refused so you can split it). The result's `settings` names the
value and where it came from. After setting Length the studio reads the slider (and the settings summary, when it
shows seconds) back from the page, and again just before Generate is pressed or handed over. If Flow shows a different
length it stops with `flow_duration_not_set` ("Flow still shows 3s, not the 8s this shot needs; nothing was
submitted"), in assisted and auto-submit mode alike.

Clearing the prompt before a download checks first and does nothing when the box is already empty, so Clear can no
longer fail a download.

Newer Flow builds draw a card's Download button only on hover, or only on the clip's own page (`/edit/<uuid>`). When
the card for the shot's prompt is there without one, the studio hovers it, then opens the clip's edit page (by the
card's link, or by clicking the card), presses the top-bar Download, chooses the 720p original, collects the file and
returns to the project. The result's `route` says `grid` or `edit_page`. It never presses a 4K or Upscaled option; if
only those are offered it stops with `flow_original_unavailable`. The `edit_download_button` and
`download_quality_option` selectors are not yet proven on a live page.

## Challenges stop the run

If Google asks for a check (a sign-in prompt, a captcha, "verify it's you", "unusual traffic", "you are
requesting generations too quickly"), the studio:

- stops at once,
- saves a screenshot to the project's evidence folder,
- brings the Chrome window forward on macOS, and says what it saw.

You finish the check in the window, then tell the studio to continue. **The studio never tries to get around a
challenge, and never retries one automatically.** There is no solver, no stealth mode and no workaround.

## When Flow's page changes

Flow's page layout changes from time to time. The studio keeps every button and field it needs in one versioned
file (captured from the live Flow page on 3 December 2026 and proven with a real 15-second avatar clip), and `agstudio browser selftest` checks that each one still exists on the live page. If something moved, the
studio reports "Flow's page changed" with the names of the missing parts and stops before clicking anything. Update the
studio and try again.

The selftest starts from wherever the Flow tab is: on Flow's home page it opens a new project first, the same way
`flow generate` does. Flow draws its controls a few seconds after each page load, so the studio waits for them,
closes any menu left open, and retries a click that lands while a menu is still sliding in. If the tab it was using
was closed, it picks the open Flow tab (or opens one). The Flow tab is kept running at full speed even when the
Chrome window is behind other windows.

## Fast browser helper

Lane F uses a small browser-control helper (agent-browser). `agstudio setup` offers to install it; you can also
run `agstudio runtimes install --names agent-browser`. If it is missing, Lane F tells you that command instead
of failing in a confusing way.

## Commands

| Command | What it does |
|---|---|
| `agstudio browser setup` | Open the studio Chrome profile so you can sign in once |
| `agstudio browser selftest` | Check the Flow page still matches what the studio expects |
| `agstudio flow generate --project-dir P --shot-id S` | Fill in one shot in Flow (assisted by default). Options: `--flow-assets`, `--model`, `--duration-sec`, `--aspect`, `--auto-submit`, `--reference-mode`, `--no-background` |
| `agstudio flow download` | Download the finished clip into the project |
| `agstudio flow wave --project-dir P` | Make many shots in Flow, a few at a time (auto-submit only). Options: `--shot-ids`, `--wave-size`, `--spacing-sec`, plus the `flow generate` settings and `--quality` |

Keep a local copy of everything you generate. Flow does not keep assets forever (about 18 months), and
the studio's receipts only protect files that are in your project folder.
