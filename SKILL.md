---
name: editing-table-image-text
description: Use when replacing text inside scanned table, invoice, receipt, purchase-order, voucher, or document images while expanding a row and preserving all non-target image pixels.
---

# Editing Table Image Text

## Overview

Edit scanned table text deterministically. Generate only the requested replacement text, then locally match its ink to the surrounding scanner texture; preserve titles, neighboring values, table lines, and lower document content from source pixels.

## Environment Preflight

Run this before inspecting or editing the source image:

```bash
python3 scripts/check_requirements.py --json
```

- Stop when `ready` is `false`; explain each reported problem before continuing.
- If Pillow is missing, ask for approval before installing it. Prefer a virtual environment, then run `python3 -m pip install -r requirements.txt` only after approval.
- If Python is missing or unsupported, provide installation guidance instead of installing it silently.
- Never bundle, download, or redistribute `SIMSUN.TTC`. Ask the user for a legally obtained font path when SimSun is unavailable.
- A reported Song-style fallback may have different metrics. Use it only after the user confirms that difference is acceptable, then verify it with `python3 scripts/check_requirements.py --font /absolute/path/font.ttc --json`.
- Copy the successful `font.path` value into `target.font_path` in the edit configuration.

## Workflow

1. Complete the environment preflight and resolve every reported requirement with the consent rules above.
2. Inspect the source with `view_image` at original detail. Locate the row interior, old lower border, target cell, other content cells, and vertical dividers.
3. Measure the source font from glyph height and a known line width. Prefer the verified SimSun file when the user requests 宋体.
4. Set the new row height from the replacement line count. Keep the original canvas size only when the bottom band is blank; otherwise use `canvas_mode: "extend"`.
5. Create a JSON config from `scripts/example-config.json`. Coordinates use Pillow boxes: `[left, top, right_exclusive, bottom_exclusive]`. Supply complete `target.text`; let the script wrap it to the target cell width.
6. Run:

   ```bash
   python3 scripts/edit_table_row.py --config /absolute/path/config.json
   ```

   Use the bundled workspace Python when system Python lacks Pillow.
7. Apply the scanner effect only to generated text ink and its 2 px optical edge scope. Never apply it to the whole image or whole cell.
8. Inspect the generated preview at 2x or original detail. Check text weight, line wrapping, scan integration, borders, screenshot seams, and visual centering.
9. Treat PNG as the lossless master. Deliver the high-quality JPG for convenience and keep the original untouched.

## Required Constraints

- Set replacement color to `#000000`.
- Use `font_size: 24`, `line_advance: 24`, and `weight_offset_px: 0.5` unless the source measurement requires a different value.
- Render fractional weight at 4x resolution and downsample with LANCZOS; avoid a full 1 px outline because it closes glyph counters.
- Supply complete `target.text`. Derive wrapping width from `target.box`, `text_x`, and a 4 px right safety inset. Verify `"".join(rendered_lines)` equals the requested text exactly.
- Keep a trailing `/project-code/name` segment intact when it fits within the cell width; split it only when the segment itself is too wide.
- Put every non-target content cell in `preserve_boxes`. The script extracts original ink pixels, removes screenshot white, and centers the actual ink bounds vertically.
- Exclude horizontal and vertical borders from `preserve_boxes`.
- Put a 4-6 px source strip around every divider in `line_strips`; the script extends those original pixels instead of drawing synthetic lines.
- Never regenerate, OCR-retype, sharpen, denoise, or inpaint non-target content.
- Enable `scanner_effect` with the approved defaults: blur `0.25`, ink opacity `0.95`, low-frequency variation `0.018`, vertical banding `0.006`, horizontal variation `0.004`, fine grain `0.004`, and dropout probability `0.0012`.
- Restrict scanner processing to the reported generated-text bounding box plus `edge_padding_px: 2`. Require `changed_pixels_outside_scope: 0`.
- Never overwrite the source unless the user explicitly requests it.

## Verification

Verify all of the following before reporting completion:

- Pixels above the row are unchanged in PNG.
- Content below the row is an exact `(0, expand_by)` translation.
- Preserved title ink centers are within 1 px of the expanded row center.
- Dividers are continuous across the expanded row.
- Replacement core pixels include RGB `(0, 0, 0)` and do not touch cell borders.
- Scanner-effect scope contains the generated text only; all pixels outside that scope remain unchanged.
- Scannerized ink mean and core/edge percentages are recorded in the validation report.
- JPG and PNG dimensions match the selected canvas mode.

Run the bundled regression test after changing the script:

```bash
python3 tests/test_edit_table_row.py
```

## Common Mistakes

- **Text looks too heavy:** keep fractional horizontal `weight_offset_px: 0.5`; never substitute a full outline.
- **Wrapping ignores the cell:** omit manual `lines` and stale `max_text_width`; let the script derive width from `target.box`.
- **White screenshot seams:** paste only source pixels below `background_threshold`, never the whole crop rectangle.
- **Title still looks low:** center its detected ink bounds, not the screenshot box.
- **Bottom content is cropped:** switch from `preserve` to `extend` canvas mode.
- **Table line looks artificial:** widen and reposition its source `line_strips` sample.
- **Scan effect changes other content:** stop; constrain it to `scanner_effect.effect_scope` derived from the generated text bbox.
- **Generated text still looks too digital:** compare report ink metrics to neighboring scanned text before increasing noise globally.
