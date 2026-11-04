# Dynamic VMS → VAS pipeline workflow

Status: **deployed, 30 October 2026; direct-plate live validation pending**.
Both VMS nodes passed deployment health checks. The operator handles camera
pipeline restarts. Backups and rollback image tags are retained. See
[deployment record](../testing/dynamic-pipelines/DEPLOYMENT.md).
VMS sources are packaged under `testing/dynamic-pipelines`; the original VMS
working tree has not been updated, so future builds must incorporate that bundle.

## Operator configuration

In the VMS builder, select **Processing purpose**: existing behavior,
people/faces, vehicles, direct plates, or mixed. Enter mappings as one
`model label=detection type` per line. For the current LPR model use
`License_Plate=license_plate`. Allowed canonical types are person, face, car,
truck, bus, motorcycle, vehicle (subtype unspecified), and license_plate.
Unmapped model labels are not published. The mapping format is checked in the
builder and server. Actual model labels are verified after model loading and
before pipeline startup. Engines that do not expose labels cannot use an explicit
purpose yet. Old pipelines retain their existing behavior by default.

A compatible model still needs to be selected; changing the purpose does not
change a model's capabilities. The Check mappings button validates configuration,
not network delivery. There is no live webhook-test button in this build.

In VAS **Vehicles → Camera & processing**, each registered camera has its own
acceptance switch, event types (vehicles / plates / both), OCR language and country.
An authenticated event from a new camera registers its ID and display name with
acceptance disabled. Enable that camera before sending evidence for ingestion;
events received while disabled are not retained. Camera names never select the
processing path. Renaming a display label does not change the stable pipeline ID
or the deduplication key. Existing admin-set names are not overwritten by events.

## Which pipelines need configuration?

Configure each pipeline once when enabling vehicle or plate processing. Saved
settings persist across normal restarts. Existing face/person pipelines can keep
their current settings; do not apply a plate-only mapping to them.

| Pipeline use | VMS processing purpose | VAS acceptance |
| --- | --- | --- |
| Existing face/person capture | Keep existing behavior | Existing face workflow |
| Model detects whole vehicles | Vehicles → find and read plates in VAS | Vehicles |
| LPR model detects plate boxes | Direct plate detections → read in VAS | Direct plate detections → OCR |
| Deliberately combined model | People, vehicles and plates; map each supported class | Vehicles and direct plates when both are sent |

Mappings must match the selected model's labels. For example, `car=car` applies
only if the model exposes `car`. The current uploaded LPR model exposes
`License_Plate`; its mapping is `License_Plate=license_plate`. A purpose selection
cannot add face or vehicle detection capabilities to a plate-only model.

## Exact steps for the current LPR pipeline

1. In the VMS dashboard, stop `lpr` before editing its processing settings.
2. Open **Pipeline Builder** (`/pipeline-builder`), find `lpr`, and click **Edit**.
3. Between **Frame Source** and **Model Selection**, find **Processing purpose**.
4. Select **Direct plate detections → read in VAS**.
5. In **Model class mappings**, enter `License_Plate=license_plate` on one line.
6. Keep the uploaded LPR model and authenticated VAS webhook destination selected.
7. Click **Check mappings**, then **Update Pipeline**.
8. Return to the dashboard and start `lpr`.
9. Once an authenticated plate event registers the pipeline in VAS, open
   **Vehicles → Camera & processing**. Enable **Accept events**, select
   **Direct plate detections → OCR**, set the OCR language and actual country,
   and click **Save pipeline**. For Arabic plates select `ar`.
10. Check a new sighting after enablement: capture time, scene, plate crop,
    processing state and reading. Discovery events received while disabled are
    not retained; check a subsequent event rather than expecting a backfill.

If controls are missing, reload the page and verify that the VMS node uses the
new deployment image. **Check mappings** does not test webhook connectivity.

## Fully Arabic plates: OCR support and current parser limitation

The deployed worker includes `arabic_PP-OCRv5_mobile_rec`. Set **OCR language**
to `ar` separately for each relevant VAS pipeline. This selects the recognizer;
it does not change plate detection, the country parser or confirm a reading.

The current `LB` parser accepts only one Latin letter followed by 3–7 digits.
It normalizes Arabic decimal digits: `B١٢٣٤٥٦` can become `B123456`, but
`ب ١٢٣٤٥٦` has no supported candidate. Fully Arabic text may therefore be
recognized by OCR while the automatic plate field remains empty. Nonempty
unsupported text stays **Needs review**, with raw OCR retained in sighting
metadata. Empty OCR is marked unreadable. Selecting `ar` alone does not remove
this limitation. Keep the actual country; do not change it to bypass parsing.

Arabic plate-format extraction still needs implementation and validation against
representative plates. Before claiming reliable readings, build a manually
transcribed set of real camera crops covering the actual scripts, numeral styles,
line layouts, daylight/nighttime and image quality. Compare raw OCR separately
from the final extracted plate; record exact full-plate matches, wrong readings
and no-reading cases. Keep a separate validation set when adjusting rules.
Synthetic Arabic controls establish that the model runs, not field accuracy.
Operator confirmation remains required; confidence alone is not proof of correctness.

## Diagnostic snapshot — 30 October 2026

At the post-deployment check, `lpr` was running with no explicit `processing`
configuration. The legacy publish allowlist excluded plate detections; checked
logs contained no LPR webhook deliveries, and VAS had no registered/enabled LPR
entry. IT-DIRECT-CAM-1 vehicle events were being processed successfully. This was
a configuration finding, not an OCR outage. It is a historical snapshot; verify
new delivery after applying the steps above. No settings were changed during
that diagnostic check.

## Wire and evidence contract

VMS uses the existing authenticated webhook. New events include schema version 1,
a stable pipeline ID, display name, event ID, capture timestamp, original image,
and predictions with canonical class, original source class, confidence, track ID
when available, and pixel-space xyxy bounding boxes. Retry jobs reuse the event ID.
The VAS endpoint path remains authoritative for pipeline routing.

Vehicle events follow the existing LPR → OCR path. Direct plate events preserve
the scene and detected crop and call the new worker `/plate` endpoint directly.
That endpoint calls PaddleOCR without rerunning plate detection and returns no
vehicle appearance descriptor. A plate-only sighting is explicitly labeled;
vehicle make, model, color or ownership are not inferred from it. The source
detection and raw OCR remain attached to the sighting. Operator confirmation
remains required for confirmed reports. The existing bounded retries, leases,
unique event/detection constraint and image retention also apply to direct plates.
When global processing is disabled, direct plate events return a retryable 503.
A configured pipeline rejects the wrong event type with 422.

The conservative OCR parser is included in the deployed VAS image. Unsupported
nonempty text remains Needs review. Padding and multi-frame voting are **not**
enabled by this build.

## Packaging and deployment

The new VAS migration is `a030b001plate`, after `a027b001cars`. It adds per-pipeline
processing purpose, defaulting existing settings to vehicles. The rollout coordinates the API migration, worker `/plate` support and frontend assets.
Do not enable new plate pipelines before all components are updated.

The VMS dependency changes pin OmegaConf 2.3.0 and ANTLR runtime 4.9.3. These fix
the observed LPR checkpoint-loading failure. Both VMS nodes receive these dependencies and the dynamic builder/runtime code.
The LPR pipeline still needs its purpose and class mapping configured before restart.

## Validation

- Disposable PostgreSQL workflow tests: schema, admin/CSRF checks, dynamic modes,
  disabled discovery, concurrent deduplication, image retention, OCR-only routing,
  renamed cameras, confirmed-only exports, and worker failure/retry behavior.
  These mock the worker response to test database/API behavior deterministically.
- VMS contract, persistence, authorization, existing webhook delivery and builder
  serialization tests run in isolated containers against the modified checkout.
- Real LPR model load and GPU inference passed in the isolated VMS dependency image.
- Worker endpoint checks cover auth, invalid input, no redundant plate detector or
  vehicle descriptor, busy responses and recoverable OCR outage.
- A separate real PaddleOCR control test uses two known text images and a blank.
  These are functional controls, not a real-camera recognition accuracy estimate.

Live camera delivery, operational capacity with additional pipelines, and field
accuracy still need a staged pilot after manual camera restart. No claim is made
that class mapping or dependency installation improves blurry source images.

Final results (30 October 2026): **120 VMS Python tests**, **28 builder JavaScript
tests**, and **16 parser/policy tests** passed. The disposable VAS integration
suite passed, including the actual authenticated webhook endpoint: missing keys
rejected, direct plates routed, global disable returned 503, and person events
continued to the face handler. Both real OCR controls matched (`G576062`,
`B123456`); the blank produced no text. No vehicle descriptors were generated for
those plate crops. These tests do not establish field recognition accuracy.

A complete VMS test image is available locally as `vms-dynamic-pipeline:test`.
It contains the changed builder/runtime code and pinned dependencies. The source
archive and manifest record the exact changed files and original hashes; the
review diff is normalized for readability. The VMS working tree was not modified.

### Six-digit numeric format — prepared, not deployed

The user supplied the Lebanese Armed Forces example `١٢٣٤٥٦` (`123456`).
Parser version 2 now also accepts a complete six-digit numeric OCR line for `LB`,
normalizing Arabic-Indic/extended Arabic-Indic digits for searching and preserving
the original OCR text. Leading zeros are retained. This is a candidate rule for
the supplied format, not a comprehensive military plate specification or proof
of affiliation. Other numeric lengths and Arabic-letter formats are not added.

Separate numeric lines are not concatenated, date/time punctuation is rejected,
and adjacent Latin-prefix/number lines still produce a single prefixed candidate.
Conflicting candidates remain unresolved. Suggestions remain pending; confirmed,
rejected and unreadable operator decisions are never overwritten. No model was
changed, no historical sightings reprocessed, and no services restarted.

Validation: all 20 parser/policy tests pass. This verifies text parsing only;
the supplied image has not been OCR-benchmarked and image-reading accuracy is
not established. The production parser remains version 1 until deployment.
