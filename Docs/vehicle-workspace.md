# Vehicle investigation workspace

Updated **30 October 2026** against the deployed vehicle UI and API.

Open **Management → Vehicles / Known Cars**, or `/admin/vehicles` as an administrator.
The admin privileges endpoint explicitly includes this Management link; the navbar uses a versioned script and refreshed session menu cache so a page reload picks up menu updates.

## Find sightings

Open **Sightings**. Select a camera and **Plate readability**, then press **Search**.
These filters combine; for example, choose IT-DIRECT-CAM-1 and **Unreadable — no plate text**.

| Filter | Meaning |
| --- | --- |
| License plate | Full or partial normalized plate text |
| Camera | Sightings from the selected camera |
| Readable — plate text available | Non-empty plate text is stored; this can be unconfirmed OCR |
| Unreadable — no plate text | No non-empty plate text is stored; queued or failed processing can also appear |
| Review status | Operator review state, independent of whether OCR produced text |
| Processing | Queued, processing, needs retry, or complete |
| Vehicle type | Car, truck, bus, motorcycle, unspecified vehicle, or plate sighting |
| From / To | Inclusive capture-time interval, entered in the browser's local timezone |

Open **Date range & more filters** for the time interval, review status, vehicle type,
and processing state. Use the last-24-hours, last-7-days, or all-dates shortcuts.
Applied filters appear as removable chips; **Reset** clears the search.
To find completed attempts without a reading, combine **Unreadable** with
**Processing → Complete**. Readability is not an automatic sharpness or correctness rating.

Summary counts reflect the current filters. Switch between grid and list layouts;
the browser remembers the layout preference. Sightings and their images remain
available when a plate cannot be read.

## Review sightings

Open a card or select **Review this page** to begin with the first loaded sighting.
Switch between **Vehicle**, **Plate**, and **Full scene**; Plate is disabled when no
stored plate crop exists. Image dimensions describe the stored image. Click the
image to open it separately without closing the review.

Correct the plate text and country, compare any Known Car reference, and select:

- **Confirm plate & next:** save the operator-verified reading and advance.
- **Plate unreadable & next:** mark unreadable, clear plate text and the Known Car association, and advance.
- **Not the same car:** reject the selected/current association and advance. This is not a plate confirmation.

Navigation and the confirm/unreadable actions remain visible at the bottom while
the review body scrolls. The modal stays open after decisions, including at the
end of the loaded results. **Finish review** closes it. Previous/next controls,
arrow keys outside input fields, and **Browse sightings in this view** navigate
within the loaded page or image-search candidates. Decisions are audited; stale
record versions are rejected. Failed processing exposes a retry action.

## Known Cars and photo search

**Known Cars** stores reference name, plate, country, make, model, color, year,
notes, and a reference photo. References can be archived. Add person associations
only with a reviewed relationship and supporting evidence; proximity does not
automatically establish a driver or owner.

**Search by image** applies the current search filters and returns plate-text
matches separately from possible visual matches, including unreadable sightings
when the filters allow them. These are review candidates. The appearance
descriptor is a generic YOLO feature vector, not a validated vehicle
re-identification model or a probability of identity.

## Export confirmed plates to Excel

1. Select **Export** to open the report options.
2. Choose camera, plate text, From/To, and vehicle type. These start from the
   corresponding browser filters but can be changed independently.
3. Choose the report timezone: the browser's local timezone or UTC. From/To inputs
   always use browser-local time; the timezone selector controls exported timestamps.
4. Keep **Require a stored plate close-up** checked unless a confirmed reading
   without a separate plate crop is intentionally needed.
5. Select columns, then **Download Excel**.

The default column order is **Camera → Capture time → License plate**.
Optional columns are Country, Vehicle type, and Known Car (reference name).
Camera uses its location name, falling back to its pipeline identifier if unnamed.
Reports do not include internal sighting IDs, OCR scores, processing fields,
reference specifications, image URLs, or embedded photos.

The server always requires an **operator-confirmed** sighting with non-empty plate
text. The close-up requirement is enabled by default and can be disabled in the
report options; the confirmation requirement cannot. A stored crop is not an
automatic image-quality guarantee.

Browser readability, review, and processing filters are replaced by this report
eligibility rule. Ordinary exports cover all matching pages. Image-search exports
are restricted to the returned candidate IDs and are further narrowed by the
report filters and confirmed-plate rule.

The **Confirmed plates** sheet contains one row per sighting, ordered by capture
time, with an Excel filter row and frozen headings. Timestamps include the selected
timezone's UTC offset. **Report criteria** records effective eligibility, columns,
timezone, and supplied filters. Values are stored as text, never Excel formulas.
The filename is `confirmed-vehicle-plates.xlsx`.

No matching eligible rows produces an explanatory message, not an empty download.
More than 10,000 rows requires narrower filters. The export modal remains open so
options can be adjusted.

### API reference

- `GET /api/vehicles/sightings` and `POST /api/vehicles/search/image` accept
  `readability=readable|unreadable` together with `pipeline_id` and existing filters.
- `GET /api/vehicles/export.xlsx` accepts those query filters and additionally
  repeated `columns` parameters, `report_timezone` (valid IANA timezone; API default
  UTC), and `require_plate_crop` (default true).
- Allowed columns: `camera`, `captured_at`, `plate`, `country`, `vehicle_type`,
  `known_car`. Omission selects the default three columns; unknown or duplicate
  columns are rejected.
- API callers' filters intersect with mandatory confirmed/non-empty-plate
  eligibility. For example, requesting `readability=unreadable` produces no
  eligible report rows. The UI deliberately omits conflicting browser filters.
- From/To API timestamps must include a timezone. Admin authorization is required.

## Pilot pipeline

```text
IT-DIRECT-CAM-1 → existing VMS YOLOv8n / tracked event publisher
  ├─ person → existing VAS face workflow
  └─ car / truck / bus / motorcycle → same authenticated webhook
       → durable vehicle row + scene and vehicle images
       → shared GPU vehicle worker: uploaded LPR.pt + appearance descriptor
       → shared PaddleOCR GPU worker: en / ar / latin
       → stored plate crops + raw text / scores → operator review
```

Any registered pipeline can be explicitly enabled in **Camera & processing**. Newly discovered pipelines start disabled. Select accepted event types (vehicles, plates, or both), OCR language and country per pipeline. The original pilot uses English OCR and country `LB`; select Arabic or Latin when appropriate. Profiles are explicit, not automatic language detection. Multiline/mixed-script plate interpretation requires operator review.

VMS keeps its existing multiclass camera model and webhook, including original frame imagery. Its uploaded LPR artifact is copied into the private vehicle worker, with its hash recorded in `docker/vehicle-vision/models-manifest.json`. This permits face and vehicle processing from the same camera without replacing its face/person pipeline. No VMS camera configuration change is required.

The five additive tables are `known_vehicles`, `vehicle_pipelines`, `vehicle_sightings`, `vehicle_person_links`, and `vehicle_audit`; current migration head is `a030b001plate` (adds the per-pipeline processing purpose). Existing face tables are unchanged. Person links preserve a name/ID snapshot if the corresponding identity is later deleted. Images are stored as separately named JPEGs under the existing backed-up storage volume's `vehicles/` directory. Scene images preserve the captured visual content; they are JPEG re-encodes, not byte-for-byte source archives. OCR failure does not delete a sighting or its images.

Vehicle events require a stable event ID and are committed before HTTP acceptance. Retries deduplicate by pipeline/event/detection. Processing uses database leases, five attempts, and bounded retry delays; failed items expose a retry action. GPU inference runs outside the face queue. A worker outage preserves evidence and pending/failed jobs.

## Runtime and deployment

The API joins the private, internal `vas_vehicle_processing` network. Neither GPU worker publishes a host port. Both require a bearer secret from `secrets/vehicle_worker_token`; never put that value in source control or logs. The API alone accesses the vehicle database/storage; workers receive images, not camera URLs or database credentials.

Worker services are in `docker/docker-compose.plate-ocr.yml`, project `vas_plate_ocr`. Each has 2 CPU / 4 GiB host-RAM limits, one GPU execution at a time, read-only roots, and 256 MiB shared memory. These are not VRAM quotas. See [OCR worker details](plate-ocr-worker.md).

Production uses the existing production/GPU/allocation files plus `docker/docker-compose.vehicles.yml`. `VEHICLE_PILOT_ENABLED=1` in the protected production environment tells `deploy.sh` to retain this overlay during later deployments. `MIGRATIONS_EXPECTED_HEAD` must match the deployed migration head. Worker deployment remains a separate Compose project and must be started first.

The current deployment image is `vas-vehicles:dynamic-20261030`. Retain the dynamic deployment overlays described in `testing/dynamic-pipelines/DEPLOYMENT.md` on subsequent deployments; the base Compose files still contain older image defaults. Record the image digest when deploying. A fresh build uses the ordinary GPU Dockerfile with the current sources. The pre-change API image is tagged `face_detector_prod-face_recognition:before-vehicles-20261027`. A database dump and original production environment were saved privately in `backups/vehicles-20261027/` before migration. Do not downgrade/drop the new tables to disable the feature: that would remove retained vehicle evidence. Disable the pilot in the dashboard instead. Existing queued jobs may finish; the face workflow remains active.

## Validation — 30 October 2026

- Disposable PostgreSQL/pgvector integration tests passed for confirmed-only exports, default/selected columns, camera names, crop requirements, invalid column/timezone rejection, and combined camera/readability filters. OCR text alone, rejected associations, and unreadable sightings were excluded from reports. Existing vehicle workflow tests also passed.
- Browser checks passed for export defaults, column validation, camera selection, grid/list layouts, date shortcuts, filter removal, persistent review actions, and consecutive decisions without closing the modal. No JavaScript errors or horizontal overflow were observed in the tested desktop/narrow layouts.
- Live authenticated checks verified the page, vehicle endpoints, camera/readability filtering, and the no-eligible-rows export response. At verification there were no eligible confirmed plates; this is a dated observation, not a permanent system state.
- Readiness reported 34 background services with none degraded or stale. Only the VAS web/API container was restarted for these updates; no schema migration or OCR/camera setting change was required.

## Initial rollout record — 27 October 2026

The following measurements describe the initial rollout, not current workload or health.

- Actual migration and API integration tests passed against a disposable PostgreSQL/pgvector database: authorization, CSRF, normalized duplicate plates, photo upload, reviewed person links, edit conflicts, concurrent webhook deduplication, image retrieval, time filters, search including unreadable plates, review/rejection, XLSX, worker retry and expired leases.
- Five OCR control/authentication tests passed. Nine authenticated synthetic GPU requests read English, Arabic, and Latin examples exactly. Earlier burst tests verified queue rejection and recovery.
- A full synthetic event passed durable ingestion → LPR.pt GPU → PaddleOCR GPU → stored crop/text/256D descriptor; `B123456` was read and left awaiting operator review, with no automatic Known Car link.
- Firefox desktop/mobile tests passed: images load, two consecutive review decisions retain the modal, no horizontal overflow, and no JavaScript errors. Rapid navigation is guarded against stale responses.
- Live authenticated dashboard, Known Cars, sightings, and pipeline endpoints returned 200; anonymous vehicle access was denied. VAS readiness reported 34 background services with no degraded/stale services after the first rollout. Final readiness after the UI update again reported 34 services, with none degraded or stale.
- Observed final GPU usage was 5,388 MiB of 32,607 MiB across the host. Each new worker used about 1.4 GiB host RAM. This idle/light-test snapshot is not a sustained traffic benchmark.
- The VAS API and ML worker were restarted for the release. VMS, PostgreSQL, and Redis were not stopped or disabled. Temporary model-inspection dependency changes inside VMS were removed.

**Field accuracy:** initial rollout tests were synthetic. Later inspection of retained
camera crops found small or blurred plates; replacing the OCR version does not
establish that missing capture detail can be recovered. Labeled day/night camera
evaluation and sustained face/vehicle load testing remain necessary to measure
operational accuracy and capacity. The initial rollout's stale-preview warning
is no longer a statement of current camera status.

Test entry points: `tests/vehicle_workflow_integration.py` (disposable `vehicle_tests` only), `tests/vehicle_gpu_smoke.py` (opt-in real private GPU workers, disposable DB and DejaVu font), and `docker/plate-ocr/test_worker.py` / `smoke_test.py`. Never point the test database setup at production.

### OCR candidate parser (30 October deployment)

`backend/vehicles/plate_parser.py` adds conservative candidate extraction for
country `LB`: one Latin letter followed by 3–7 digits, based on observed samples.
This is not comprehensive Lebanese plate validation. It normalizes case,
Arabic decimal digits, whitespace and hyphens; it can join adjacent prefix and
number lines. It does not guess ambiguous characters such as O/0. Conflicting
candidates and unsupported formats leave the automatic plate field empty and
keep the sighting in Needs review; only empty OCR marks it unreadable. Raw OCR lines and original crops remain
available for manual review. Other countries retain the previous text handling.
Operator-reviewed plate fields are not overwritten. A matching format never
confirms a plate or establishes recognition accuracy. Padding is not enabled by
this change.

Validation: `python3 tests/test_vehicle_plate_parser.py` covers extraction and
pending-state updates. Offline replay on 553 saved OCR outputs produced 46
format-matching candidates and 507 without a supported candidate. These include
repeated preprocessing variants and controls, not 553 independent vehicles;
some accepted readings are incorrect. No live database migration, historical
reprocessing, model change or deployment was performed for this validation.

Combined policy replay: `scripts/benchmark_plate_policy.py` evaluates original
OCR first, then pad16 only if no supported candidate exists. On 47 saved camera
crops it returned four candidates (original-only parsing: zero); one of three
operator-reference crops matched exactly. Both positive controls stayed readable
and the blank control stayed empty. Another 52 detector crops produced eight
candidates versus three original-only. These are candidate counts, not accuracy.
A wrong original reading that matches the pattern prevents fallback; a regression
test documents this limitation. This policy has not been integrated into the live
OCR worker. No multi-frame tracking or new camera captures were tested.

### Arabic plates and pipeline setup

For Arabic plates, select **OCR language → ar** per enabled pipeline under
**Camera & processing**, then save. Existing face/person pipelines do not need
plate configuration. Vehicle and plate settings are saved once and persist across
normal restarts. The `LB` parser currently requires a Latin prefix plus digits:
Arabic digits are normalized, but Arabic-letter readings remain raw OCR for
review without an automatic plate suggestion. Arabic format support and labeled
real-camera validation are still required; OCR confidence is not confirmation.

For exact **Pipeline Builder → Edit → Processing purpose** steps and the current
LPR mapping, see [dynamic pipeline operator instructions](dynamic-pipelines-testing.md).

### Dynamic pipeline workflow

The 30 October rollout removes the single-camera restriction in favor of explicit
per-pipeline enablement. Direct plate events use the worker `/plate` OCR route
without redundant detection or a vehicle appearance descriptor. See
[dynamic-pipelines-testing.md](dynamic-pipelines-testing.md) for configuration,
test results and limitations. Padding remains offline-only. Live-camera validation
requires the operator to configure and restart the pipelines after deployment.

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
