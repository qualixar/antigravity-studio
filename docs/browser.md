# Lane F: Google Flow through your own Chrome

Lane F lets the studio fill in Google Flow for you, using your own Flow subscription, so you do not need an API
key for images and video. It runs in a separate Chrome window you sign in to yourself. The studio never sees your
password.

<!-- verify-after-merge: this page is written from the Lane F design brief; command names and options are built on a parallel branch -->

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

1. opens your Flow project,
2. picks the model, aspect ratio and duration,
3. attaches the reference images (the approved character, product and location plates),
4. pastes the checked prompt,
5. moves focus to the Generate button, and tells you it is waiting.

You press Generate. The studio then waits for the clip, downloads the original (720p; a draft can use 360p), and
files it in your project with a SHA-256 receipt, ready for the identity checks. If Flow offers only a paid 4K
upscale, the studio stops and tells you instead of spending credits.

## Auto-submit is opt-in

`agstudio lanes configure --lane-f-mode auto_submit` lets the studio press Generate itself. It does one request
at a time, with at least 20 seconds between them, and moves the pointer like a person would. Leave it off unless
you want it, and watch your Flow credits.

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
file, and `agstudio browser selftest` checks that each one still exists on the live page. If something moved, the
studio reports "Flow's page changed" with the names of the missing parts and stops before clicking anything. Update the
studio and try again.

## Fast browser helper

Lane F uses a small browser-control helper (agent-browser). `agstudio setup` offers to install it; you can also
run `agstudio runtimes install --names agent-browser`. If it is missing, Lane F tells you that command instead
of failing in a confusing way.

## Commands

| Command | What it does |
|---|---|
| `agstudio browser setup` | Open the studio Chrome profile so you can sign in once |
| `agstudio browser selftest` | Check the Flow page still matches what the studio expects |
| `agstudio flow generate` | Fill in one shot in Flow (assisted by default) |
| `agstudio flow download` | Download the finished clip into the project |

Keep a local copy of everything you generate. Flow does not keep assets forever (about 18 months), and
the studio's receipts only protect files that are in your project folder.
