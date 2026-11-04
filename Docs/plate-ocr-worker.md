# Isolated PaddleOCR GPU worker

This worker serves the [vehicle investigation workspace](vehicle-workspace.md).
Whole-vehicle events use the separate LPR GPU worker to localize plates first;
direct plate detections use its `/plate` route without repeating localization.
Both paths submit plate crops to this shared OCR worker. Pipeline acceptance and
OCR language are configured per pipeline in VAS. Face processing continues
through the existing VMS webhook and VAS face workflow.

## Selected models

| Stage/profile | Explicit model |
| --- | --- |
| Text regions inside a plate crop | PP-OCRv5_mobile_det |
| Arabic and related scripts | arabic_PP-OCRv5_mobile_rec |
| English letters and numbers | en_PP-OCRv5_mobile_rec |
| Latin-script languages | latin_PP-OCRv5_mobile_rec |

Choose the profile explicitly (`ar`, `en`, `latin`). This service does not
guess a language or select the largest confidence score across unrelated
recognizers. Test the relevant scripts and numeral styles on real plate crops.
The models are general OCR models, not a guarantee of license-plate accuracy.
Recognition scores are model scores, not calibrated probabilities that a plate
number is correct. Mixed Arabic/Latin plates may need separate region-specific
readers and country-format validation during operator review.

The detector locates individual text regions **inside an already cropped
plate**. It does not replace LPR.PT's plate localization. Outputs preserve
each text region, polygon, and recognition score without inventing a combined
plate number or a Known Car match. All results require review during this pilot.

## Fully Arabic plate configuration

Select `ar` in **VAS → Vehicles → Camera & processing → OCR language**, then
**Save pipeline**. This is a per-pipeline setting retained across restarts.
The current Lebanon (`LB`) parser only accepts a Latin prefix plus digits;
Arabic digits are normalized, but Arabic-letter plate formats do not yet produce
an automatic candidate. Raw nonempty OCR is retained for review. Changing the
recognizer does not extend the parser. Keep the actual country configured.

See [operator setup and Arabic validation](dynamic-pipelines-testing.md) for the
exact VMS builder steps, affected pipeline types, parser examples and real-camera
validation requirements. Fully Arabic field accuracy has not been established.

## Isolation and worker management

- Separate Compose project `vas_plate_ocr`; independently managed GPU workers.
- One process, one visible GPU, one inference thread; all models loaded once.
- Queue holds four waiting requests. Full queues return 429 with Retry-After.
- Starts at most four jobs/second; each job uses recognition batch size one.
- Inputs are JPEG/PNG plate crops up to 2 MB, maximum side 1280 and 921600 pixels.
- Detector inference has maximum side 640; no full-resolution camera-frame OCR.
- CPU limit 2 cores, container RAM limit 4 GB, `/dev/shm` 256 MB.
- GPU memory grows as needed. The RAM limit is **not a GPU-memory quota**.
  The RTX 5090 is shared with existing workloads; serialized execution and
  bounded inputs reduce contention but do not guarantee GPU isolation.
- No published ports; private internal Docker network, bearer-authenticated API, read-only filesystem.
- A worker-only bearer secret is mounted; no camera credentials, production storage, database or Redis mounts.
- Official model files are downloaded during image preparation and included in the image.
  Runtime inference is offline. Model hashes are in `models/manifest.json`;
  resolved package versions are in `installed-packages.txt` inside the image.
- Explicit GPU selection and real inference warmups gate startup. CPU fallback
  is not accepted. Health reports failed/stalled inference as unavailable.
- Process crashes restart automatically. Docker marks a stalled/unhealthy
  process unhealthy; it does not automatically restart merely for that status.
  Inspect its logs and restart this worker if recovery is needed.

## Build/start

```bash
python3 docker/plate-ocr/download_runtime.py
python3 docker/plate-ocr/download_cuda.py
python3 docker/plate-ocr/download_models.py --output docker/plate-ocr/wheels/models
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml build
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml up -d
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml ps
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml logs --tail 60
```

`PLATE_OCR_GPU_DEVICE` accepts the GPU index or UUID and defaults to GPU 0.
There is currently one GPU on this host. This standalone Compose file does not
load the production `.env` or modify its GPU-allocation file.

## Test

```bash
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml exec -T plate_ocr \
  python -m unittest -v test_worker
docker compose --env-file /dev/null -f docker/docker-compose.plate-ocr.yml exec -T plate_ocr \
  python smoke_test.py
```

Smoke tests use synthetic English, Latin and Arabic text, not retained camera
photos. They verify inference execution and the expected reading in each profile; their
timings include the intentional rate limiter and are not an accuracy benchmark.
The Arabic fixture is rendered with RAQM shaping for systems whose Pillow build
lacks Arabic shaping support; drawing unshaped Arabic would invalidate the test.

Loopback API: `POST /recognize?profile=ar&camera=IT-DIRECT-CAM-1` with raw JPEG/PNG
bytes. `GET /health/ready` reports GPU, models, queue depth, completed/failed jobs,
and `live_ingestion: false` (this OCR service itself does not ingest camera events). No URLs, filesystem paths or PDFs are accepted.
VAS owns the durable job store, event deduplication, captured timestamps, evidence
storage, and bounded retries. The LPR worker sends `Authorization: Bearer ...`
from the mounted worker secret. Health is unauthenticated only on the private
network; OCR requests require the token. The smoke script reads it from the
mounted file without displaying it.

Stopping this Compose project stops both new GPU workers. Disable the vehicle
pilot first; existing vehicle jobs remain stored and may need retry after a
long outage. This does not stop VAS or VMS.

Before operational reliance, benchmark exact plate readings on labeled day/night
camera samples, language profiles, mixed scripts, and multiline layouts. Measure
face processing and GPU latency under concurrent real traffic. The initial 27 October verification lacked a fresh camera frame; this is a
historical observation, not current feed status. See the [current vehicle guide](vehicle-workspace.md)
for review, readability filters, and confirmed-plate reporting.

## Installation validation — 2026-10-27

- Installed PaddleOCR 3.7.0, PaddleX 3.7.2 and PaddlePaddle GPU 3.3.1 / CUDA 12.9.
- RTX 5090 (compute capability 12.0): actual GPU tensor execution and warmup of
  all four local models succeeded, with runtime network disabled.
- Five worker-control tests passed; `pip check` reported no broken requirements.
- Nine synthetic requests succeeded. English `B 123456`, Latin `AB 123 CD`, and
  Arabic `لبنان ١٢٣٤٥` were read exactly. This is not a field accuracy claim.
- Observed process GPU memory: 654 MiB after inference. Container host-memory
  usage was about 1.3–1.5 GiB during validation, below its 4 GiB limit.
- First reported inference times were approximately 40 ms (English), 11 ms
  (Latin), and 10 ms (Arabic). HTTP median was about 249 ms because requests
  are deliberately limited to four starts per second. These small synthetic
  samples do not establish latency or peak memory under production load.
- Production VAS, VMS, ML worker, PostgreSQL and Redis remained healthy. Only
  the new OCR container was created/recreated for this installation.
- These measurements describe the initial isolated installation. The subsequent authenticated integration and pilot deployment are documented in the vehicle workspace guide; labeled real-camera evaluation remains outstanding.

Official references:
- https://www.paddleocr.ai/main/en/version3.x/module_usage/text_detection.html
- https://www.paddleocr.ai/main/en/version3.x/module_usage/text_recognition.html
- https://www.paddleocr.ai/main/en/version3.x/paddlepaddle_installation.html

## OCR upgrade assessment — 30 October 2026

Status: language-label and bidirectional raw-text display improvements prepared
in source, not deployed. No OCR model was replaced and no service was restarted.
A six-digit numeric parser extension is now prepared in source for the user-provided
`١٢٣٤٥٦` example; see the [pending parser update](dynamic-pipelines-testing.md#six-digit-numeric-format--prepared-not-deployed).
The deployed parser and OCR model remain unchanged.

The official [recognition model list](https://www.paddleocr.ai/latest/en/version3.x/module_usage/text_recognition.html)
lists `arabic_PP-OCRv5_mobile_rec` as an Arabic letter/number recognizer.
`PP-OCRv5_server_rec` lists Chinese, English and Japanese support; it is not an
Arabic replacement merely because it is larger. A server English model is a
candidate for a controlled comparison, not a demonstrated plate-reading upgrade.
The [PaddleOCR-VL family](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/PaddleOCR-VL.html)
is another evaluation candidate, but document OCR performance does not establish
license-plate accuracy or suitability for the existing worker budget.

The saved `/tmp/vas-ocr-benchmark/input/manifest.json` has 50 entries (including
controls), only three operator-reference readings, and no Arabic-letter reference
readings. This cannot establish which model is better for Arabic plates.
Obtain the actual country and representative plate layouts, then labeled camera
crops before selecting a replacement. Keep recognizer output separate from parser
output when measuring exact plate accuracy, wrong readings, no readings, latency
and GPU memory. A higher recognition score is not proof of a correct reading.
No model guarantees exact readings for every crop.

## Combined Arabic + English experiment — 30 October 2026

An isolated, network-disabled GPU container ran the installed recognizers on
47 saved camera crops, three existing controls and six additional synthetic
controls. No live services, pipeline settings or database records changed.
The experiment uses two full OCR calls, including text detection twice; it is
not an optimized shared-detector implementation or production capacity test.

- Arabic OCR read `١٢٣٤٥٦` correctly, but English OCR disagreed. The combined
  decision withheld a suggestion and retained both readings for review.
- Both recognizers read synthetic `G 123444`, `AB 123 CD`, and `AB-1234` correctly.
  Foreign patterns were preserved as unfamiliar text, not discarded as unreadable.
- Neither recognizer reproduced the accented character in `ÅB 12345` correctly.
  Agreement alone does not prove correctness; some foreign scripts need another
  recognizer/profile and representative labeled samples.
- Neither recognizer exactly matched the three available operator references on
  the unchanged camera crops. The other camera crops are unlabeled; no overall
  camera accuracy percentage can be inferred. Combined OCR did not establish a
  field accuracy improvement in this test.
- Across 56 inputs: 46 no-text results, five unfamiliar-format review results,
  two conflicts, and three unconfirmed suggestions. Median sequential-pair time
  was approximately 11.4 ms; many inputs had no detected text. This excludes HTTP
  queueing and does not predict latency under production traffic.

Five decision-policy tests passed, covering equivalent digits, disagreement,
foreign formats, empty output and mandatory review. Reproduce with
`scripts/benchmark_plate_languages.py` in the installed OCR image, supplying the
saved input directory, output directory and candidate parser path. Policy tests:
`python3 tests/test_plate_language_experiment.py`.

Local image report: `/tmp/vas-combined-ocr-benchmark/report.html`.
Raw results and summary are alongside it. The report retains each recognizer's
text and polygons in its JSON evidence; it never rewrites text to fit a known
vehicle. This combined mode remains experimental and is not a selectable live
pipeline option. Rare formats need preserved text plus operator review; script
coverage must be tested separately from plate-format rules.

## Local PaddleOCR-VL-1.5 test — 30 October 2026

Completed offline on the same 47 saved camera crops, three existing controls and
six synthetic controls. Model revision `2a4195faa5e7914c12f2fc601d72c81caf8d2da5`;
Transformers 5.17.0, Torch 2.14.0+cu130, BF16, SDPA, official `OCR:` prompt,
greedy generation capped at 64 new tokens. No custom model code was executed.
The GPU run used a disposable network-disabled container, no production API,
credentials or database mounts, and a per-process allocator cap of 35% GPU memory.

Results: one of three labeled camera crops matched exactly (previous Arabic and
English recognizers: zero). This tiny reference set does not establish general
accuracy. The Arabic-digit control `١٢٣٤٥٦` was transcribed incorrectly as an Arabic
word; the accented foreign control was also incorrect. Three plain Latin-format
synthetic controls were correct. Both blank controls produced nonempty invented
output. Eleven inputs reached the generation limit, with repetitive digit output.
All 47 camera crops produced nonempty output, which must not be interpreted as
successful recognition.

Median per-image time was 103.76 ms; first-control startup/inference took 2290.2 ms.
Peak Torch allocation was 1802.5 MiB and reserved memory 1838 MiB, excluding CUDA
context/other processes. Timings include preprocessing and generation, not model
loading or service queueing. Model load reported rotary/config and processor API
warnings; exact runtime details and weights hash are in the setup record. Results
apply to this Transformers/SDPA configuration, not all possible native backends.

Recommendation: do not deploy this configuration as an automatic plate reader.
Its recovery of one known reading does not offset blank-image fabrication and
Arabic control failure. Keep current production unchanged. A future backend or
model evaluation must repeat blank and Arabic controls before claiming improvement.

Reproduction script: `scripts/benchmark_plate_vlm.py` (local model, input,
baseline and output paths required). Image report:
`/tmp/vas-vlm-benchmark/report.html`; raw results, summary and setup JSON are
alongside it. The PaddleOCR-VL model weights were subsequently removed at the user’s request
(1,930,281,571 bytes removed). Reports remain available. Test dependencies remain
under `/tmp/vas-vlm-test/deps`; no production image or dependency changed.

## Microsoft TrOCR-Small installation — 30 October 2026

Installed separately for testing at `/tmp/vas-trocr-test/model`, revision
`04e994ab854b0089d4929f48c2b4dbe2ce78a340` of `microsoft/trocr-small-printed`.
Model directory occupies approximately 236 MiB; model has 61,596,672 parameters.
Its separate temporary runtime uses Transformers 4.57.6 with SentencePiece;
the earlier Transformers 5.17 tokenizer path was incompatible with this checkpoint.

Offline GPU smoke test completed. Synthetic `G 123444` was read correctly;
`١٢٣٤٥٦` became `IMPECT`, and a blank image returned `1`. This checkpoint is not
validated for Arabic plates and is unsuitable for automatic matching based on
these controls. No live OCR replacement was performed. Results and test script
are `/tmp/vas-trocr-test/smoke-results.json` and `smoke.py`. Peak Torch allocation
was approximately 282 MiB, excluding CUDA context and other GPU processes.

## FastPlateOCR CCT-XS test and TrOCR removal — 30 October 2026

At the user's request, `/tmp/vas-trocr-test/model` and `deps` were removed
(247,203,289 and 231,496,810 bytes respectively). TrOCR smoke results, revision
and script remain for audit. No live model or service was removed.

FastPlateOCR 1.1.0 / ONNX Runtime 1.31.1 was installed only under
`/tmp/vas-fastplate-test/deps`. Downloaded `cct-xs-v2-global-model` is 3,344,292
bytes (3.34 MB / 3.19 MiB), SHA-256
`8031afb5fdc6b4d80462c9d542f1284ebd2cfddf5dbacd62609848d7e2855f44`.
Dependencies occupy about 313 MiB separately. The supplied model configuration
uses RGB 128x64 input, linear resize without preserving aspect ratio, ten output
slots, and alphabet `0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_`. Region predictions
were not used to infer country or filter readings.

Offline CPU test used two threads and the same 56 original images/controls,
without confidence filtering, crop tuning or enhancement. One of three camera
reference readings matched exactly. Arabic digits `١٢٣٤٥٦` became `EYPEETT`;
synthetic `G 123444` became `C123344`. The rare-format controls were also wrong.
Both blank controls returned no text. One existing positive control, `G576062`,
was correct; `B123456` was not. Median measured call time was 1.64 ms on this host;
it is not a full pipeline or GPU performance measurement. Synthetic wide text
controls may differ from the plate crops the model was trained on; default
preprocessing was retained and no alternate resizing was evaluated.

This model is compact and fast, but this test does not support replacing Arabic
OCR or enabling automatic identity matching. Only three camera references exist;
unlabeled outputs cannot establish accuracy. Production remains unchanged.
Image report: `/tmp/vas-fastplate-benchmark/report.html`; JSON results and summary
are alongside it. Reproduction: `scripts/benchmark_fastplate_ocr.py` with local
model/config/input/baseline/output paths, in an offline disposable container.

## EasyOCR Arabic + English comparison — 30 October 2026

EasyOCR 1.7.2 was tested locally with `Reader(['ar','en'], gpu=True)`, the
`arabic_g1` recognizer and CRAFT text detector. Official downloaded model hashes
were verified. Combined model files total 298,553,044 bytes (approximately 299 MB).
Dependencies and models are isolated under `/tmp/vas-easyocr-test/`.

The network-disabled GPU test used the same 47 original camera crops, three
existing controls and six synthetic controls (the identical saved PNGs). Default
text detection/greedy decoding, no character allowlist, no paragraph joining,
no manual rotations/padding, one-image batches and two Torch CPU threads were used.
Raw line text, boxes and confidence are retained; no reading was auto-confirmed.

- Arabic `١٢٣٤٥٦` was read correctly. Both blank controls returned no text.
- Latin letters were confused with digits: `G 123444` → `6 123444`,
  `B123456` control → `8 123456`, `AB 123 CD` → `4B 123 CD`.
- Rare controls also failed: `AB-1234` → `48-1234`; `ÅB 12345` → `A8 12345`.
- None of the three labeled camera crops matched exactly. Other camera crops
  lack labels, so an overall accuracy percentage cannot be established.
- Median time across all inputs was 1.56 ms, strongly affected by many crops
  with no detected text. This is not a recognition-only throughput measurement
  or production load test. Peak Torch allocation was approximately 494 MiB,
  excluding CUDA context/other processes. Startup/model download is excluded.

Recommendation: keep PaddleOCR as the live baseline. Default EasyOCR ar+en did
not demonstrate an accuracy improvement and is not being deployed. Tuned text
localization or an English-only recognizer would be a separate experiment.
Report: `/tmp/vas-easyocr-benchmark/report.html`; JSON summary/results alongside.
Reproduction script: `scripts/benchmark_easyocr_plates.py`. No live pipelines,
production dependencies or database records were changed.

## Current production: EasyOCR, 30 October 2026

EasyOCR Arabic + English and parser v3 are now deployed. This supersedes the earlier
Paddle-only production status and test-only EasyOCR notes above. See
[deployment details, supported correction rules and rollback](../testing/easyocr-deployment/DEPLOYMENT.md).
All old language setting values now invoke the same Arabic/English reader; other
scripts are not guaranteed. Raw OCR remains available; correction suggestions need
manual selection and confirmation. The 56-image release replay passed operational
checks but recovered none of the three labeled camera readings correctly.
