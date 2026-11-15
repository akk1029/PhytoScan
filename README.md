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
- **Mock fallback.** If no trained model is present, the app runs with a random
  "mock" classifier so the UI and database layer can be developed and tested
  without a GPU or trained weights.

**Security & database layer**

- **SQLite persistence** for uploads, scans, disease reference data, and food
  security statistics.
- **SHA-256 hashing and deduplication** — identical re-uploads reuse the
  existing database record instead of storing the same image twice.
- **Parameterized queries throughout** — no string-built SQL anywhere, so the
  data layer is not exposed to SQL injection.
- **Filename sanitization** — uploaded filenames are never trusted; a UUID4 temp
  name plus `secure_filename()` prevents path traversal.
- **Zero-footprint storage** — the uploaded image is deleted from disk the
  moment inference finishes. Only the hash and scan metadata persist; the photo
  itself does not linger on the server. OOD-rejected images are deleted too and
  never enter the scan history.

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
├── app.py                     # Flask backend: routes, upload handling, orchestration
├── rice_common.py             # Shared class map + data pipeline (used by both trainers)
├── train_rice_vgg16.py        # Train the VGG16 classifier (two-phase fine-tuning)
├── train_rice_baseline.py     # Train an alternative model to compare against it
├── benchmark_models.py        # Evaluate every trained model on the same test set
├── build_ood_detector.py      # Build the PCA + GMM OOD detector (run after training)
├── requirements.txt
│
├── models/
│   ├── model_loader.py        # Inference pipeline: OOD gate, classify, Grad-CAM, top-3
│   └── weights/               # Trained artifacts live here
│       ├── rice_vgg16.keras           # (produced by training — not always committed)
│       ├── rice_class_indices.json    # class index → disease_id map
│       ├── rice_ood_detector.pkl      # (produced by build_ood_detector.py)
│       ├── rice_ood_config.json       # human-readable OOD summary
│       └── rice_metadata.json         # training run metadata (accuracy, epochs, etc.)
│
├── database/
│   ├── db.py                  # SQLite connection, schema init, query helpers
│   ├── schema.sql             # Tables: uploads, scans, diseases, food_security
│   └── phytoscan.db           # (created + seeded automatically on first run)
│
├── data/
│   └── disease_db.json        # Seed data: disease reference + food-security stats
│
├── templates/
│   └── index.html             # Single-page UI (upload, Grad-CAM overlay, charts)
│
└── rice_dataset/              # Training data (train/ and test/, one folder per class)
    ├── train/<class>/...
    └── test/<class>/...
```

---

## Quick start (running the app)

Requires **Python 3.10+**.

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run the app
python app.py
```

Then open **http://localhost:5000**.

On first run:

- The SQLite database (`database/phytoscan.db`) is created and seeded
  automatically from `data/disease_db.json`. Delete that file any time you want
  a completely fresh database.
- Model weights are **not tracked in git** (`rice_vgg16.keras` is ~115 MB, and
  `.gitignore` excludes `*.keras`, `*.h5`, and `*.pkl`). Supply them out of band
  — see [Deployment](#deployment). The small JSON artifacts, including the class
  map, *are* tracked so they stay in sync with the code that reads them.
- The app looks for trained model artifacts in `models/weights/`:
  - `rice_vgg16.keras`
  - `rice_class_indices.json`
  - `rice_ood_detector.pkl` (built by `build_ood_detector.py`)
- **If those files are missing, the app still runs** using the mock classifier
  (random predictions). This lets you exercise the UI and database layer without
  a trained model. To get real predictions, [train the model](#training-the-model)
  and [build the OOD detector](#building-the-ood-detector).

---

## App navigation

The UI is a single page with five views, switched by the bottom navigation bar
and addressable by URL fragment (`/#home`, `/#detect`, `/#map`, `/#alerts`,
`/#profile`).

| View | What it shows | Backed by |
| ---- | ------------- | --------- |
| **Home** | Scan and upload totals, most-detected diseases, five most recent scans | `/stats`, `/history` |
| **Detect** | The upload to diagnosis flow: Grad-CAM, top-3, treatment, charts | `/analyze` |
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

## HTTP API

| Method | Endpoint    | Description                                                        |
| ------ | ----------- | ----------------------------------------------------------------- |
| `GET`  | `/`         | Serves the single-page UI.                                        |
| `POST` | `/analyze`  | Upload an image (`image` field, `multipart/form-data`), get a diagnosis with Grad-CAM overlay, top-3, and OOD check. Optional `model` field selects an architecture; optional `latitude`/`longitude` tag the scan for the Map view. |
| `GET`  | `/history`  | Recent scans joined with upload metadata, including decoded `top3` and any opt-in coordinates. Query: `?limit=N` (max 200). |
| `GET`  | `/stats`    | Summary stats (total scans, total uploads, top diseases).         |
| `GET`  | `/models`   | Every trained model currently loaded, for the UI's model selector. Empty when only the mock classifier is available. |
| `GET`  | `/model-comparison` | Head-to-head benchmark results written by `benchmark_models.py`, or `available: false` if none has been run. |
| `GET`  | `/model-info` | What is actually loaded: trained model vs mock, training metadata, OOD gate configuration. Backs the Profile view. |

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
  > diagnosed each disease — not an epidemiological prevalence rate. It was
  > previously named `prevalence` and rendered on a fixed 0–60 axis labelled
  > "%", which made "diagnosed twice" read as "2% of fields affected". An empty
  > scan history now yields an empty object and an empty state in the UI,
  > rather than the random numbers the old fallback invented.
- **422** — `ood_rejected`: the image doesn't look like a rice leaf. Includes a
  `rice_score` (0–100 similarity).
- **400** — bad request (no file, unsupported crop, invalid file type).
- **500** — upload or classification error, or `unknown_disease_id` when the
  model predicts a class that is missing from the disease reference table. The
  server never substitutes another disease's record in that case.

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

The development server (`python app.py`) runs with `debug=True` and is **not
suitable for production**. For a real deployment:

### 1. Run behind a production WSGI server

```bash
pip install gunicorn   # Linux/macOS
gunicorn --workers 2 --threads 4 --timeout 120 --bind 0.0.0.0:5000 app:app
```

> On Windows, use `waitress` instead of gunicorn:
> `pip install waitress && waitress-serve --port=5000 app:app`

Because inference is CPU/GPU-heavy and can take a second or more per request,
keep the worker count modest and rely on threads, or scale horizontally behind a
load balancer. The `--timeout` should comfortably exceed worst-case inference
time.

### 2. Provide the trained artifacts

Ensure `models/weights/` contains `rice_vgg16.keras`,
`rice_class_indices.json`, and `rice_ood_detector.pkl` on the deployment host.
These are typically large — ship them via your artifact store / release pipeline
rather than committing them to git.

### 3. Reverse proxy & TLS

Put nginx (or your cloud load balancer) in front to terminate TLS, serve static
assets, and enforce upload size limits at the edge (Flask already caps at 16 MB
via `MAX_CONTENT_LENGTH`, but enforcing it at the proxy too avoids buffering huge
bodies).

### 4. Persistent storage

- `database/phytoscan.db` must live on a **persistent volume** — on ephemeral
  container filesystems it would be wiped on restart. The database uses SQLite in
  WAL mode; for higher write concurrency, migrate the query helpers in
  `database/db.py` to PostgreSQL (all access already goes through parameterized
  queries, so the SQL is portable).
- `static/uploads/` is used only transiently — files are deleted immediately
  after inference — but the directory must exist and be writable (it is created
  automatically at startup).

### 5. Container sketch

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY . .
EXPOSE 5000
CMD ["gunicorn", "--workers", "2", "--threads", "4", "--timeout", "120", \
     "--bind", "0.0.0.0:5000", "app:app"]
```

Mount `database/` and `models/weights/` as volumes so the database persists and
the (large) model weights are supplied at runtime rather than baked into the
image.

---

## Security & privacy notes

- **Upload validation.** Extension and size (`MAX_CONTENT_LENGTH`) are checked
  before the file touches disk.
- **No trusted filenames.** A UUID4-based temp name plus `secure_filename()`
  prevents path traversal and filename collisions.
- **Content-addressed dedup.** Every upload is SHA-256 hashed; duplicate uploads
  reuse the existing DB record instead of storing the same image twice.
- **Parameterized SQL only.** All database access in `database/db.py` uses bound
  parameters — no string-built SQL anywhere.
- **Zero-footprint storage.** Images are deleted from disk immediately after
  inference. Only the hash and scan metadata persist — not the image itself.
- **OOD rejection before persistence.** Rejected (non-rice) images are caught
  before any `scans` row is written and are deleted from disk, so they never
  pollute the scan history or linger on the server.
- **Cleanup on every exit path.** Success, OOD rejection, and classification
  error all route through `delete_upload_file()`, so a failed request cannot
  leave the photo behind.
- **No silent substitution.** If the model predicts a class the disease table
  does not contain, `/analyze` returns HTTP 500 `unknown_disease_id` rather than
  falling back to some other disease's name, symptoms, and treatment.
- **Location is opt-in and coarse.** Coordinates are attached only while the
  user has enabled location tagging, are validated against WGS84 range, and are
  stored on the scan record alone.

---

## Troubleshooting

- **App says "mock fallback" / predictions look random.** The trained model
  files are missing from `models/weights/`. Train the model and build the OOD
  detector (see above), or copy the artifacts into place.
- **Grad-CAM overlay is missing.** Grad-CAM is intentionally non-fatal: if the
  loaded model doesn't expose the expected nested `vgg16` sub-model /
  `block5_conv3` layer, it is skipped and classification still works. Check the
  startup log for the reason.
- **Every real rice image gets rejected as OOD.** Your OOD threshold is too
  strict — rebuild with a lower `--threshold_percentile`, or delete
  `rice_ood_detector.pkl` to disable the gate temporarily.
- **`No disease data found in database`.** The seed step failed — confirm
  `data/disease_db.json` exists, then delete `database/phytoscan.db` and restart
  to re-seed.
- **TensorFlow won't use the GPU.** Verify your CUDA/cuDNN install and that
  `tensorflow[and-cuda]` is installed; the training script prints the number of
  detected GPUs at startup.
