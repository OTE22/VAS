# Production plate OCR

Updated 9 November 2026. This replaces the earlier OCR pilot and comparison configurations.

## One GPU service and one recognizer

The active service is `vas_plate_ocr-plate_ocr-1`, image `vas-paddle-single:20261109`.
PaddleOCR runs on GPU 0 and fails startup when CUDA is unavailable; it does not fall back to CPU.

- Text detection: `PP-OCRv5_mobile_det`.
- One recognition model: `arabic_PP-OCRv5_mobile_rec` for Arabic and Latin characters.
- One raw output: `mode=single_raw`, `reader_count=1`, `raw_text` and `lines`.

There is no separate English recognition pass, EasyOCR fallback, OCR voting or camera-specific pilot.
Stored language-profile fields remain compatible metadata and do not select another reader.

## Processing path

Enabled VMS plate and vehicle pipelines send events to VAS. The receiver calls the private
vehicle worker. Direct plate crops use `/plate`; vehicle crops use `/analyze` to locate plates.
Both call the same authenticated `http://plate_ocr:8091/recognize` endpoint.

The service preserves raw script and digits in the OCR evidence. Operator review and existing
plate-key matching behavior remain separate. OCR text is not proof of an identity or owner.
A single recognizer can still return several text lines from one plate crop.

## Deployment

Canonical source: `docker/plate-ocr/worker.py`. Model checksums are in
`docker/plate-ocr/models-lock.json`. The build copies only the text detector and single reader.

The active worker Compose chain uses `docker/docker-compose.plate-ocr.yml` and the
`VMS/deployment/paddle-single-gpu-20261109/compose.workers.yml` override. The receiver's
existing Compose chain ends with `VMS/deployment/paddle-single-gpu-20261109/compose.receiver.yml`.
`deployment-state.json` in that directory records the exact chains and previous images.
The receiver routing environment uses `PLATE_OCR_URL`; `PADDLE_LPR_*` settings are removed.

`GET /health/ready` reports `engine=paddleocr`, `device=gpu:0`, the recognizer name and
`reader_count=1`. Requests require the existing vehicle-worker token and are bounded by
image size, queue size and a single GPU inference thread.

## Validation and limitations

119 saved inputs completed single-reader GPU inference without errors. Arabic, Latin and
blank controls and the authenticated deployed vehicle-to-OCR path passed. No synthetic
verification request created a database sighting.

Using one shared reader simplifies operation but is not an accuracy improvement: the
Arabic-enabled reader matched 2/4 confirmed LPR examples, versus 3/4 for the previous
specialized English reader. Real Arabic accuracy remains unverified without labeled numbers.
Image quality and capture conditions still affect recognition.

## Removed experiments

OCR comparison runners, obsolete EasyOCR source and the dual-reader pilot were removed.
Their recovery archive is `VMS/deployment/archives/ocr-experiment-code-20261109.tar.gz`.
Saved comparison reports, native images, detections and unrelated tests remain intact.
The standard worker regression checks are development checks and are not installed in the
production OCR image. See the deployment directory's `STATUS.txt` and validation logs.
