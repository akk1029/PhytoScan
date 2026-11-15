# PhytoScan — Future Plan

An inventory of what is **not built**, what is **left over**, and what is
**undecided** in the current merged codebase. Derived from reading
[README.md](README.md), [app.py](app.py), [models/model_loader.py](models/model_loader.py),
[database/db.py](database/db.py), [database/schema.sql](database/schema.sql),
[templates/index.html](templates/index.html), and the artifacts in
[models/weights/](models/weights/).

Status legend: 🔴 broken / actively wrong · 🟠 not built · 🟡 leftover / dead weight · 🔵 undecided · ✅ resolved

---

## Resolved on 2026-09-06

- **§0 Class-ID mismatch** — fixed at the source (`FOLDER_TO_ID` in the training
  script), in both shipped artifacts, and in the frontend's own name map. The
  silent `disease_list[-1]` fallback is gone; a lookup miss now returns HTTP 500
  `unknown_disease_id`. Three mislabeled rows in the live database were repaired.
- **§1 Bottom navigation** — all five views built and routed (Home, Detect, Map,
  Alerts, Profile), each backed by a real endpoint. Added `/model-info`; `top3_json`
  is now decoded and returned by `/history` instead of being write-only.
- **§2 Version control** — repository initialized with `.gitignore` and
  `.gitattributes`; weights, database, venv, and uploads excluded.
- **§5 Leftovers** — `test.py`, the duplicate `.h5`, and both phase checkpoints
  deleted (290 MB); the duplicate `.h5` save removed from the training script;
  `__pycache__` cleared; the frontend now sends the `crop` field.
- **§3 Cleanup gaps** — the upload file is now deleted on *every* exit path from
  `/analyze`, including classification errors, which previously leaked it.
- **§3 Prevalence chart (option A)** — relabelled as what it measures: detection
  counts on this instance, integer axis scaled to the data, empty state instead
  of invented numbers. The API field is now `stats.detections` and the DB helper
  `get_detection_counts()`; the word "prevalence" was the source of the
  misreading. Real regional prevalence (option C) is researched in
  [PREVALENCE_DATA_SOURCES.md](PREVALENCE_DATA_SOURCES.md) and still to be built.

- **§4 Model versioning / A-B** — the app now loads every trained model it finds,
  exposes a selector in the UI, records which model produced each scan, and ships
  `benchmark_models.py` plus a Profile comparison table. `train_rice_baseline.py`
  adds non-VGG16 architectures to compare against, sharing one data pipeline via
  `rice_common.py`.

Still open: §2 (auth, rate limiting, error handlers, config layer, Docker, CI,
Postgres), §3 (prevalence semantics, orphan upload rows, dedup rationale),
§4 (OOD threshold, calibration, affected-area validation, model versioning),
§6 (remaining doc drift).

---

## 0. ✅ RESOLVED — Blocking bug

### ✅ Class-ID mismatch silently mislabels Bacterial Leaf Blight as Sheath Blight

The trained model's class map and the seeded disease reference table disagree on
one ID:

| Source | ID for class 0 |
| --- | --- |
| [models/weights/rice_class_indices.json](models/weights/rice_class_indices.json) | `bacterial_blight` |
| [data/disease_db.json](data/disease_db.json) → `diseases` table | `bacterial_leaf_blight` |

So `DBHelper.get_disease_info("rice", "bacterial_blight")` returns `None`, and
[app.py:200-201](app.py#L200-L201) falls back to `disease_list[-1]` — the *last row
ordered by name*, which is **Sheath Blight**. Every bacterial blight prediction is
therefore served to the user with Sheath Blight's name, pathogen, severity,
symptoms, treatment, and prevention text.

This is not hypothetical — it is already in the database:

```
disease_id='bacterial_blight'  →  disease_name='Sheath Blight'   (2 rows, confidence 100.0)
```

**What was done:**
- Canonical ID is `bacterial_leaf_blight`, matching the README table, the seed
  JSON, and the UI.
- Root cause fixed in `FOLDER_TO_ID` ([train_rice_vgg16.py:98](train_rice_vgg16.py#L98)),
  which mapped the folder `bacterial_leaf_blight` to the id `bacterial_blight` —
  the only non-identity entry in the table, so a retrain would have reintroduced it.
- Both shipped artifacts corrected: `rice_class_indices.json` and the
  `class_index_to_disease_id` block in `rice_metadata.json`.
- The frontend's own `diseaseNames` map, which also mislabeled the class as
  "Bacterial Blight", was replaced by a shared `DISEASE_NAMES` constant.
- The silent `disease_list[-1]` fallback is gone. A lookup miss now logs the
  desynchronization and returns HTTP 500 `unknown_disease_id`.
- Three mislabeled rows in [database/phytoscan.db](database/phytoscan.db) were
  repaired (the count grew from 2 to 3 between the audit and the fix).

---

## 1. Not built — application features

### ✅ `/history` and `/stats` have no UI
Both endpoints exist and work ([app.py:265-275](app.py#L265-L275)) but nothing in the
frontend ever calls them. The only `fetch()` in [templates/index.html](templates/index.html)
is `/analyze` ([index.html:860](templates/index.html#L860)). A scan-history list and a
summary dashboard are fully supported by the backend and entirely absent from the UI.

### ✅ Bottom navigation is decorative
[index.html:792-799](templates/index.html#L792-L799) is explicitly commented
`<!-- Decorative bottom nav (matches mockup) -->`. **Home**, **Map**, **Alerts**, and
**Profile** are dead buttons with no handlers and no routes behind them. Four
product surfaces are implied to the user and none exist:
- **Home** — presumably a landing/dashboard view
- **Map** — geographic outbreak view; would need geolocation capture on upload, which the schema does not have
- **Alerts** — outbreak notifications; no notification system, no scheduler, no user identity
- **Profile** — no user accounts exist at all (see §2)

Decide: build them, or remove them so the UI stops promising features.

### 🟠 No single-scan retrieval endpoint
`DBHelper.get_scan_by_id()` ([db.py:267](database/db.py#L267)) is written, tested by
nobody, and **called by nothing**. There is no `GET /scan/<id>` route even though
`/analyze` returns a `scan_id` to the client ([app.py:237](app.py#L237)). The client is
handed an ID it can do nothing with.

### ✅ `top3_json` is write-only
The top-3 breakdown is persisted ([db.py:227](database/db.py#L227)) but never read back
by any query — `get_scan_history` doesn't select it. Replaying a past scan's full
result is impossible today despite the schema comment claiming history "can be
replayed without re-running the model" ([schema.sql:29-30](database/schema.sql#L29-L30)).

### 🟠 No multi-crop support
`VALID_CROPS = {"rice"}` ([app.py:37](app.py#L37)), the model registry is rice-only
([model_loader.py:449-455](models/model_loader.py#L449-L455)), and `get_classifier(crop)`
ignores its `crop` argument entirely ([model_loader.py:483-485](models/model_loader.py#L483-L485)).
The schema, the seed JSON, and the DB helpers are all keyed by crop and ready for
more — the ML side is not. Undecided whether multi-crop is a goal.

---

## 2. Not built — production readiness

### 🟠 No authentication, authorization, or rate limiting
Every endpoint is open. `/analyze` runs a VGG16 forward pass plus Grad-CAM per
request — trivially abusable as a compute-exhaustion vector. `/history` exposes
every scan ever made, including SHA-256 hashes and original filenames, to anyone.

### 🟠 No error handlers for Flask-generated responses
`MAX_CONTENT_LENGTH` is set ([app.py:34](app.py#L34)) but there is no `@app.errorhandler(413)`,
so an oversized upload returns Flask's **HTML** error page. The frontend does
`await res.json()` unconditionally ([index.html:861](templates/index.html#L861)) and will
throw a JSON parse error instead of showing the real reason. Same gap for 404/500.

### 🟠 No configuration layer
Everything is hardcoded: DB path ([db.py:31](database/db.py#L31)), upload folder
([app.py:33](app.py#L33)), port, and `debug=True` ([app.py:280](app.py#L280)). No env vars,
no config file, no `FLASK_ENV` handling. The README's own deployment section warns
this is "not suitable for production" but ships no alternative entry point.

### 🟠 Dockerfile exists only as a README sketch
[README.md:398-409](README.md#L398-L409) contains a "Container sketch" fenced block.
There is **no actual Dockerfile**, no `.dockerignore`, no compose file. Note the
sketch would also bake `.venv/` and the ~400 MB of weights into the image via
`COPY . .` unless a `.dockerignore` is added.

### 🟠 No CI, no tests, no linting
No test suite, no `pytest`, no GitHub Actions, no pre-commit. Notably untested:
the OOD threshold behavior, the Grad-CAM graceful-degradation path, dedup, and
the disease-lookup fallback that is currently broken (§0).

### ✅ Not under version control
`git` is not initialized in this directory. No `.gitignore`, no `LICENSE`, no
`CONTRIBUTING`. Consequences today: `.venv/`, `__pycache__/`, `phytoscan.db`, and
~400 MB of `.keras`/`.h5` weights all sit loose in the tree with nothing excluding them.

### 🟠 No PostgreSQL migration path
[README.md:391-393](README.md#L391-L393) suggests migrating `database/db.py` to
PostgreSQL for write concurrency. Nothing has been started — no ORM, no migration
tool (Alembic), no connection abstraction. Every helper opens its own raw
`sqlite3.connect` per call ([db.py:38-47](database/db.py#L38-L47)); there is no pooling
despite the module docstring claiming a "SQLite connection pool"
([db.py:4](database/db.py#L4)).

---

## 3. Data correctness — decided wrong or left ambiguous

### ✅ Prevalence chart labels raw counts as percentages
`get_disease_prevalence()` returns **scan counts** ([db.py:330-346](database/db.py#L330-L346)),
but the chart titles them `Disease Prevalence (%)`, formats tooltips as
`${ctx.parsed.y}% prevalence`, and pins the y-axis to `max: 60`
([index.html:775](templates/index.html#L775), [index.html:1051-1055](templates/index.html#L1051-L1055)).
With 10 scans in the DB, the chart currently shows "2% prevalence" for a disease
seen twice. Decide whether this is a count, a share of local scans, or real
epidemiological prevalence — and label it accordingly.

### ✅ Prevalence falls back to random numbers
When there is no scan history, [app.py:218-223](app.py#L218-L223) generates
`random.uniform(5, 45)` per disease and serves it as statistics. Random data
presented as analytics should be replaced with an explicit empty state.

### 🟡 `uploads.filepath` always points at a deleted file
Zero-footprint storage deletes the image at [app.py:210](app.py#L210), but the path
is still persisted ([db.py:186](database/db.py#L186)) and returned by `/history`
([db.py:251](database/db.py#L251)). Every `filepath` in the API response is a dangling
reference. Either drop the column or document it as historical-only.

### 🟡 OOD-rejected uploads leave orphan rows (still open)
An OOD rejection returns before `save_scan` ([app.py:179-194](app.py#L179-L194)), but
the `uploads` row was already committed inside `handle_upload`. The live DB shows
**20 uploads / 10 scans** — half the upload rows are orphans. The README claims
rejected images "never enter the scan history," which is true of `scans` but not
of `uploads`. Decide: roll back the upload row on rejection, or document the split.

### 🔵 Deduplication doesn't actually avoid writing the file
`handle_upload` saves the upload to disk, hashes it, and — on a hash hit — still
writes the file to its final path ([app.py:81-88](app.py#L81-L88)). The README's claim
that dedup avoids "storing the same image twice" ([README.md:423-425](README.md#L423-L425))
describes the DB row, not the file. Since every file is deleted after inference
anyway, the whole dedup path may be worth reconsidering: what is it buying?

### 🔵 Mock classifier returns a 1-item "top3"
[app.py:120](app.py#L120) emits a single-element list. The UI's Top-1 vs Top-2 margin
then reads `N/A` ([index.html:974](templates/index.html#L974)). Either synthesize three
plausible entries or hide the panel in mock mode.

### 🔵 Grad-CAM fallback shows the unmodified original
When no heatmap is available, [index.html:958](templates/index.html#L958) sets the
Grad-CAM `<img>` to the original preview. The caption explains it, but two
identical images side by side under an "Original / Grad-CAM" heading invites
misreading. Prefer an explicit empty state.

---

## 4. ML pipeline — unfinished and undecided

### ✅ OOD threshold percentile is unresolved
Resolved 2026-11-15. The VGG16 detector at p25 rejected about 1 in 4 genuine
rice photos. The likely cause: the build script's help text described the
percentile backwards ("lower = stricter"; it is the opposite), and that is now
corrected. All rebuilt detectors use p5, with the threshold set on the held-out
validation split instead of the images the GMM was fitted to. That raised the
share of held-out rice let through from 74–92% to 95–98% across models.

### 🟡 OOD detector evaluated — two real weaknesses remain
Now measured on a labelled set (300 rice test images, 14 real-world rice photos,
54 non-rice images); results are in the README. Still open:
- **ResNet50's gate is leaky.** It lets ~54% of chart-style images through, and
  neither head nor backbone features fix it. The candidate fix is a **shared
  "is this rice?" gate**: use the best detector (simple CNN backbone, AUROC
  0.995) for every model, independent of which model classifies.
- **All detectors reject most real-world rice photos** (36–64% let through).
  The gate has learned "looks like the Kaggle dataset", not "is rice". Fixing
  this needs more varied rice photos in training, not a better threshold.
- The non-rice evaluation set is small (54 images) and should grow.

### 🟡 Affected-area estimate is an unvalidated heuristic
`_estimate_affected_area` ([model_loader.py:438-445](models/model_loader.py#L438-L445))
uses hardcoded RGB thresholds and caps at 90%. It is not segmentation, has no
ground truth, and is not background-aware — soil, shadow, and brown backgrounds
count as diseased tissue. It drives a prominent meter in the UI. Either validate
it, replace it with a segmentation model, or label it clearly as an estimate.

### 🔵 Confidence is uncalibrated
The DB shows repeated `confidence: 100.0` predictions. The code cites calibration
literature ([model_loader.py:19-22](models/model_loader.py#L19-L22)) and surfaces top-3
as a mitigation, but no actual calibration (temperature scaling, etc.) is
implemented. 100% confidence displayed to a farmer is a real-world trust problem.

### ✅ No model versioning or A/B path
One hardcoded path, `rice_vgg16.keras` ([model_loader.py:454](models/model_loader.py#L454)).
No version field on `scans` beyond `model_source` ∈ {`vgg16`, `mock`}, so results
from different training runs are indistinguishable in history.

### 🟠 Model is loaded at import time, single global
`load_all_models()` runs at module import ([app.py:42](app.py#L42)) into a module-level
`_classifier` ([model_loader.py:457](models/model_loader.py#L457)). With gunicorn
`--workers 2` as the README recommends, each worker holds a full ~120 MB model
copy, and there is no thread-safety analysis for `--threads 4` sharing one
TF graph. Untested under the deployment config the README itself prescribes.

---

## 5. Leftovers to delete or resolve

### ✅ `test.py` — scratch file
[test.py](test.py) is an unrelated 3-line counting loop that prints 1–5 and is
missing a trailing newline. Not a test, not imported by anything. Delete.

### ✅ ~400 MB of redundant training artifacts in `models/weights/`
| File | Size | Status |
| --- | --- | --- |
| `rice_vgg16.keras` | 115 MB | **required at runtime** |
| `rice_vgg16.h5` | 115 MB | duplicate of the above, in a legacy format |
| `rice_phase2_best.keras` | 115 MB | training checkpoint, byte-identical size to final |
| `rice_phase1_best.keras` | 61 MB | phase-1 checkpoint, superseded |

Only `rice_vgg16.keras`, `rice_class_indices.json`, and `rice_ood_detector.pkl`
are loaded by the app. Decide what to archive vs. delete before this tree ever
reaches version control.

### ✅ `.venv/` and `__pycache__/` committed in-tree
Present in `database/` and `models/`. Needs a `.gitignore`.

### 🟡 `rice_dataset/` is documented but absent
[README.md:153](README.md#L153) shows it in the project layout and both scripts
default `--data_dir ./rice_dataset` — the directory does not exist here. Retraining
and rebuilding the OOD detector are **not reproducible** from this checkout without
re-downloading the Kaggle dataset. No download script is provided (the `kaggle`
dependency is commented out in [requirements.txt](requirements.txt)).

### ✅ Frontend never sends the `crop` field
[index.html:856-857](templates/index.html#L856-L857) appends only `image`. It works
because the backend defaults to `rice` ([app.py:154](app.py#L154)), but the README's
own curl example sends `crop=rice` ([README.md:202-204](README.md#L202-L204)). Harmless
today; a trap the moment a second crop is added.

---

## 6. Documentation drift

| Claim | Location | Reality |
| --- | --- | --- |
| "~94% test accuracy" | [README.md:38](README.md#L38) | `test_accuracy_pct: 95.35` in `rice_metadata.json` |
| OOD `--threshold_percentile` default `5` | [README.md:340](README.md#L340) | shipped detector built at `25` |
| `rice_vgg16.keras` "not always committed" | [README.md:137](README.md#L137) | present, alongside 3 undocumented extra checkpoints |
| Dedup avoids "storing the same image twice" | [README.md:423-425](README.md#L423-L425) | the file *is* written both times; only the DB row is reused |
| Rejected images "never enter the scan history" | [README.md:70](README.md#L70) | true for `scans`, false for `uploads` (10 orphan rows) |
| "SQLite connection pool" | [db.py:4](database/db.py#L4) | no pooling; a fresh connection per query |
| `rice_dataset/` in project layout | [README.md:153](README.md#L153) | not present |
| Container sketch | [README.md:398](README.md#L398) | no Dockerfile exists |

---

## Suggested order of work

1. **Fix the class-ID mismatch (§0)** and remove the silent fallback — it is
   producing wrong medical-style advice right now.
2. **Label the prevalence chart honestly** and remove the random-number fallback (§3).
3. **Build option (c): real regional prevalence** — see
   [PREVALENCE_DATA_SOURCES.md](PREVALENCE_DATA_SOURCES.md) for the source
   research, the recommended three-layer design, and the open questions to
   settle first.
4. **Decide the bottom-nav question** (§1): build Home/Map/Alerts/Profile, or delete them.
   This is the single biggest scope fork in the project.
5. **Add the 413/404/500 JSON error handlers and a config layer** (§2) — small, high-value.
6. **Wire `/history` and `/stats` into the UI** (§1) — the backend is already done.
7. **Resolve the OOD threshold** with a measured false-reject rate (§4), then reconcile the docs.
8. **Tests + CI** covering dedup, the OOD gate, the Grad-CAM degradation path, and disease lookup (§2).
9. Longer horizon: real Dockerfile, Postgres path, model versioning, confidence
   calibration, segmentation-based affected-area.
