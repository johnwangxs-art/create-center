---
name: editing-table-image-text
description: Use when replacing exactly located text inside scanned tables, invoices, receipts, purchase orders, vouchers, or document images while preserving non-target pixels.
---

# Editing Table Image Text

## Safety Rule

Treat every model-produced coordinate and JSON field as untrusted input. API models may propose coordinates but cannot self-confirm a source match.

Never edit from a legacy config or from a handwritten `status: "verified"`. An Unvalidated legacy config must be rejected before any output file is opened.

The fixed command order is:

`check_requirements.py → prepare_job.py → confirm_job.py → validate_job.py → edit_table_row.py or edit_stamp_inclusive_row.py → final report check`

Do not skip or reorder these commands.

## 1. Preflight

Run with the available Python environment:

```bash
python3 scripts/check_requirements.py --json
```

STOP when `ready` is not `true`. Do not install dependencies without user approval. Use a legally obtained SimSun path; never bundle or download `SIMSUN.TTC`.

## 2. Generate Source-Match Evidence

Scan the full image at original resolution. Propose exactly one tight text-only box in Pillow form `[left, top, right_exclusive, bottom_exclusive]`. Exclude borders and neighboring content.

```bash
python3 scripts/prepare_job.py \
  --input /absolute/source.jpg \
  --original-text '完整原文字，包括标点和空格' \
  --box LEFT TOP RIGHT BOTTOM \
  --output-dir /absolute/job/evidence
```

The command creates a coordinate overlay, context preview, 4× crop, source hash, crop hash, and `evidence-manifest.json`. It never edits the image.

STOP when the crop is incomplete, ambiguous, touches a table line, shows different text, or the tools cannot return the evidence images for visual inspection. Leave status as `needs_confirmation`.

## 3. Confirm the Complete Text

Preferred cross-platform route: provide full-image OCR observations using `scripts/example-ocr.json`.

```bash
python3 scripts/confirm_job.py \
  --evidence-manifest /absolute/job/evidence/evidence-manifest.json \
  --ocr-json /absolute/job/ocr.json \
  --output /absolute/job/confirmation-manifest.json
```

Automatic confirmation requires exactly one complete match. Do not remove spaces, punctuation, project-code characters, or names. Partial OCR, corrected OCR, zero matches, and multiple matches remain `needs_confirmation` or are rejected.

When OCR is unavailable, only a confirmation identifier supplied by the user or external host may be used:

```bash
python3 scripts/confirm_job.py \
  --evidence-manifest /absolute/job/evidence/evidence-manifest.json \
  --external-confirmation-id USER_OR_HOST_SUPPLIED_ID \
  --output /absolute/job/confirmation-manifest.json
```

The API model must not invent this identifier. STOP unless the resulting status is `confirmed`.

## 4. Build the Edit Config

Start from `scripts/example-config.json` or `scripts/example-stamp-config.json`.

Required invariants:

- `target.old_text_box` exactly equals `source_match.box`.
- `original_text` exactly equals `matched_text`; `match_count` is `1`.
- `source_match.box` lies inside the target cell and configured row.
- `preserve_boxes` contain text ink only and exclude all borders.
- `line_strips` contain 4–6 px source strips around every divider.
- `skew.line_centers` contains at least two long horizontal borders.
- `input` differs from every output path.
- Replacement color is `#000000`.
- Default typography is SimSun 24 px, line advance 24, weight offset 0.5 px.
- Supply complete `target.text`; do not manually remove spaces to influence wrapping.

If a colored stamp begins inside the target row and crosses its lower border, use the stamp-inclusive example and include the complete stamp region and every row cell.

## 5. Validate Before Editing

```bash
python3 scripts/validate_job.py \
  --config /absolute/job/config.json \
  --confirmation-manifest /absolute/job/confirmation-manifest.json \
  --output /absolute/job/validated-job.json
```

Set `config.validated_job` to that exact output path before running the command. The validated digest binds the source hash, crop hash, complete text, match box, row, target, and selected route.

STOP on every validation error. Never edit by adding `status: "verified"` manually.

## 6. Run the Selected Editor

Without a crossing stamp:

```bash
python3 scripts/edit_table_row.py --config /absolute/job/config.json
```

With a crossing stamp:

```bash
python3 scripts/edit_stamp_inclusive_row.py --config /absolute/job/config.json
```

Both routes recheck the validated-job digest and source hash before opening output files.

## 7. Required Pixel Behavior

- Preserve pixels above the edited row exactly.
- Translate downstream content by exactly `expand_by`.
- Move a crossing stamp as one complete source-pixel block; never redraw or enhance it.
- Fill inserted bands with sampled neutral scan texture; never use a solid white cell fill.
- Clear only the confirmed old-text ink.
- Restore dividers from source line strips.
- Render new text at the detected median skew angle.
- Keep a trailing `/project code/name` segment together when it fits, including internal spaces.
- Apply scanner effects only to generated text plus a 2 px optical edge.
- Never overwrite the source image.

## 8. Final Gate

Inspect the lossless PNG and local preview at original detail. Deliver files only when the report contains `final_review.passed == true`.

Also require:

- source and crop hashes still match;
- old text has no visible residue or duplicate;
- generated text is complete and clear of borders;
- detected and rendered angles match;
- downstream translation and stamp checks pass;
- dividers are continuous;
- `scanner_effect.protected_line_pixels_changed` is `0`;
- preserved text centers are within 1 px;
- scanner changes outside its reported scope are zero;
- PNG and JPG dimensions match.

If any check cannot be performed, STOP and report the unresolved state. The safe result is no edit, never a guessed edit.

## Testing After Maintenance

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

Run the full suite after every script or Skill change.
