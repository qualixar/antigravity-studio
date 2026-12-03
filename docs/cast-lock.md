# Cast Lock: how the studio keeps faces, clothes and places the same

AI video models forget. Ask for the same woman in ten shots and you get ten similar women. Cast Lock is the
studio's answer: it does not trust the model to remember, it keeps a record of what each character, product and
place looks like, feeds that record into every shot, and checks every result against it before you see it.

## The chain, in order

1. **Canon pack.** For each character the studio makes a small set of reference images once: a turnaround sheet
   (front, three-quarter, profile), a master face close-up, and one plate per outfit. It also writes an identity
   block, which is the exact look in words (face, hair, build, wardrobe). You approve the pack. Nothing is
   generated downstream until you do. Products and locations get the same treatment (several angles, exact
   label text, fixed landmarks).
2. **Chained keyframes.** Each shot starts as a still image, not a video. The still is made from the approved
   plates for the characters, outfit, product and location in that shot, plus the verbatim identity block, and
   it can be chained from the previous shot's last frame so the scene flows. You approve the storyboard of
   stills before any video is made. Stills are cheap to redo; video is not.
3. **Gate 2A, five judgements.** Every keyframe and every sampled video frame is judged on five separate
   questions: face, wardrobe, product, location and style. A pass on one never rescues a fail on another. The
   overall verdict is the worst of the five.
4. **Animate from the approved keyframe.** The video model starts from the approved still, so the first frame is
   already correct. Where a shot needs more references than the video model accepts, the studio composes a
   keyframe first instead of dropping references.
5. **Takes and reshoot.** Each attempt is a take with its own file, SHA-256 and gate results. If a take fails,
   you reshoot that one shot; the other shots are untouched and the earlier takes are kept. You choose which
   take counts.

The studio records a receipt for each asset: lane, model, prompt hash, reference hashes, take number, gate scores
and cost.

## Half-price keyframes with the Batch API

With an API key, `agstudio storyboard batch --project-dir P` sends the keyframes as one Gemini Batch API job at
half the normal image price. Google usually finishes in minutes (24 hours at most); `agstudio storyboard collect
--project-dir P` writes the pictures, runs Gate 2A on each candidate and keeps the best, as `storyboard generate`
does. Add `--wait-minutes 10` to keep checking until the job is done.

A shot chains from the shot before it, so it goes into a batch only when that shot's keyframe is already
approved (or it is the first shot). The others are listed with the reason; batch them after approving the shot
before, make them with `storyboard generate`, or pass `--no-chain` to batch every shot from its plates alone.
Money is reserved per image before anything is sent, a second run reuses the job Google already has instead of
paying again, and an image that never comes back has its money given back. `agstudio storyboard cancel-batch
--batch batches/ID` stops a job.

## The five judgements

| Judgement | What it asks | How it is decided |
|---|---|---|
| face | Is this the same person as the approved anchors? | OpenCV YuNet finds faces, SFace compares them to the character's anchor faces (cosine similarity). Measured, not guessed. |
| wardrobe | Same clothes as the approved outfit plate? | A vision model with a written rubric (needs a Google AI Studio key; free tier is enough for text judging). |
| product | Same product, same label text, same shape? | Vision model with a rubric. |
| location | Same place, same landmarks? | Vision model with a rubric. |
| style | Same palette, lens and lighting as the style bible? | Vision model with a rubric. |

Each judgement returns one of four statuses: `PASS`, `FAIL`, `LOOK` (a human should look, it might be fine) or
`UNSCORABLE`.

## How the face check is set up

The face check uses two small models that run on your computer: YuNet (finds faces) and SFace (turns a face
into numbers you can compare). Nothing about your faces is uploaded for this check.

- **Threshold floor.** The same-person cutoff never goes below 0.363, which is OpenCV's published SFace
  threshold. Calibration can raise the cutoff for your cast. It can never lower it.
- **Calibration.** The default cutoff is only a starting point. `agstudio identity calibrate` fits the cutoff and
  a margin over the closest other character using your approved pack: at least 20 same-person samples and 20
  different-person samples.
- **What counts as good enough.** Calibration must reach 0 false accepts (no two different people accepted as
  the same) and at least 95% recall (real matches accepted). If it cannot, the face check does not pass
  anything on its own: it reports that a human must check.
- **Margin.** A face passes only if it is close enough to its own character and clearly closer to that character
  than to any other in the cast. That is what stops two characters from drifting into twins.

## What UNSCORABLE means

`UNSCORABLE` means the studio could not measure this judgement, so it refuses to guess. It never means pass.
Typical reasons:

- the face models are not installed (run `agstudio setup`, or `agstudio runtimes install`);
- the face check has not been calibrated yet;
- calibration did not reach 0 false accepts and 95% recall;
- no usable face was found (too small, turned away, hidden), or a character has no anchor images;
- a vision judgement had no API key, or the call failed.

An `UNSCORABLE` result routes the shot to you with the reason in plain words. The overall verdict becomes
`NEEDS_HUMAN`: it is not a failure and not a pass. Look at the frame, then approve it or reshoot.

## What Cast Lock does not do

It does not make a video model draw faces correctly; it makes bad results visible and cheap to redo. A face
check can miss a subtle change, which is why the default is that you approve the canon pack, the storyboard and
the final cut, and why a calibration that is not good enough stops the studio from passing anything on its own.
