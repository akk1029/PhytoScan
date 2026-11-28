# PhytoScan — Future Plan

An inventory of what is **not built**, what is **left over**, and what is
**undecided** in the current codebase, the work needed to **host the site
publicly**, and the **roadmap** to accounts, sharing and context-aware advice.
Last checked against the code on **2026-11-28**.

Status legend: 🔴 broken / blocks hosting · 🟠 not built · 🟡 leftover / dead weight · 🔵 undecided · ✅ resolved

**Where things stand:** phases 0 to 4 are built. On top of the hosting
foundation (config, migrations, pinned dependencies, Dockerfile, health check,
rate limits, CI), people now have accounts with optional two-step sign-in,
verified professional roles, a private history that keeps each scan's photo
and heatmap, and can share scans with a community feed, a shared map,
reporting with moderation, private or public notes on scans, and advice
quoted from IRRI compared with the local weather. Before a public deploy: run the Docker image once
(Docker Desktop's VM would not start on this machine), give kept photos a
persistent home on the host, set up real email, and fix or hide ResNet50's
leaky rice check.

---

## Roadmap

The plan agreed on 2026-11-28. Each phase ships something usable; hosting can
start after phase 1.

| Phase | What users get | Status |
| --- | --- | --- |
| **0. Foundation** | Nothing visible; makes hosting possible | ✅ built 2026-11-28 (Docker run unverified locally) |
| **1. Accounts + private history** | Sign up and sign in, MFA, roles, see and reopen your own scans **with their photos** | ✅ built 2026-11-28 |
| **2. Sharing + public feed** | Share per scan (with an account default); a community feed; the map shows everyone's shared scans; reports and moderation | ✅ built 2026-11-28 |
| **3. Notes** | Notes on your own scans, private or public, and on other people's public scans | ✅ built 2026-11-28 |
| **4. Context-aware advice** | Weather- and location-based disease risk, treatment timing, all from cited sources | ✅ built 2026-11-28 (preview until reviewed) |
| **5. Personalisation** | A field profile (location, variety, growth stage) shaping advice; nearby-outbreak alerts | 🟠 next |
| **Later: alert follow-up** | Mark an alert as solved (or "treated, watching"), with the date and what worked, so Alerts shows only what still needs attention | 🔵 idea, 2026-11-28 |

### Decisions made (2026-11-28)

- **Keep the photos.** Scans keep their image so history and shared posts can
  show it. This replaces zero-footprint storage, so it ships with phase 1, when
  every photo has an owner and access control. Needs file storage: a local
  volume first, S3-compatible object storage (Cloudflare R2, Backblaze B2) when
  hosted.
- **Notes everywhere.** People can write notes on their own scans (private or
  public) and on other people's public scans. Notes on public posts are a
  community feature, so phase 3 needs report-and-hide moderation.
- **Sign-in should be quick, and cost nothing.**
  - Email + password, with email verification and password reset.
  - Email sending through a **free tier**: Brevo (~300/day), Resend (~100/day)
    or Gmail SMTP with an app password. It's a setting, so switching providers
    needs no code change; in development, emails print to the console.
  - **Optional MFA with authenticator apps** (Google Authenticator, Microsoft
    Authenticator) via TOTP (`pyotp`), plus one-time recovery codes. No cost.
  - "Sign in with Google" can be added for one-tap sign-in (also free).
- **Roles to help the community.** Farmer (self-selected), plus professional
  roles such as agronomist, extension officer and researcher. **Professional
  roles are verified by an admin** before their badge shows, so nobody can claim
  expertise to give bad advice. Admin and moderator roles run verification and
  moderation.
- **Advice from academic and government sources only.** Phase 4 rules are
  written as tables in the codebase, each citing its source: IRRI Rice
  Knowledge Bank, FAO, national agriculture departments, peer-reviewed papers.
  Weather from Open-Meteo (free, no API key). Chemical product names only with
  a "check local registration" note, because approvals differ by country. A
  person with agronomy knowledge should review the tables before launch.

### Phase 1: what was built (2026-11-28)

- **Accounts** (`auth.py`): sign-up, sign-in with "keep me signed in" (30
  days), sign-out; email confirmation and password-reset links (3 days and 1
  hour; reset links work once); change password; one generic answer for a
  wrong email or password; sign-in rate limits.
- **Two-step sign-in:** TOTP from any authenticator app, set up from a QR code;
  a code can't be reused; 10 hashed, single-use recovery codes.
- **Roles:** farmer by default; agronomist, extension officer and researcher
  are requested with evidence and approved by an admin (Profile → Role
  requests). `flask --app manage make-admin EMAIL` creates the first admin.
- **Kept photos and heatmaps** (`storage.py`): stored under `PHOTO_DIR`
  outside `static/`, keyed by owner, streamed only to the owner. Only a
  successful diagnosis keeps anything.
- **Private history:** Home, Map, Alerts and stats show only your scans; any
  scan opens a detail view with its photo, heatmap, diagnosis and advice, and
  can be deleted (with its photo).
- **Your data:** export as JSON; delete the account and everything in it.
- **Security:** CSRF on every change request, HttpOnly/SameSite cookies
  (Secure in production).
- **Email:** `mailer.py` with a console backend for development and SMTP for
  hosting (free-tier settings in `.env.example`).
- **Tests:** 40 (24 new for accounts), plus a 12-step browser check of sign-up →
  scan → saved scan → profile → MFA setup → sign-out → sign-in.
- A test caught a real bug before it shipped: sign-out cleared the session after
  Flask-Login marked the remember-me cookie for removal, so the cookie signed
  the person straight back in. Fixed in `auth.py`.

### Phase 1 follow-ups

- 🟠 **Encrypt MFA secrets** at rest (they are plain text in the database).
- 🟠 **Change email address** (with confirmation of the new one).
- 🟠 **Sign out other devices** (revoke remember-me sessions).
- 🟠 **S3-compatible photo storage** (Cloudflare R2, Backblaze B2) for hosts
  without a persistent disk; `storage.py` keeps the interface small for it.
- 🔵 **"Sign in with Google"** for one-tap sign-in.
- 🔵 **Should unconfirmed accounts be limited?** Today they can scan; phase 2
  should require a confirmed email to share publicly.

### Phase 2: what was built (2026-11-28)

- **Sharing** (`community.py`): a per-scan switch on the result and the scan's
  page, and an account default in Profile. Sharing needs a confirmed email.
- **What others see:** photo, heatmap, diagnosis and advice, the author's name
  and verified badge, and a location rounded to about 1 km. Never the exact
  location, email or filename.
- **Photo metadata stripped** on save (EXIF, including the GPS position phones
  add), with the orientation applied so pictures stay upright.
- **Community feed** (Home → Community) with paging, and a **shared map**: your
  scans as solid markers, others' as ringed markers, with a legend.
- **Reports and moderation:** one report per person per scan with a reason;
  3 reports (`AUTO_HIDE_REPORTS`) hide a post until a moderator keeps or hides
  it; moderators see reported shared posts but never private scans.
  `flask --app manage make-moderator EMAIL`.
- **Tests:** 50 (10 new), plus a 15-step two-person browser check: A confirms
  the email by the real link, scans with a location and shares; B sees it in
  the feed, opens it, sees only the rounded location, reports it and finds it
  on the map.
- **Bug found and fixed:** running migrations at startup let Alembic reset the
  app's logging, which hid the development-mode emails (so nobody could
  confirm an email locally) and the app's own error logs.

### Phase 2 follow-ups

- 🟠 **Tell the owner when a moderator hides their scan** (needs notifications).
- 🟠 **Blocking or muting** another person.
- 🔵 **Should shared scans be visible without signing in?** Today the feed and
  shared scans need an account, which limits scraping.
- 🔵 **Map clustering** once there are many shared scans in one area.

### Phase 3: what was built (2026-11-28)

- **Notes** (`notes.py`): owners write private ("Only me") or public notes on
  their own scans; anyone with a confirmed email writes public notes on shared
  scans; verified professionals' notes carry their badge.
- **Edit** (author) and **delete** (author, scan owner, moderator); an
  "edited" marker; private notes are dashed and labelled "Only you".
- **Reporting:** one report per person per note; `AUTO_HIDE_REPORTS` hides it
  until a moderator decides; reported notes appear in the same moderation
  queue as scans, decided separately from the scan they sit on. A hidden note
  stays visible to its author, marked as hidden.
- **Feed cards** show the public note count; notes are in the data export and
  are deleted with the account.
- **Tests:** 58 (8 new), plus a 14-step two-person browser check of private
  and public notes, editing, reporting rights and owner deletion.

### Phase 3 follow-ups

- 🟠 **Tell people when someone notes on their scan** (needs notifications;
  combine with the "your scan was hidden" message from phase 2).
- 🔵 **Replies or threads** under a note, if conversations grow.
- 🔵 **"Helpful" marks** on notes, so good advice rises.

### Phase 4: what was built (2026-11-28)

- **Sources first:** `data/advice_sources.json` holds the conditions and
  management for all 9 conditions, quoted word for word from IRRI's Rice
  Knowledge Bank fact sheets (retrieved 2026-11-28, with URLs and content
  experts). All 90 quoted fragments were checked mechanically against the
  downloaded pages.
- **Numbers only where IRRI gives them:** bacterial blight (25–34 °C, humidity
  above 70%), sheath blight (28–32 °C, canopy humidity 85–100%), brown spot
  (16–36 °C, humidity 86–100%, leaves wet 8–24 h), narrow brown spot (25–28 °C).
  Blast, leaf scald and rice hispa are described in words, so the app shows
  the weather and makes no judgement. Tungro is driven by leafhoppers, not a
  weather range.
- **Weather** (`weather.py`): Open-Meteo, past 7 and next 7 days, locations
  rounded to about 1 km, cached for an hour, failures reported plainly.
- **Advice screen** on results and saved scans: "Preview" label, management
  steps non-chemical first with a registration note, IRRI quotes next to the
  weather for each condition (day counts, no charts; the 2026-11-28
  review dropped all graphs as they repeated the text), nearby shared scans, and the citation.
- **Unsourced advice removed:** the old seed data recommended an antibiotic
  spray (streptomycin with tetracycline) for bacterial blight, which IRRI does
  not. The old lists are no longer shown or served; a test keeps antibiotics
  out of the sourced file.
- **Tests:** 69 (11 new, weather replaced by synthetic data), plus a 10-step
  browser check against the live weather service.

### Phase 4 follow-ups

- 🔴 **Agronomist review** of `data/advice_sources.json`, then set
  `review_status` to `reviewed`. Until then the advice stays a preview.
- 🟠 **National sources** next to IRRI (your country's agriculture
  department), especially for which chemicals are registered.
- 🟠 **Retire the old seed lists** in `data/disease_db.json` (they are no
  longer used, but still in the file).
- 🟠 **Re-check the sources yearly**; the file records the retrieval date.
- 🔵 **Open-Meteo for a commercial site** needs their paid plan.

### Phase 5 plan (next): personalisation

1. A **field profile**: location (saved once instead of per scan), variety,
   planting date, and so the current growth stage.
2. Use the stage in advice: IRRI's "when it matters" quotes become "this
   matters now" or "later in the season".
3. **Nearby-outbreak alerts:** tell someone when shared scans of a condition
   appear within a distance of their field.
4. **Alert follow-up** (from 2026-11-28): mark an alert as solved or "treated,
   watching", with the date and what was done.

---

## Hosting checklist

### Done in phase 0 (2026-11-28)

1. ✅ **Pinned versions.** `requirements-deploy.txt` pins the exact runtime set
   (Flask 2.3.3, scikit-learn 1.7.2, numpy 1.26.4, …); Docker installs
   `tensorflow-cpu==2.10.1`; `requirements.txt` adds TensorFlow 2.10 for local
   GPU work.
2. ✅ **No fake diagnoses in production.** The random demo classifier only runs
   with `ALLOW_MOCK` on, which defaults to off in production; scans return 503.
3. ✅ **`/history` scrubbed.** No filenames, paths or hashes; coordinates rounded
   to 2 places (~1 km); the map's zoom is capped to match.
4. ✅ **Production server.** `wsgi.py` + `gunicorn.conf.py` (one worker, four
   threads); debug is impossible in production; `SECRET_KEY` is required.
5. ✅ **Rate limits.** Flask-Limiter: `/analyze` 10/minute and 100/day per IP,
   proxy-aware (`TRUSTED_PROXIES`).
6. ✅ **JSON errors.** 400/404/413/429/500/503 are all JSON, and the UI shows the
   message under the Analyze button instead of a browser alert.
7. ✅ **Weight delivery.** `models/weights/manifest.json` records SHA-256 of all
   8 runtime files; `scripts/fetch_weights.py` downloads missing ones from
   `WEIGHTS_BASE_URL` and refuses corrupted ones.
8. ✅ **Dockerfile, `.dockerignore`, entrypoint** (weights → migrations →
   gunicorn), health check. The image excludes local data, the design skills
   and training checkpoints.
11. ✅ **Configuration from environment variables** (`config.py`, `.env.example`).
12. ✅ **`/healthz`** for host readiness checks.
14. ✅ **Tests and CI.** 16 pytest tests (no TensorFlow needed);
    `.github/workflows/ci.yml` runs them on SQLite **and Postgres**, then builds
    the Docker image and checks it refuses to start without weights.

### Still to do before going public

- 🔴 **Build and run the Docker image once.** It has not been run yet: Docker
  Desktop's Linux VM did not start on this machine (stuck at "waiting for init
  control API"). Either fix Docker Desktop (restart it, or run `wsl --update`)
  and run `docker build -t phytoscan .`, or push and let CI build it. The key
  check is that `tensorflow-cpu==2.10.1` on Linux loads all four models.
- 🔴 **10. Fix or hide ResNet50's leaky gate.** It accepts about half of
  chart- and screenshot-style images. Build the shared "is this rice?" gate
  (§4), or set `ENABLED_MODELS` without `resnet50` on the public site.
- 🟠 **9. HTTPS.** Provided by every managed host; needed for the Map tab's
  location.
- 🟠 **13. Persistence.** Use Postgres (`DATABASE_URL`) on the host. Free
  managed options: Neon, Supabase. With photos kept (phase 1), object storage
  too.
- 🟠 **15. Privacy and disclaimer pages.** Required once accounts and photos
  exist: what is stored, who sees it, how to delete it, and that advice is not
  professional guidance.
- 🟡 **16. Favicon and share image.**
- 🟡 **17. Map tiles.** OSM's public tiles are fine for light traffic; heavier
  use needs MapTiler or Stadia (free tiers).
- 🟡 **18. CDN dependencies.** Optionally add Subresource Integrity hashes.

### Choosing a host

Accounts mean data must survive restarts, so the setup is **a container host
plus managed Postgres** (plus object storage once photos are kept).

| Option | Fits because | Watch out for |
| --- | --- | --- |
| **Hugging Face Spaces** (Docker) + Neon/Supabase Postgres | Free CPU tier with generous RAM, made for ML demos | Sleeps when idle; its disk resets, so photos need object storage |
| **Google Cloud Run** + Cloud SQL or Neon | Runs the image, scales to zero, HTTPS included | Cold starts reload the models |
| **Render / Railway** | Simple git-push deploys, managed Postgres | Need a 2 GB+ instance for several TF models |
| **A small VPS** with Docker | Persistent disk for SQLite or Postgres and photos | You run HTTPS, updates and backups |

Check each provider's current limits before deciding; free tiers change often.

---

## Changes since the last update

### 2026-11-28 — Phase 0: foundation (commit `207f60d`)
- **Config layer** (`config.py`, `.env.example`): every setting from
  environment variables; production refuses unsafe settings.
- **Database:** SQLAlchemy models (`database/models.py`) and Alembic migrations
  (`migrations/`), running on SQLite and Postgres. `schema.sql` is gone. Local
  data moved from `database/phytoscan.db` to `database/app.db` with
  `flask --app manage import-legacy-db` (all 18 scans identical; the old file
  is kept as a backup).
- **App factory** (`create_app`), `wsgi.py`, `manage.py`, `gunicorn.conf.py`.
- **Hosting blockers 1–8, 11, 12, 14** done (see the checklist).
- **Orphan upload rows fixed:** a rejected or failed scan now removes its new
  `uploads` row as well as the file.
- **Upload check:** Pillow verifies the bytes are an image before analysis.
- **Map:** grey base map so disease markers stand out; solid markers with a
  white outline; zoom capped to the 1 km coordinate precision.
- New libraries installed in `phytoscan_gpu`: Flask-SQLAlchemy, Flask-Migrate,
  Flask-Limiter, psycopg, python-dotenv, pytest. TensorFlow was untouched.

### 2026-11-27 — Interface restyle (commit `7ff1841`)
- **Look:** kept the original green & white theme (solid green header) and moved
  to one quieter type system: Host Grotesk for text, JetBrains Mono for numbers.
  Sentence case everywhere, no tracked capitals, nothing under 13px, emojis
  replaced with Phosphor icons.
- **Buttons by importance:** one filled main button per view.
  - Scan: photo → model dropdown → **Analyze leaf**. After a result, **Scan
    another leaf** is the main button, **Try another model** the secondary one,
    and Analyze steps down to a secondary style.
  - Home: **Scan a leaf** at the top.
  - Bottom nav: Scan is the raised centre tab.
  - Not-rice dialog: **Choose another photo** opens the file picker.
- **Results order:** diagnosis → what to do (treatment, prevention) → where the
  model looked (Grad-CAM) → reliability → food security → charts. The duplicated
  alert banner is gone.
- **Model selector** is a compact dropdown instead of four large cards. The
  header shows the selected model instead of a hardcoded "VGG16".
- **Copy:** plainer headings and buttons; the design skill's copy linter passes
  with no failures or warnings.
- **Small fixes:** "Medium to High" scans now get the amber marker; on phones
  the main button no longer hides behind the bottom nav after a photo is chosen.
- Checked in headless Chrome at 390 px and 1280 px with real scans: no
  horizontal scroll, no script errors.
- Design skills (taste-skill and classics) are installed under `.claude/skills/`
  and gitignored. Node.js 22+ and ffmpeg were installed for them.

### 2026-11-15 — Models and OOD gate (commit `4fd1f92`)
- Trained ResNet50, MobileNetV2 and a from-scratch CNN on the same pipeline as
  VGG16 and benchmarked all four on the same 3,422 test images. Result: ResNet50
  leads (98.22% accuracy, macro F1 0.983); VGG16 95.35%. VGG16 is **not** the
  most accurate model here.
- Rebuilt the OOD detectors with held-out calibration (see §4).

### 2026-09-06 — First cleanup
- **§0 Class-ID mismatch** fixed at the source, in the artifacts and the UI; the
  silent fallback now returns HTTP 500 `unknown_disease_id`.
- **§1 Bottom navigation** built: Home, Detect, Map, Alerts, Profile, each backed
  by a real endpoint; `/model-info` added; `top3_json` returned by `/history`.
- **§2 Version control** initialized, pushed to GitHub.
- **§3** upload files deleted on every exit path; the prevalence chart is
  relabelled as detection counts (option A).
- **§4 Model versioning / A-B:** model registry, UI selector, per-scan model
  record, `benchmark_models.py`, Profile comparison table.

---

## 1. Application features

### ✅ Bottom navigation, `/history` and `/stats` in the UI, `top3_json` read back
Done on 2026-09-06; see the log above.

### 🟠 No single-scan retrieval endpoint
`DBHelper.get_scan_by_id()` ([db.py](database/db.py)) is still called by nothing,
and there is no `GET /scan/<id>` route, although `/analyze` returns a `scan_id`.
Useful later for a shareable result link. If built for a public site, it needs
the same scrubbing as `/history`.

### 🟠 Real regional prevalence (option C)
Researched in [PREVALENCE_DATA_SOURCES.md](PREVALENCE_DATA_SOURCES.md), not built.

### 🟠 No multi-crop support
Still rice only (`VALID_CROPS = {"rice"}`). Undecided whether multi-crop is a goal.

---

## 2. Production readiness

Hosting-critical items are in the checklist above. What remains here:

### 🟠 No authentication or authorization
Planned as phase 1 (see the roadmap): email + password, optional TOTP MFA,
verified professional roles.

### 🟡 Tests: the web layer is covered, the model path is not
16 tests cover config safety, history scrubbing, JSON errors, rate limits,
upload validation and seeding. Not covered yet: real model inference, the OOD
gate and Grad-CAM (they need the weights; an opt-in test that loads them would
help), and linting.

### ✅ PostgreSQL path
Done 2026-11-28: SQLAlchemy + Alembic, with `DATABASE_URL` choosing the
database. CI runs the tests on Postgres 16. Not yet run against a hosted
Postgres.

### ✅ Version control
Repository at github.com/akk1029/PhytoScan. Local `main` is **1 commit ahead**
(`4fd1f92`); the UI restyle and all of phase 0 are uncommitted.

---

## 3. Data correctness

### ✅ Prevalence chart labels and the random-number fallback
Resolved 2026-09-06.

### ✅ OOD-rejected uploads leave orphan `uploads` rows
Fixed 2026-11-28: every non-200 `/analyze` response removes a newly created
upload row along with the file. Older orphan rows were imported as they were.

### 🟡 `uploads.filepath` always points at a deleted file
No longer returned by the API (2026-11-28). The column becomes meaningful again
in phase 1, when photos are kept.

### 🔵 Deduplication doesn't avoid writing the file
Still open; the README still claims it avoids "storing the same image twice".
Since every file is deleted after inference anyway, decide what dedup is for.

### ✅ Mock classifier returns a 1-item "top3"
Moot: the demo classifier is development-only now and cannot run in production.

### 🔵 Grad-CAM fallback shows the original twice
Partly addressed: the note now says "No heatmap for this model, so your photo is
shown twice". An explicit empty state would still be clearer. All four current
models support Grad-CAM, so this only appears in mock mode.

---

## 4. ML pipeline

### ✅ OOD threshold percentile
Resolved 2026-11-15. Thresholds are set on the held-out validation split at p5.
Real test rice let through rose from 74–92% to about 97% on the rebuilt
detectors.

### 🟡 OOD gate: two real weaknesses remain
- **ResNet50's gate is leaky.** About half of chart-style images pass. Candidate
  fix: a **shared "is this rice?" gate** using the simple CNN's backbone detector
  (AUROC 0.995) in front of every model. This is hosting item 10.
- **All detectors reject most real-world rice photos** (36–64% let through).
  They learned "looks like the Kaggle dataset", not "is rice". Fixing it needs
  more varied rice photos in training, not a threshold change. On a public site
  this will be the most common complaint; consider saying so in the upload
  guidelines.
- The non-rice evaluation set is small (54 images) and should grow.

### 🟡 Affected-area estimate is an unvalidated heuristic
Unchanged: hardcoded RGB thresholds, not background-aware. The UI labels it
"Estimated affected area"; validate it or replace it with segmentation.

### 🔵 Confidence is uncalibrated
Unchanged. Scans still show 100.0% confidence. Temperature scaling on the
validation split is a small, well-understood fix.

### 🔵 VGG16 trained on [0,1] inputs, not its canonical preprocessing
The other pretrained models use their own preprocessing; VGG16 does not, which
may understate it in the comparison. Retraining takes about 3 hours.

### 🟠 Models load at import into one process
Now four models. See hosting item 4 (one worker) and decision C (how many to
serve). Thread safety of sharing the TF models across gunicorn threads is
untested; include concurrent requests in the CI smoke test.

---

## 5. Leftovers

### 🟡 Phase checkpoints are back (~330 MB)
Training the baselines recreated six `*_phase1_best.keras` /
`*_phase2_best.keras` files (ResNet50 97 + 165 MB, MobileNetV2 13 + 24 MB,
simple CNN 15 + 15 MB). The app never loads them. Delete them, or at least keep
them out of the Docker image.

### 🟡 `rice_dataset/` is documented but not in the repo
Retraining and rebuilding the OOD detectors need the Kaggle dataset downloaded
separately; there is no download script.

### ✅ `test.py`, the duplicate `.h5`, the first VGG16 checkpoints, `.venv`/`__pycache__` handling, the missing `crop` field
Resolved 2026-09-06.

---

## 6. Documentation drift

Fixed on 2026-11-28: the requirements pins, the container sketch (now a real
Dockerfile), the gunicorn worker advice, the dedup and "rejected images"
claims, the weights note, the "connection pool" docstring, and the project
layout. Still open:

| Claim | Location | Reality |
| --- | --- | --- |
| `rice_dataset/` in the project layout | [README.md](README.md) | downloaded separately; no download script |
| UI described with the old layout | [README.md](README.md) § App navigation | needs a pass for the restyle (results order, model dropdown) |
| Grad-CAM described as "over VGG16's last convolutional layer" | [README.md](README.md) § Features | each model has its own target layer now |

---

## Suggested order of work

1. **Commit and push** `4fd1f92`, the restyle and phase 0. The push also runs
   CI, which builds the Docker image this machine could not.
2. **Run the Docker image once** (here, after fixing Docker Desktop, or from CI)
   and measure memory and cold-start time with all four models.
3. **Decide** whether ResNet50 is public before the shared rice check exists.
4. **Phase 1: accounts, MFA, roles, photos, private history.**
5. **Deploy** (container host + managed Postgres + object storage).
6. **Phases 2–3: sharing, public feed, map of shared scans, notes, moderation.**
7. **Phase 4: weather- and location-based advice from cited sources**, reviewed
   by someone with agronomy knowledge.
8. **Phase 5: field profiles and nearby-outbreak alerts.**
9. Ongoing: the shared OOD gate, more varied training photos, confidence
   calibration, segmentation-based affected area, real regional prevalence.
