# Access lanes: how the studio reaches Google's models

A lane is a way to get a step done. You choose an order of lanes once, and the studio uses the first lane that
can do each step. It never moves a step to a lane that costs money without asking you first.

| Lane | What it is | Costs |
|---|---|---|
| **F** | Google Flow in your own Chrome, signed in as you, using your Flow subscription credits | Your Flow credits |
| **K** | A Google AI Studio API key, called directly | Free for text, judging and speech; paid for images and video |
| **H** | Hand-off: the studio writes the prompt and the file name, you run it in any tool and drop the result in | Whatever tool you use |
| **V** | Vertex AI | Not available in this release |

The default order is F, then K, then H. Change it with `agstudio lanes configure --order F K H`, and see what each step would use
and cost with `agstudio lanes status`.

## What a free AI Studio key covers

A key from [Google AI Studio](https://aistudio.google.com) with no billing set up covers:

- **Text and planning:** yes.
- **Judging** (the wardrobe, product, location and style checks in [Cast Lock](cast-lock.md)): yes.
- **Speech** (`agstudio voice line`, Gemini text-to-speech): yes.
- **Images:** no. Google's image models are paid-only.
- **Gemini Omni video:** no. It is paid-only too.

Both of those facts come from Google's pricing page (https://aistudio.google.com/docs/pricing), read on
3 December 2026. Prices change, so the studio keeps its own table with the date it was checked
(`agstudio budget status` and `agstudio lanes status` show estimates).

Without billing, a paid step fails with a plain message ("Google needs a billing account or prepaid credit")
rather than half-running. Use Lane F (your Flow credits) or Lane H for those steps, or add credit to your Google
billing account.

## Subscriptions are not API quota

Google AI Pro and Ultra plans do not give you API quota. Credits and limits from a Pro or Ultra plan apply inside
Google's own apps (Gemini, Flow), not to a key made in AI Studio. If you pay for Flow, use Lane F to spend those
credits; the key in Lane K is billed separately.

## Spend cap

Every paid call is checked against a per-project cap before it runs. The default cap is **$25**. A step that
would pass the cap is refused and nothing is charged. See the ledger with `agstudio budget status` and change
the cap with `agstudio budget set-cap`. The cap is stored in the project (`.studio/budget.json`), so each project
has its own.

## Free-tier data-use notice

On Google's free tier, Google may use your prompts and outputs to improve its products. On the paid tier, it does
not. Because of this, the studio shows the notice when you connect a key. Record that you have read it with
`agstudio lanes configure --acknowledge-free-tier`. If your script or images are private, use a billed key.

## Your API key

`agstudio connect google` stores the key in your operating system's keychain. If the system has no keychain, it
falls back to a file only you can read. The key is sent only in an HTTP header, never in a web address, and the
studio masks it in every message (`...ab12`). Set `GOOGLE_API_KEY` or `GEMINI_API_KEY` in the environment to
override the stored key for one session.

## Keep local copies from Flow

Flow keeps your generated assets for a limited time: about 18 months. After that they can expire. When the studio
downloads a clip from Flow it saves the original into your project folder and records a SHA-256 receipt. Do not
treat Flow as your archive. Keep your project folders backed up.

## Choosing a lane

- Only want to try it, no money: connect a free key (planning, judging and voices work) and use Lane H for the
  pictures and video, or use your Flow credits through Lane F.
- Already pay for Flow: put F first. The key is optional and only adds judging and voices.
- Want everything automated: add billing to the AI Studio project and put K first. Keep the spend cap low until
  you have seen a real project's cost.
