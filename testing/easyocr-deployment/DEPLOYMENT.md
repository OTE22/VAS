# EasyOCR release — 30 October 2026

Production OCR now uses `vas-easyocr:20261030`; VAS API/UI uses
`vas-vehicles:easyocr-20261030`. VMS, vehicle-vision, ML worker, database and Redis
were not restarted. No migration, historical reprocessing or pipeline configuration
change was performed. The previous images remain available for rollback.

EasyOCR 1.7.2 runs CRAFT + arabic_g1 with `['ar', 'en']` together on GPU.
Existing en/ar/latin settings are compatibility aliases for the same bilingual
reader; latin no longer selects a separate multilingual Paddle model. Rare scripts,
accents and unfamiliar plates require image review. No universal-language claim.
The worker keeps authentication, one inference consumer, queue size 4, input
limits and 4 GB container limit. Model downloads are disabled at runtime and
weight SHA256 hashes checked at startup.

Parser v3 retains raw lines, normalizes decimal digits, extracts single Latin
prefix plus 3–7 digits and six-digit numeric candidates, and provides separate
review-only correction choices. Prefix hypotheses: 0→O, 1→I/L, 2→Z, 5→S, 6→G,
8→B. Digit-position hypotheses: O/Q/D→0, I/L→1, Z→2, S→5, G→6, B→8.
Numeric prefix hypotheses require a separated prefix and six following slots;
six-digit numeric plates take precedence. At most two substitutions and eight
choices are offered. This is a bounded heuristic, not exhaustive plate validation.
Corrections do not populate the stored plate automatically. The operator can
select a suggestion in the modal and then confirm after comparing the image.
Unknown formats remain in raw OCR for manual review. Existing operator decisions
are preserved.

Validation: 21 parser tests, 5 OCR HTTP/queue tests, browser suggestion interaction
(no implicit confirmation, raw text retained, modal remains open), 56-image GPU
HTTP replay. Production vehicle→OCR smoke covered Arabic digits, English prefix,
blank image and anonymous-request rejection. Replay artifacts:
`/tmp/vas-easyocr-production-report/report.html` and `results.json`.
Only three camera references exist; none was recovered correctly. Synthetic
correction success does not establish field accuracy or sustained throughput.

Append `compose.worker.yml` after the previous worker overlays and
`compose.vas.yml` after previous VAS overlays. Base images remain pinned to the
older release; omitting these overlays reverts the OCR/API. Deploy only intended
services with `up -d --no-deps --no-build`. The helper preserves the current API
environment through a private temporary overlay; prepare it again for future
rollouts, never commit credentials. No temporary credentials are kept after rollout.

Rebuild context was `/tmp/vas-easyocr-release` using the checked-in
`docker/easyocr/Dockerfile`, worker, tested local dependencies and verified model
bundle. Installed package inventory and model manifest are adjacent to this record.
The API incremental Dockerfile copies only parser, route and vehicle UI files.

Rollback: restore OCR image `vas-plate-ocr:20261027` and API image
`vas-vehicles:dynamic-20261030` using explicit last overlays and targeted service
recreation. No database rollback is required. Do not restore database backups over
new evidence.
