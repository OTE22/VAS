# Deployment record — 30 October 2026

Deployment completed. VAS readiness reported all required dependencies healthy,
34 background services with none degraded/stale; both VMS nodes, ML worker,
vehicle worker and unchanged PaddleOCR worker passed health checks.
The operator explicitly elected to restart camera pipelines manually.
Live-camera delivery, field accuracy and sustained load remain unverified.

## Deployed components

- VAS API/frontend and ML worker: `vas-vehicles:dynamic-20261030`.
- Vehicle worker: `vas-vehicle-vision:dynamic-20261030`, authenticated `/plate` route.
- Both VMS nodes: `armyeye-vms:dynamic-20261030`.
- Database revision verified: `a030b001plate`; processing-purpose column present.
- OmegaConf 2.3.0 / ANTLR runtime 4.9.3 verified on both running VMS nodes.
- Updated builder present on both nodes; VAS serves dynamic settings JavaScript
  with HTML asset version `dynamic-20261030`.
- Existing OCR service, databases, Redis and proxy were not restarted.

Order completed: vehicle worker → migration → VAS API and ML worker → second VMS
node (health verified) → primary VMS node (health verified). Existing pipeline
configurations were retained; no new camera was automatically enabled.

## Operator action

Restart the previously running camera pipelines through authenticated VMS controls.
For the LPR pilot, while stopped select its uploaded LPR model, processing purpose
**Direct plate detections → read in VAS**, and mapping `License_Plate=license_plate`.
Retain the authenticated VAS webhook configuration. In VAS Vehicles → Camera &
processing enable that registered pipeline and select **Direct plate detections →
OCR** (or both if intentional), OCR profile and country. Newly discovered pipelines
start disabled; events received while disabled are not retained. Verify a fresh
sighting, source image/crop and OCR result after enablement. No camera name is
hardcoded. Check mappings validates configuration, not webhook delivery.

The [operator guide](../../Docs/dynamic-pipelines-testing.md) provides the exact
builder navigation and per-pipeline setup. Existing face/person pipelines need
no plate-specific changes. For fully Arabic plates select OCR `ar`, but note that
the current `LB` parser still requires a Latin prefix; Arabic-letter format support
and real-camera validation remain outstanding. Settings persist across restarts.

## Preserve these deployment overlays

The base Compose files still contain older image/head defaults. Append the named
overlay LAST to subsequent deployment commands; an ordinary base-only deploy can
revert this release. Do not use the temporary rollout environment copy.
Use the existing protected production environment for each project.

- Project `face_detector_prod`: `docker/docker-compose.prod.yml`,
  `docker/docker-compose.prod.gpu.yml`, `docker/gpu-allocation.generated.yml`,
  `docker/docker-compose.vehicles.yml`, then
  `testing/dynamic-pipelines/compose.vas-deployment.yml`.
  The final overlay sets the new image for migration/API/ML worker and expected head.
- Project `vas_plate_ocr`: `docker/docker-compose.plate-ocr.yml`, then
  `testing/dynamic-pipelines/compose.worker-deployment.yml`.
- Project `armyeye`: VMS `compose.yaml`, `compose.prod.yaml`, `compose.gpu.yaml`,
  `compose.scale.yaml`, then the absolute VAS path to
  `testing/dynamic-pipelines/compose.vms-deployment.yml`.

Use `up -d --no-build --no-deps` for only the intended service; never an
unqualified compose down. VMS source changes are bundled in
`vms-test-changes.tar.gz` with `manifest.json` and `vms-review.diff`.
The original VMS source checkout remains unchanged: incorporate the bundle before
building a replacement image. The review diff normalizes line endings.

## Backups and rollback

Private pre-deployment PostgreSQL dumps and the pipeline restart checklist are
retained at `backups/vehicles-dynamic-20261030/` (ignored by Git).
Rollback image IDs/tags are in `rollback-images.json`. Full database dumps were
taken before the additive migration; no historical sightings were reprocessed.

Revert the affected service image to its recorded rollback tag. If reverting VAS
requires its old strict migration head, coordinate the migration downgrade first;
it removes only the new processing-purpose column but loses values set in that
column. Preserve those settings first. Do not restore the full database over newly
captured evidence merely to undo this additive change. Resume pipelines through
authenticated controls after any VMS restart.

## Validation boundary

Pre-deployment: 120 VMS Python, 28 builder JavaScript and 16 parser tests passed,
as did disposable PostgreSQL integration, real LPR GPU inference and isolated
real PaddleOCR controls. Post-deployment checks verified health, migration,
dependencies and frontend assets. No synthetic evidence was inserted into the
production database. These checks do not establish real-camera OCR accuracy.
Padding and temporal voting remain disabled.
