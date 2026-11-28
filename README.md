# PhytoScan

PhytoScan is a web application for **rice (paddy) leaf disease detection**. A
farmer or agronomist uploads a photo of a rice leaf, and the app returns a
diagnosis — the likely disease, a confidence breakdown, an estimate of how much
of the leaf is affected, and treatment/prevention guidance — together with a
Grad-CAM heatmap showing which parts of the leaf drove the decision.

It combines a deep-learning inference pipeline with a security- and
privacy-conscious storage layer, so that it behaves sensibly on real-world,
messy input (rejecting photos that aren't rice leaves) and keeps no uploaded
image on disk after the diagnosis is produced.

---

## Table of contents

- [Features](#features)
- [How it works](#how-it-works)
- [Disease classes](#disease-classes)
- [Project layout](#project-layout)
- [Quick start (running the app)](#quick-start-running-the-app)
- [App navigation](#app-navigation)
- [Accounts](#accounts)
- [Sharing and the community](#sharing-and-the-community)
- [Advice and weather](#advice-and-weather)
- [HTTP API](#http-api)
- [Training the model](#training-the-model)
- [Comparing architectures](#comparing-architectures)
- [Building the OOD detector](#building-the-ood-detector)
- [Deployment](#deployment)
- [Security & privacy notes](#security--privacy-notes)
- [Troubleshooting](#troubleshooting)

---

## Features

**Machine-learning pipeline**

- **VGG16 transfer-learning classifier.** A VGG16 base (ImageNet weights) with a
  custom classification head, fine-tuned in two phases on a 10-class rice leaf
  dataset. The reference model in this repo reaches **95.35% test accuracy**
  (see `models/weights/rice_metadata.json`).
- **Out-of-distribution (OOD) rejection.** Uploaded images that don't look like
  rice leaves (a selfie, a different crop, a random object) are detected and
  rejected *before* classification, using a PCA + Gaussian Mixture Model density
  estimate over the network's feature space (pooled backbone features or the
  256-d pre-softmax layer, chosen per model). This needs no non-rice images at
  training time. See [how well the shipped detectors work](#how-well-the-shipped-detectors-work)
  for its limits.
- **Grad-CAM explainability.** Every prediction comes with a heatmap overlay
  (Gradient-weighted Class Activation Mapping over VGG16's last convolutional
  layer) highlighting the leaf regions that influenced the decision.
- **Top-3 confidence breakdown.** The UI surfaces the three most likely classes
  and their probabilities, so users see the model's uncertainty rather than a
  single overconfident label.
- **Affected-area estimate.** A lightweight colour-threshold heuristic estimates
  the percentage of leaf surface showing disease symptoms (brown/yellow/dark
  pixels).
- **Demo classifier for development.** With no trained model, development mode
  can run a random demo classifier so the UI can be worked on without weights.
  It is off in production, where a missing model returns HTTP 503 instead.

**Security & database layer**

- **SQLAlchemy + Alembic migrations** on SQLite locally and PostgreSQL in
  hosting, for uploads, scans, disease reference data and food-security stats.
- **SHA-256 hashing** — identical re-uploads reuse the existing `uploads` row.
- **Parameterized queries throughout** — all access goes through SQLAlchemy, so
  the data layer is not exposed to SQL injection.
- **Filename sanitization** — uploaded filenames are never trusted; a UUID4 temp
  name plus `secure_filename()` prevents path traversal.
- **Zero-footprint storage** — the uploaded image is deleted from disk the
  moment inference finishes. Only the hash and scan metadata persist; the photo
  itself does not linger on the server. Rejected images leave neither a file
  nor a database row behind.

---

## How it works

A single `/analyze` request flows through the following stages:

1. **Validation** (`app.py`) — the request must contain an image, the crop must
   be `rice`, and the file extension must be one of `png/jpg/jpeg/webp`. Size is
   capped at 16 MB via Flask's `MAX_CONTENT_LENGTH`.
2. **Secure upload** (`handle_upload` in `app.py`) — the file is saved under a
   random temp name, SHA-256 hashed, deduplicated against the `uploads` table,
   and given a sanitized final name.
3. **Inference** (`models/model_loader.py`) — `RiceClassifier.predict()` on the
   model the user selected:
   - extracts a feature vector from whichever layer that model's OOD detector
     was built on;
   - runs the **OOD gate** — if the image scores below the GMM likelihood
     threshold, an `OODRejection` is raised and the request returns HTTP 422
     *before any scan record is written*;
   - runs softmax classification over the 10 rice classes;
   - builds a **Grad-CAM overlay** (gracefully skipped if the architecture
     doesn't expose the expected layers);
   - computes the **top-3** breakdown and the **affected-area** estimate.
4. **Persistence** (`database/db.py`) — the scan result is joined with disease
   reference data (symptoms, treatment, prevention) and written to the `scans`
   table.
5. **Cleanup** — the image file is deleted from disk.
6. **Response** — a JSON payload with the diagnosis, explainability overlay,
   top-3, food-security context, and this instance's per-disease detection
   counts for the UI to render.

---

## Disease classes

The model classifies rice leaves into **10 classes** (9 diseases/pests +
healthy). Full pathogen, symptom, treatment, and prevention text for each lives
in [data/disease_db.json](data/disease_db.json) and is served from the database
at inference time.

| Class ID              | Name                     | Pathogen / cause                          | Severity        |
| --------------------- | ------------------------ | ----------------------------------------- | --------------- |
| `bacterial_leaf_blight` | Bacterial Leaf Blight  | *Xanthomonas oryzae* pv. *oryzae*         | High            |
| `brown_spot`          | Brown Spot               | *Cochliobolus miyabeanus*                 | Medium          |
| `healthy`             | Healthy Plant            | —                                         | None            |
| `leaf_blast`          | Leaf Blast               | *Magnaporthe oryzae*                      | High            |
| `leaf_scald`          | Leaf Scald               | *Microdochium oryzae*                     | Medium          |
| `narrow_brown_spot`   | Narrow Brown Leaf Spot   | *Cercospora janseana*                     | Low to Medium   |
| `neck_blast`          | Neck Blast               | *Magnaporthe oryzae*                      | Critical        |
| `rice_hispa`          | Rice Hispa               | *Dicladispa armigera* (insect pest)       | Medium to High  |
| `sheath_blight`       | Sheath Blight            | *Rhizoctonia solani*                      | High            |
| `tungro`              | Rice Tungro Disease      | RTSV + RTBV (virus, leafhopper-vectored)  | High            |

---

## Project layout

```
PhytoScan/
├── app.py                     # Flask app factory, scan routes, upload handling
├── auth.py                    # Accounts: sign-in, MFA, email links, roles, export, deletion
├── community.py               # Sharing, community feed, shared map, reports, moderation
├── notes.py                   # Notes on scans: private or public, edit, delete, report
├── advice.py                  # Advice for a scan: sourced management + weather comparison
├── weather.py                 # Open-Meteo client (rounded locations, hourly cache)
├── extensions.py              # Flask extensions (database migrations, limits, CSRF, sessions)
├── storage.py                 # Where kept photos and heatmaps live (PHOTO_DIR)
├── mailer.py                  # Account emails: console in development, SMTP when hosted
├── config.py                  # Every setting, read from environment variables
├── wsgi.py                    # Production entry point (gunicorn wsgi:app)
├── manage.py                  # CLI app: migrations and data import, no models loaded
├── gunicorn.conf.py           # Production server settings (one worker, threads)
├── Dockerfile, .dockerignore  # Production image (CPU TensorFlow 2.10)
├── .env.example               # Every environment variable, documented
├── requirements.txt           # Local development (pins + TensorFlow 2.10 + pytest)
├── requirements-deploy.txt    # Pinned runtime set used by Docker and CI
├── requirements-train.txt     # Training-only extras
├── rice_common.py             # Shared class map + data pipeline (used by both trainers)
├── rice_layers.py             # Custom Keras layer baked into the baseline models
├── train_rice_vgg16.py        # Train the VGG16 classifier (two-phase fine-tuning)
├── train_rice_baseline.py     # Train an alternative model to compare against it
├── benchmark_models.py        # Evaluate every trained model on the same test set
├── build_ood_detector.py      # Build the PCA + GMM OOD detector (run after training)
│
├── models/
│   ├── model_loader.py        # Inference pipeline: OOD gate, classify, Grad-CAM, top-3
│   └── weights/               # Trained artifacts (.keras/.pkl are not in git)
│       ├── manifest.json      # SHA-256 of every runtime weight file
│       ├── rice_*.keras       # one model per architecture
│       ├── rice_*_ood_detector.pkl
│       └── rice_*_{class_indices,metadata,ood_config}.json
│
├── database/
│   ├── models.py              # SQLAlchemy models: users, recovery codes, uploads, scans, reference data
│   ├── db.py                  # Query helpers (DBHelper) and reference-data seeding
│   └── app.db                 # Local SQLite database (created on first run, not in git)
├── storage/photos/            # Kept scan photos and heatmaps (created on first run, not in git)
├── migrations/                # Alembic migrations (flask --app manage db ...)
├── scripts/
│   ├── fetch_weights.py       # Download + verify weights against the manifest
│   ├── import_legacy_db.py    # Copy data from the pre-SQLAlchemy phytoscan.db
│   └── docker-entrypoint.sh   # weights → migrations → gunicorn
├── tests/                     # pytest suite (runs without TensorFlow or weights)
├── .github/workflows/ci.yml   # Tests on SQLite + Postgres, Docker build
│
├── data/
│   ├── disease_db.json        # Seed data: disease reference + food-security stats
│   └── advice_sources.json    # Disease conditions and management, quoted from IRRI
├── templates/
│   └── index.html             # Single-page UI
└── rice_dataset/              # Training data, downloaded separately (not in git)
```

---

## Quick start (running the app)

Requires **Python 3.10**. TensorFlow is pinned to 2.10, the version every
model was built with (and the last with native Windows GPU support).

```bash
pip install -r requirements.txt
python app.py
```

Then open **http://localhost:5000**.

On first run:

- **Database.** `database/app.db` (SQLite) is created, migrated and seeded from
  `data/disease_db.json` automatically. Settings come from environment
  variables; copy `.env.example` to `.env` to change them locally.
- **Model weights are not in git** (two files are over GitHub's 100 MB limit).
  Put them in `models/weights/`, or set `WEIGHTS_BASE_URL` and run
  `python scripts/fetch_weights.py`, which downloads and checks them against
  `models/weights/manifest.json`.
- **Without weights**, development mode falls back to a **demo classifier that
  returns random diagnoses**, so you can work on the UI. Production mode
  (`APP_ENV=production`) never does this: scans return HTTP 503 instead.
- `ENABLED_MODELS=vgg16,mobilenetv2` loads only some models, which saves memory.

**Upgrading from the old `database/phytoscan.db`:** the app now uses
SQLAlchemy and Alembic migrations. Copy your history across once, after which
the old file can be kept as a backup:

```bash
flask --app manage db upgrade
flask --app manage import-legacy-db database/phytoscan.db
```

**Tests:** `python -m pytest -q tests` (no TensorFlow or weights needed).

---

## App navigation

The UI is a single page with five views, switched by the bottom navigation bar
and addressable by URL fragment (`/#home`, `/#detect`, `/#map`, `/#alerts`,
`/#profile`).

| View | What it shows | Backed by |
| ---- | ------------- | --------- |
| **Home** | Scan and upload totals, most-detected diseases, five most recent scans | `/stats`, `/history` |
| **Scan** | The upload to diagnosis flow: diagnosis, advice, Grad-CAM, top-3 | `/analyze` |
| **Map** | Scans tagged with coordinates, plotted on OpenStreetMap tiles via Leaflet | `/history` |
| **Alerts** | Scans that came back High or Critical severity, newest first, with a count badge on the nav | `/history` |
| **Profile** | Which model is actually loaded, its training metadata, OOD configuration, and a stored-data summary | `/model-info`, `/stats` |

Every view reads live data from the API — nothing on these screens is mocked or
hardcoded. There are no user accounts; Profile describes the instance, not a person.

### Location tagging (opt-in)

The Map view stays empty until scans carry coordinates, and location is **off by
default**. Switching it on in the Map tab stores a per-browser preference in
`localStorage`; from then on each scan asks the browser for a position and posts
`latitude`/`longitude` alongside the image. Coordinates are written to the
`scans` row only — never to the image, which is deleted after inference either
way. Values outside WGS84 range are discarded server-side rather than stored.

> Browsers expose geolocation only on `localhost` or over HTTPS. On a plain-HTTP
> deployment the permission request fails and scans are simply saved without a
> location.

---

## Accounts

Scanning needs an account; every scan, photo and heatmap belongs to the
person who made it, and stays private unless they share it.

- **Sign-up and sign-in** with email and password (at least 10 characters).
  "Keep me signed in" lasts 30 days. Sign-in attempts are rate-limited, and a
  wrong email or password gets the same answer, so it can't be used to find
  accounts.
- **Email confirmation and password reset** by emailed link (valid 3 days and
  1 hour; a reset link works once). In development emails are printed to the
  server log; when hosted set `MAIL_BACKEND=smtp` (see `.env.example` for
  free providers).
- **Two-step sign-in (optional)** with Google Authenticator, Microsoft
  Authenticator or any TOTP app, set up from a QR code, plus 10 single-use
  recovery codes. A code can't be used twice.
- **Roles.** Everyone can use everything as a farmer. Agronomist, extension
  officer and researcher are professional roles: a person asks for one with
  something an admin can check, and the verified badge appears only after an
  admin approves it. Make the first admin with
  `flask --app manage make-admin you@example.com`.
- **Your data.** Profile → *Download my data* exports everything as JSON;
  *Delete my account* removes the account, every scan, photo and heatmap.
- **CSRF protection** on every change request (the page sends the token in an
  `X-CSRFToken` header).

## Sharing and the community

- **Private by default.** A scan is shared only when its owner flips
  *Share with the community* on the result or the scan's page, or sets
  *Share my new scans by default* in Profile. Sharing needs a confirmed email.
- **What others see:** the photo and heatmap, the diagnosis and advice, the
  author's display name and verified role badge, and a location rounded to
  `COORD_PRECISION` places (about 1 km). Never the exact location, the email
  address or the filename.
- **Photo metadata is stripped** when a photo is kept, so the GPS position a
  phone writes into a picture can't leak through a shared scan.
- **Home → Community** lists shared scans, newest first. **Map** shows your
  located scans (solid markers, exact) and everyone else's shared ones
  (ringed markers, rounded).
- **Reports and moderation.** Anyone signed in can report a shared scan once.
  After `AUTO_HIDE_REPORTS` reports (default 3) from different people it is
  hidden until a moderator decides. Moderators and admins review reports in
  Profile → *Reported scans* and keep or hide each post. They can see shared
  scans that were reported, but never private ones.
  `flask --app manage make-moderator EMAIL` adds a moderator.

### Notes

- **On your own scans** write private notes (only you see them; useful for
  what you sprayed and when) or public ones.
- **On someone else's shared scan** anyone signed in with a confirmed email
  can add a public note under their name; verified professionals' notes show
  their badge.
- Authors edit and delete their notes; a scan's owner can remove notes on
  their scan; anyone can report a note. Note reports join the same moderation
  queue and auto-hide the same way as scans.
- Feed cards show how many public notes a scan has. Your notes are included in
  *Download my data* and removed with your account.

## Advice and weather

Every piece of advice comes from `data/advice_sources.json`, where each
sentence is quoted word for word from IRRI's Rice Knowledge Bank fact sheet
for that condition, with the page's URL, its content experts and the date it
was retrieved. A test checks every disease has an entry and that numeric
checks use only numbers their quote states.

- **What to do:** the source's management steps, non-chemical first. Chemical
  steps carry a "check local registration" note, because approvals differ by
  country.
- **Weather risk** (scans with a location): Open-Meteo's past 7 and next 7
  days, compared with the source.
  - Where the source gives numbers (for example bacterial blight: 25–34 °C and
    humidity above 70%), each day is marked inside or outside that range.
  - Where the source describes conditions only in words ("wet weather", "cool
    temperature in the daytime"), the app shows the weather and makes no
    judgement. It never invents a threshold.
  - Two approximations are labelled where used: air humidity standing in for
    humidity inside the crop canopy (sheath blight), and hours at 90%+ humidity
    standing in for leaf wetness (brown spot).
- **Nearby:** how many shared scans of the same condition were made within
  25 km in the last 30 days.
- **Preview until reviewed.** `_about.review_status` in the source file is
  `unreviewed`, and the app labels the advice a preview until someone with
  agronomy knowledge has checked it and sets it to `reviewed`.
- **Privacy:** the scan's location is rounded to about 1 km before it is sent
  to Open-Meteo; responses are cached per location for an hour.
- **Licensing:** Open-Meteo's free API is for non-commercial use, with
  attribution (shown on the page). A commercial site needs their paid plan.

The old treatment lists in `data/disease_db.json` had no source, and for
bacterial blight recommended an antibiotic spray that IRRI does not. They are
no longer shown or sent by the API.

## HTTP API

Every response, including errors, is JSON.

| Method | Endpoint    | Description                                                        |
| ------ | ----------- | ----------------------------------------------------------------- |
| `GET`  | `/`         | Serves the single-page UI.                                        |
| `POST` | `/analyze`  | **Signed in.** Upload an image (`image` field, `multipart/form-data`), get a diagnosis with Grad-CAM overlay, top-3, and OOD check. The photo and heatmap are kept with the scan. Optional `model` field selects an architecture; optional `latitude`/`longitude` tag the scan. Rate-limited (default 10/minute, 100/day per IP). |
| `GET`  | `/history`  | **Signed in.** Your own scans, newest first, with decoded `top3`. Never filenames, paths or hashes. Query: `?limit=N` (1–200). |
| `GET`  | `/scans/<id>` | **Signed in.** Your scan, or a shared one. Replays the result: diagnosis, advice, model, photo and heatmap URLs. Someone else's scan shows a rounded location. `DELETE` (owner) removes the scan and its files. |
| `GET`  | `/scans/<id>/photo`, `/scans/<id>/heatmap` | **Owner, or anyone if shared.** The kept images, sent with `Cache-Control: private, no-store`. |
| `GET`  | `/stats`    | **Signed in.** Your totals and most-detected diseases. |
| `GET/POST` | `/auth/*` | `me`, `csrf`, `signup`, `login`, `login/mfa`, `logout`, `verify-email`, `resend-verification`, `forgot-password`, `reset-password`. |
| `POST/PATCH/GET` | `/account/*` | `profile`, `password`, `role`, `mfa/setup`, `mfa/enable`, `mfa/disable`, `mfa/recovery-codes`, `export`, `delete`. |
| `GET/POST` | `/admin/role-requests` | **Admins.** Professional role requests and approve/reject. |
| `PATCH` | `/scans/<id>` | **Owner.** `{"visibility": "public" or "private"}`; sharing needs a confirmed email. |
| `GET`  | `/feed`     | **Signed in.** Shared scans, newest first; page with `?before=<scan_id>`. |
| `GET`  | `/map/points` | **Signed in.** Your located scans (exact) and others' shared ones (rounded). |
| `POST` | `/scans/<id>/report` | **Signed in, not the owner.** `{"reason", "details"}`; reasons from `/report-reasons`. |
| `GET/POST` | `/moderation/reports`, `/moderation/scans/<id>` | **Moderators and admins.** The report queue; `{"action": "hide" or "keep"}`. |
| `PATCH` | `/account/preferences` | `{"default_visibility": ...}` for new scans. |
| `GET`  | `/scans/<id>/advice` | **Anyone who can see the scan.** Sourced management, the source's conditions compared with local weather, and nearby shared scans. |
| `GET/POST` | `/scans/<id>/notes` | **Anyone who can see the scan.** The notes you may see; `POST {"body", "visibility"}` adds one. |
| `PATCH/DELETE` | `/notes/<id>` | Edit (author) or delete (author, scan owner, moderator). |
| `POST` | `/notes/<id>/report`, `/moderation/notes/<id>` | Report a public note; moderators `{"action": "hide" or "keep"}`. |
| `GET`  | `/models`   | Every trained model currently loaded, for the UI's model selector. |
| `GET`  | `/model-comparison` | Head-to-head benchmark results written by `benchmark_models.py`, or `available: false` if none has been run. |
| `GET`  | `/model-info` | What is loaded: trained model vs demo, training metadata, OOD gate configuration. Backs the Profile view. |
| `GET`  | `/healthz`  | Readiness for hosting platforms: `200` when the database answers and a model (or, in development, the demo classifier) can diagnose; `503` otherwise. Never rate-limited. |

**Example — analyze an image:**

```bash
curl -X POST http://localhost:5000/analyze \
  -F "crop=rice" \
  -F "image=@/path/to/leaf.jpg"
```

`/analyze` responses:

- **200** — a diagnosis payload (disease info, `confidence`, `affected_area_pct`,
  `top3`, `gradcam_overlay` as a base64 PNG data URI, `model_source`,
  food-security context, and `stats.detections`).

  > `stats.detections` is a **count** of how many times this instance has
  > diagnosed each disease — not an epidemiological prevalence rate.
- **400** — `no_image`, `unsupported_crop`, `invalid_file_type`, or
  `invalid_image` (the bytes are not a readable image).
- **413** — `file_too_large` (over `MAX_UPLOAD_MB`, default 16).
- **422** — `ood_rejected`: the image doesn't look like a rice leaf. Includes a
  `rice_score` (0–100 similarity).
- **401** — `not_signed_in`.
- **429** — `rate_limited`.
- **500** — `upload_failed`, `classification_failed`, or `unknown_disease_id`
  when the model predicts a class missing from the disease table. The server
  never substitutes another disease's record.
- **503** — `model_unavailable`: no model is loaded and the demo classifier is
  off (always the case in production).

A photo is only kept after a successful diagnosis; every other outcome
deletes the temporary file and writes no rows.

---

## Training the model

Training is done by [train_rice_vgg16.py](train_rice_vgg16.py). It uses **VGG16
transfer learning** with two-phase fine-tuning and aggressive, field-realistic
data augmentation (rotation, shifts, shear, zoom, flips, brightness and colour
shifts) so the model generalizes from lab photos to phone photos taken in the
field.

### 1. Prepare the dataset

Arrange images into `train/` and `test/` splits, one subfolder per class. The
folder names must match exactly:

```
rice_dataset/
├── train/
│   ├── bacterial_leaf_blight/
│   ├── brown_spot/
│   ├── healthy/
│   ├── leaf_blast/
│   ├── leaf_scald/
│   ├── narrow_brown_spot/
│   ├── neck_blast/
│   ├── rice_hispa/
│   ├── sheath_blight/
│   └── tungro/
└── test/
    └── (same 10 subfolders)
```

The reference model was trained on the Kaggle dataset
`loki4514/rice-leaf-diseases-detection`. The script holds out 20% of `train/`
as a validation split automatically, and evaluates on `test/` at the end.

### 2. Run training

```bash
# Basic run (CPU or single GPU, auto-detected)
python train_rice_vgg16.py --data_dir ./rice_dataset

# Pick a GPU / increase batch size (needs more VRAM)
python train_rice_vgg16.py --data_dir ./rice_dataset --gpu_id 0 --batch_size 64

# Use all available GPUs (MirroredStrategy)
python train_rice_vgg16.py --data_dir ./rice_dataset --multi_gpu

# Custom epoch budget
python train_rice_vgg16.py --data_dir ./rice_dataset \
    --epochs_frozen 15 --epochs_finetune 25
```

Useful flags:

| Flag                  | Default            | Meaning                                                         |
| --------------------- | ------------------ | -------------------------------------------------------------- |
| `--data_dir`          | `./rice_dataset`   | Root folder containing `train/` and `test/`.                   |
| `--output_dir`        | `./models/weights` | Where trained artifacts are written.                           |
| `--batch_size`        | `32`               | Increase to 64/128 with ≥8 GB VRAM.                            |
| `--epochs_frozen`     | `10`               | Phase 1 epochs (VGG16 frozen, head only).                      |
| `--epochs_finetune`   | `20`               | Phase 2 epochs (unfreeze top VGG16 block, low LR).            |
| `--gpu_id`            | `0`                | Which GPU to use (ignored with `--multi_gpu`).                |
| `--multi_gpu`         | off                | Distribute training across all visible GPUs.                  |
| `--memory_limit_mb`   | none               | Cap GPU VRAM (e.g. `4096`), useful when sharing the GPU.       |

**Two-phase training:** Phase 1 trains only the new classification head with the
VGG16 base frozen; Phase 2 unfreezes the top convolutional block (`block5`) and
continues at a much lower learning rate (1e-5) so the pretrained ImageNet
features are refined rather than destroyed. Early stopping, LR reduction on
plateau, and best-checkpoint saving are enabled in both phases.

### 3. GPU support

- **NVIDIA:** install CUDA + cuDNN, then `pip install tensorflow[and-cuda]`
  (TF 2.13+). TensorFlow auto-detects the GPU. Mixed precision
  (`mixed_float16`) is enabled automatically for a speed-up on Tensor Core GPUs.
- **AMD:** `pip install tensorflow-rocm`.
- **Apple M1/M2:** `pip install tensorflow-metal`.
- **CPU only:** works with no extra steps (slower).

### 4. Outputs

Written to `--output_dir` (default `models/weights/`):

- `rice_vgg16.keras` — the trained model. (A second `model.save()` to a
  `.h5` path was removed: Keras 3 writes the `.keras` zip format regardless of
  extension, so it only produced a byte-identical 115 MB duplicate.)
- `rice_class_indices.json` — class index → disease_id map (used by the app).
- `rice_metadata.json` — run metadata (accuracy, loss, epochs, GPU used).
- `rice_confusion_matrix.png` — per-class confusion matrix (if scikit-learn/seaborn installed).
- `rice_training_history.png` — accuracy/loss curves across both phases.

---

## Building the OOD detector

After training, run [build_ood_detector.py](build_ood_detector.py) **once** to
build the out-of-distribution detector that lets the app reject non-rice images.

The detectors currently shipped were built with these commands:

```bash
D=./rice_dataset
python build_ood_detector.py --data_dir $D --feature_source backbone   # VGG16
python build_ood_detector.py --data_dir $D --feature_source backbone \
    --model_path ./models/weights/rice_simple_cnn.keras  --prefix rice_simple_cnn
python build_ood_detector.py --data_dir $D --feature_source head \
    --model_path ./models/weights/rice_mobilenetv2.keras --prefix rice_mobilenetv2
# ResNet50 still uses its original head-feature detector — see below.
```

How it works:

1. Loads the trained model and reads a feature vector from one of its layers —
   `--feature_source backbone` (the pooled output of the pretrained backbone,
   general-purpose ImageNet features) or `head` (the 256-d layer before the
   softmax). The detector records which layer it used, and the app reads the
   same one.
2. Extracts feature vectors for the training split (resized with LANCZOS, the
   same resampling the app uses at inference).
3. Fits a **PCA** to compress them to 64-d.
4. Fits a **Gaussian Mixture Model** (one component per class by default) on the
   compressed vectors.
5. Sets a **rejection threshold** at the Nth percentile of log-likelihoods on
   the **held-out validation split** — not the images the GMM was fitted to,
   which score optimistically high and would make the real false-rejection
   rate several times the nominal N%. At inference, images scoring below it
   are flagged OOD.

| Flag                     | Default                             | Meaning                                                            |
| ------------------------ | ----------------------------------- | ------------------------------------------------------------------ |
| `--data_dir`             | `./rice_dataset`                    | Dataset root with `train/`.                                        |
| `--model_path`           | `./models/weights/rice_vgg16.keras` | Trained model to extract features from.                            |
| `--output_dir`           | `./models/weights`                  | Where the detector is saved.                                       |
| `--feature_source`       | `backbone`                          | `backbone` (pooled backbone features) or `head` (256-d pre-softmax layer). Which works better depends on the model — see the table below. |
| `--n_components`         | `10`                                | GMM components — use one per disease class.                        |
| `--threshold_percentile` | `5`                                 | Roughly the % of genuine rice images that will be wrongly rejected. **Higher = stricter** (rejects more non-rice, but also more real rice); lower = more lenient. |

### How well the shipped detectors work

Measured through the app's own inference path on 300 held-out rice test
images, 14 real-world rice photos from the web, and 54 non-rice images
(screenshots, charts, wallpapers, a corn photo, an app icon):

| Model | Features | Rice test passed | Real-world rice passed | Screenshots rejected | Charts rejected | Wallpapers rejected | AUROC |
| --- | --- | --- | --- | --- | --- | --- | --- |
| VGG16 | backbone | 97% | 36% | 100% | 100% | 78% | 0.970 |
| Simple CNN | backbone | 97% | 36% | 100% | 100% | 97% | 0.995 |
| MobileNetV2 | head | 97% | 64% | 100% | 100% | 78% | 0.973 |
| ResNet50 | head (original) | 85% | 43% | 100% | **46%** | 81% | 0.873 |

Three limitations worth knowing:

- **ResNet50's detector is weak.** Neither feature source separates rice from
  non-rice well for this model (backbone features were *worse*, AUROC 0.891), so
  it lets roughly half of chart-like images through. The most accurate
  classifier is the poorest OOD detector here — a known pattern for
  density-based detectors on highly specialised features.
- **Every detector rejects most real-world rice photos.** They learn "looks like
  the training dataset", not "is a rice leaf". Web and field photos of rice
  differ enough in framing and lighting to fall outside the fitted distribution.
- **The non-rice set is small** (54 images), so treat these numbers as
  directional rather than final.

Outputs:

- `rice_ood_detector.pkl` — loaded automatically by `model_loader.py`.
- `rice_ood_config.json` — human-readable summary (threshold, dimensions, stats).
- `rice_ood_distribution.png` — visualisation of the log-likelihood distribution and threshold.

Once this file is present, the app rejects non-rice uploads automatically with
HTTP 422. If it's absent, classification still runs but the OOD gate is disabled.

---

## Comparing architectures

The app can serve more than one trained model and let the user pick between them
per scan. This turns "VGG16 is the right architecture for this task" from an
assertion into something reproducible on your own images.

### 1. Train an alternative

[train_rice_baseline.py](train_rice_baseline.py) trains a non-VGG16 model on the
**same data, same 80/20 split, same seed and same augmentation** — all imported
from [rice_common.py](rice_common.py) so the pipelines cannot drift apart. Only
the architecture varies.

```bash
# The scientific control: identical task and schedule, no ImageNet pre-training.
python train_rice_baseline.py --data_dir ./rice_dataset --arch simple_cnn

# Genuinely competitive backbones
python train_rice_baseline.py --data_dir ./rice_dataset --arch mobilenetv2
python train_rice_baseline.py --data_dir ./rice_dataset --arch resnet50
```

| `--arch` | What it tests |
| -------- | ------------- |
| `simple_cnn` | Isolates the value of transfer learning: same data, same schedule, no pre-trained weights. Expected to underperform VGG16 — that gap is the finding. |
| `mobilenetv2` | Whether a ~14x smaller model is good enough. If you plan to deploy on a phone it may be the better engineering choice even at slightly lower accuracy. |
| `resnet50` | Whether VGG16 is genuinely the right backbone or just the one that was tried first. The strongest competitor. |

> Run at least `simple_cnn` **and** one pretrained backbone. Beating a
> from-scratch CNN only demonstrates that pre-training helps, which is already
> well established; it says nothing about VGG16 specifically.

Each run writes `rice_<arch>.keras`, `rice_<arch>_class_indices.json` and
`rice_<arch>_metadata.json` into `models/weights/`.

### 2. Give it an OOD detector (optional but recommended)

An OOD detector is bound to the feature space of the model it was built from, so
each model needs its own. Without one, that model will happily return a rice
diagnosis for a photo of a car — the UI warns about this when you select it.

```bash
python build_ood_detector.py --data_dir ./rice_dataset \
    --model_path ./models/weights/rice_simple_cnn.keras \
    --prefix rice_simple_cnn
```

### 3. Benchmark them head to head

```bash
python benchmark_models.py --data_dir ./rice_dataset
```

Every discovered model is evaluated on the same held-out test set, and the
results are written to `models/weights/model_comparison.json`, which the app's
**Profile** tab renders automatically. Reported per model: test accuracy, macro
F1, weighted F1, per-class precision/recall/F1, parameter count, and
milliseconds per image.

Macro F1 sits alongside accuracy on purpose. On an imbalanced test set a model
can post higher accuracy while doing *worse* on rare classes — and here the rare
classes include neck blast, the most severe of the ten. When the two metrics
disagree the benchmark says so explicitly instead of quietly ranking by accuracy.

### 4. Select a model in the UI

Once two or more models are loaded, a **Model** selector appears on the Detect
tab showing each one's test accuracy, size, and whether it has an OOD gate and
Grad-CAM support. The Model Reliability panel reports which model actually
produced the result, and every scan records it in the `model_source` column, so
history stays interpretable across models.

Below two models the selector hides itself — one option is not a choice.

---

## Deployment

`python app.py` is for development only. Production runs the Docker image,
which uses gunicorn, applies migrations at start, and refuses to start without
a `SECRET_KEY` or with missing or corrupted weights.

### 1. Build and run the image

```bash
docker build -t phytoscan .
docker run -p 8000:8000 \
  -e SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')" \
  -e DATABASE_URL=postgresql://user:password@host:5432/phytoscan \
  phytoscan
```

The container start runs `scripts/docker-entrypoint.sh`:

1. `scripts/fetch_weights.py` — verifies `models/weights/*.keras|.pkl` against
   `manifest.json`, downloading missing files from `WEIGHTS_BASE_URL`.
2. `flask --app manage db upgrade` — applies database migrations.
3. `gunicorn -c gunicorn.conf.py wsgi:app` — one worker with four threads.

### 2. Configuration

Every setting is an environment variable; `.env.example` lists them all. The
ones a host needs:

| Variable | Why |
| --- | --- |
| `SECRET_KEY` | Required in production. |
| `DATABASE_URL` | Postgres for anything that must survive restarts. The default SQLite file lives inside the container and is lost on redeploy. |
| `WEIGHTS_BASE_URL` | Where the weights are downloaded from when they are not baked into the image (an HF model repo, a GitHub release). |
| `ENABLED_MODELS` | Each model costs memory in the worker; one or two fit a small server. |
| `TRUSTED_PROXIES` | Number of proxies in front of the app (default 1 in production), so rate limits see visitor IPs. |
| `PHOTO_DIR` | Kept photos and heatmaps. Mount a **persistent volume** here; a container's own disk is wiped on redeploy. |
| `MAIL_BACKEND`, `SMTP_*`, `MAIL_FROM` | Real email for confirmation and reset links (`console` only logs them). |
| `PUBLIC_BASE_URL` | Your site's address, used in emailed links. |
| `RATELIMIT_STORAGE_URI` | `memory://` is per process; use Redis when running several containers. |

### 3. Why one worker

Every gunicorn worker loads every enabled model. Two workers need twice the
memory for no gain on a small server; threads handle concurrent requests in
the single process. Scale by running more containers.

### 4. HTTPS

Browsers only allow geolocation (the Map tab's opt-in location) over HTTPS.
Managed hosts provide it; on your own server put nginx or Caddy in front.

---

## Security & privacy notes

- **Upload validation.** Extension and size (`MAX_CONTENT_LENGTH`) are checked,
  then Pillow verifies the bytes are a real image before anything else runs.
- **No trusted filenames.** A UUID4-based temp name plus `secure_filename()`
  prevents path traversal and filename collisions.
- **Content-addressed uploads.** Every upload is SHA-256 hashed; a repeated
  image reuses its existing `uploads` row.
- **Parameterized SQL only.** All database access goes through SQLAlchemy.
- **Photos are private unless shared.** Kept photos and heatmaps live outside
  the public `static/` folder, under keys that never contain user input, and are
  streamed only after an access check (owner, or a shared and unhidden scan),
  with `no-store` caching. Their metadata (EXIF, including GPS) is removed when
  they are kept.
- **Nothing left behind on failure.** Only a successful diagnosis keeps the photo
  and writes rows; rejections and errors delete the temporary file.
- **Accounts.** Passwords are hashed (Werkzeug scrypt); sessions use HttpOnly,
  SameSite cookies (Secure in production); CSRF tokens on every change request;
  sign-in rate limits; optional TOTP two-step sign-in with replay protection
  and hashed single-use recovery codes. MFA secrets are stored unencrypted in
  the database for now; encrypting them is on the roadmap.
- **No fake diagnoses in production.** The random demo classifier only runs when
  `ALLOW_MOCK` is on, which production forbids.
- **No file identity or exact location for others.** Nothing returns another
  person's filename, path, hash, email or exact coordinates; shared locations
  are rounded to `COORD_PRECISION` places. Your own scans keep full precision.
- **Abuse limits.** `/analyze` is rate-limited per IP; errors are JSON.
- **No silent substitution.** A predicted class missing from the disease table
  returns HTTP 500 `unknown_disease_id`, never another disease's advice.
- **Location is opt-in.** Coordinates are attached only while location tagging
  is on and are validated against WGS84 range.

---

## Troubleshooting

- **Predictions look random / "Demo classifier".** No trained model loaded, and
  `ALLOW_MOCK` is on (the development default). Put the weights in
  `models/weights/` (or run `scripts/fetch_weights.py`) and restart.
- **Scans return 503 `model_unavailable`.** Same cause in production, where the
  demo classifier is off. Check the startup log and `GET /healthz`.
- **Container exits at start with "missing".** The weights are not in the image
  and `WEIGHTS_BASE_URL` is unset or wrong.
- **`Database tables are missing`.** Run `flask --app manage db upgrade`.
- **Grad-CAM overlay is missing.** Grad-CAM is intentionally non-fatal: if a
  model's target layer cannot be found it is skipped and classification still
  works. Check the startup log for the reason.
- **Every real rice image gets rejected as OOD.** The threshold is too strict;
  rebuild with a lower `--threshold_percentile`, or delete the model's
  `*_ood_detector.pkl` to disable its gate temporarily.
- **TensorFlow won't use the GPU.** TensorFlow 2.10 needs CUDA 11.2 and cuDNN
  8.1; in conda, `conda install -c conda-forge cudatoolkit=11.2 cudnn=8.1`.
