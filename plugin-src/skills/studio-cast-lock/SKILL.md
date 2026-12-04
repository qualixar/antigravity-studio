---
name: studio-cast-lock
description: "Keep the same faces, clothes, products and places in every shot with Antigravity Studio's Cast Lock: canon packs, approved plates, chained keyframes, the local face check (OpenCV YuNet + SFace), calibration, UNSCORABLE results, takes and reshoots. Use when creating characters, when a face or outfit drifts between shots, or when a face check fails or cannot score."
---

# Cast Lock

Video models forget faces. Cast Lock keeps a record of what each character, product and place looks like, feeds it
into every shot, and checks every result against it before the person sees it.

## Canon packs

- **Characters:** `studio_cast_create` with an id (lowercase letters, digits, `-`, `_`), a name, the identity block
  (the exact look in words: face, hair, build, wardrobe) and up to three single-angle plates on grey (`front`,
  `three_quarter`, `profile`). Plates may be the person's own photos, given relative to the project. Generating
  plates is paid: say so and pass `confirmed_paid` only after the person agrees.
- **Products, places, style:** `studio_product_create` (angles and exact label text), `studio_location_create`
  (fixed landmarks), `studio_bible_create` (palette, lens, light).
- Present every plate and approve only on the person's word: `studio_cast_approve`, `studio_asset_approve`.
- Reuse an approved character in another project with `studio_library_save` and `studio_library_use`.

## The face check

It runs on the person's computer: YuNet finds faces and SFace compares them with the character's approved anchor
faces (cosine similarity). A face passes only if its score reaches the threshold and, with more than one character,
beats the closest other character by the margin. The threshold never goes below 0.363 (OpenCV's published SFace
value).

- **Calibrate once per cast:** `studio_identity_calibrate` with folders of same-person photos
  (`positives/<character>/`) and other-person photos (`negatives/<character>/`), at least 20 of each. It counts only
  if it reaches zero false accepts and 95% recall.
- **Until it is calibrated, every face result is `UNSCORABLE`.** That is not a failure and never a pass: present the
  frame or strip and ask the person. The same holds when the models are missing (`agstudio runtimes install yunet
  sface`), no usable face is found, or a character has no anchors.
- `studio_identity_check` checks any image or clip against the expected characters.

## Keyframes and takes

- `studio_check_keyframes` judges face, wardrobe, product, location and style separately; a pass on one never
  rescues a fail on another. Wardrobe, product, location and style use a vision model (a Google AI Studio key is
  needed; the free tier is enough for judging).
- Every video attempt is a take with its own file, SHA-256 and gate results. A failed take is reshot with a fix
  note (`studio_shot_reshoot`); the other shots and earlier takes are kept.
- `studio_movie_cast_check` (Gate 2) builds per-character contact strips across every shot; show them to the person.
  Gate 2 checks palette coherence, not faces.

## When a face drifts

Present the strip and the judgement (`score`, `margin`, `reason`), name the likely cause (a weak plate, too many
references, a crowded prompt), and propose one fix. Reshoot only after the person agrees, and stop asking the model
for more attempts after two reshoots: the person decides.
