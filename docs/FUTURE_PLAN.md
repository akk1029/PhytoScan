# PhytoScan — Future Plan

An inventory of what is **not built**, what is **left over**, and what is
**undecided** in the current codebase, the work needed to **host the site
publicly**, and the **roadmap** to accounts, sharing and context-aware advice.
Last checked against the code on **2026-11-28**.

Status legend: 🔴 broken / blocks hosting · 🟠 not built · 🟡 leftover / dead weight · 🔵 undecided · ✅ resolved

**Where things stand:** phases 0 to 5 and their follow-ups are built, and the
Docker image has been run. On top of the hosting
foundation (config, migrations, pinned dependencies, Dockerfile, health check,
rate limits, CI), people now have accounts with optional two-step sign-in,
verified professional roles, a private history that keeps each scan's photo
and heatmap, and can share scans with a community feed, a shared map,
reporting with moderation, private or public notes on scans, advice
quoted from IRRI compared with the local weather, private fields whose growth
stage shapes that advice, alerts when a disease is shared near a field, and
follow-up (treated, watching, solved) on their own serious results, plus
notifications, blocking, replies, Google sign-in and Malaysia's national
advice. Before a public deploy: get the advice reviewed by an agronomist and
DOA Malaysia's permission, choose a host with HTTPS, Postgres and photo
storage, and set up real email.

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
| **5. Personalisation** | A field profile (location, variety, growth stage) shaping advice; nearby-outbreak alerts; alert follow-up (solved, or "treated, watching", with what was done) | ✅ built 2026-11-28 |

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

- ✅ **MFA secrets encrypted at rest** (2026-11-28, `secretbox.py`; old plain
  secrets upgrade on use or with `flask --app manage encrypt-mfa-secrets`).
- ✅ **Change email address**, confirmed by a link to the new address.
- ✅ **Sign out other devices** (a session version in every session and
  remember-me cookie); password changes and resets also sign others out.
- ✅ **S3-compatible photo storage** (`STORAGE_BACKEND=s3`: R2, B2, S3).
- ✅ **"Sign in with Google"**, built and tested; 🟠 needs a Google OAuth
  client ID and secret from you before it appears.
- ✅ **Unconfirmed accounts** can scan but not share, note on others' scans,
  ask for a professional role or get email summaries.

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

- ✅ **The owner is told when their scan is hidden**, with the reason.
- ✅ **Blocking** another person.
- ✅ **Map clustering.**
- ✅ **Shared scans need an account** (decided 2026-11-28): the feed, map,
  shared scans, photos, notes, advice and profile pictures all require
  signing in; a test checks every one of those routes.
- ✅ **Profile pictures** (2026-11-28), shown with shared scans and notes to
  signed-in people; moderators can remove one.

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

- ✅ **Told when someone notes on your scan or replies to you** (notifications,
  plus an optional daily email summary).
- ✅ **Replies** under public notes (one level).
- ✅ **"Helpful" marks** on notes.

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

- 🔴 **Agronomist review** of `data/advice_sources.json` and the national
  files, then set `review_status` to `reviewed`.
- 🔴 **Permission from Jabatan Pertanian Malaysia** before a public launch.
  The letter is ready: `docs/permission_request_DOA_Malaysia.md` (Malay and
  English; add your name and contact details).
- 🟠 **Thailand's terms of use**: check the Rice Department's terms for
  quoting its Rice Knowledge Bank before a public launch.
- ✅ **National sources: Malaysia** (DOA *Rice Check Padi* 2022) and
  **Thailand** (Rice Department Rice Knowledge Bank, pages published
  2026-01-07; 28 quotes checked).
- 🟠 **Philippines and Indonesia**: official sources exist (PhilRice's
  *Major diseases of the rice plant in the Philippines* and field guide;
  the Ministry of Agriculture's *Teknik mengendalikan hama dan penyakit
  tanaman padi*, Pertanian Press 2023), but both servers refuse automated
  downloads (connection refused; HTTP 403). Save the PDFs from a browser
  into the project and they can be added like Malaysia.
- 🟠 **Vietnam, Myanmar, Cambodia, Laos**: no national control guide found
  online. Vietnam's Plant Protection Department publishes seasonal notices
  with brand-name products, not a standing guide.
- ✅ **Interface in Bahasa Melayu** (`static/i18n/ms.json`, 583 strings
  and 67 patterns); quotes, names and note text stay as written.
  🟠 A native speaker should review the translation; a Thai interface would
  be `static/i18n/th.json`.
- ✅ **Old seed lists retired**; ✅ **yearly source check**.
- 🔵 **Open-Meteo for a commercial site** needs their paid plan.

### Phase 5: what was built (2026-11-28)

- **Fields** (`fields.py`, Profile → Your fields): name, variety, sowing date,
  days to harvest, location ("use where I am now" or typed), alert distance
  (5/10/25/50 km). Private to the owner; included in the data export and
  deleted with the account. Deleting a field keeps its scans.
- **Growth stage** (`growth.py`) from IRRI's "Growth stages of the rice plant"
  (eRice lesson 0.2, IRRI 2007): reproductive about 35 days, ripening about
  30 days, the vegetative stage taking the rest. IRRI's own IR64 (110 days,
  45 vegetative) and IR8 (130, 65) examples are a test. Quotes checked
  against the downloaded page.
- **Stage-aware advice:** pick a field when scanning, or link a scan later. The
  advice shows the stage with "matters now / still possible / matters later /
  main risk has passed", from `stage_reading` per disease, which is
  PhytoScan's reading of IRRI's "when it matters" sentence and is labelled so.
  A scan with no location of its own gets weather from its field (owner only).
- **Nearby-outbreak alerts:** shared scans of a disease by others within the
  field's distance over 14 days, grouped by disease, using the rounded map
  locations for distance. "I checked my field" with a note clears an alert
  until a newer case is shared.
- **Alert follow-up:** your High or Critical results can be marked "treated,
  watching" (still listed, off the badge) or "solved" with a note; solved and
  checked items go to a Done list and can be reopened or undone.
- **Tests:** 98 (29 new), plus a 22-step browser check with two accounts
  (neighbour shares, farmer gets the alert, checks it, scans with the field,
  follows up).

### Phase 5 follow-ups

- 🔴 **Agronomist review** also covers each disease's `stage_reading`.
- ✅ **Push notifications** (2026-11-28) on phones and computers, Web Push
  with end-to-end encryption, tested against the RFC 8291 example and
  delivered through Google's push service from a real browser. Needs
  `VAPID_PRIVATE_KEY` in production; iPhones need PhytoScan on the Home Screen.
- ✅ **Nearby alerts by email** in the daily summary.
- ✅ **Fields on the map**, ✅ **stages outside the tropics**,
  ✅ **season history**, ✅ **"found it"**.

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

- ✅ **Docker image built and run** (2026-11-28, Docker Desktop 29.5.3): every
  migration ran on a fresh database, three models loaded on Linux CPU
  (`tensorflow-cpu==2.10.1`), healthy 14 s after start, a real diagnosis with
  heatmap in 18 s (first call), about 710 MB idle and 1 GB after a scan. Image
  3.4 GB with the weights baked in. Fixed on the way: the unprivileged user
  could not create `storage/photos`.
- ✅ **ResNet50's leaky gate**: production leaves it out unless
  `ENABLED_MODELS` names it. 🟠 The shared "is this rice?" gate (§4) is still
  the real fix.
- 🟠 **HTTPS**: provided by every managed host; needed for the Map tab's
  location and secure cookies.
- 🟠 **Persistence**: Postgres (`DATABASE_URL`, e.g. Neon or Supabase free
  tiers) and either a persistent volume at `PHOTO_DIR` or a bucket
  (`STORAGE_BACKEND=s3` with R2 or B2).
- 🟠 **Real email**: SMTP settings (`.env.example`), then schedule
  `flask --app manage send-digests` daily.
- 🟠 **Set `MFA_ENCRYPTION_KEY`** once in production and keep it.
- 🔴 **Agronomist review and DOA permission** (see phase 4 follow-ups).
- ✅ **Privacy and terms page** at `/privacy` (what is stored, who sees it,
  services used, deletion, and that advice is not a professional diagnosis).
- ✅ **Favicon and share image** (`static/icons/`).
- ✅ **Map tiles** configurable (`MAP_TILE_URL`, `MAP_TILE_ATTRIBUTION`).
- ✅ **Subresource Integrity** on every CDN file except Google Fonts, whose CSS
  differs per browser.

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

### 2026-11-28 — Ready to host (private test)

- `fly.toml`: one always-on machine in Singapore, 2 GB, a volume at `/data`
  for the SQLite database and photos, `/healthz` check. Step-by-step guide in
  `docs/HOSTING.md`; `deploy/make_secrets.py` writes the keys file.
- **Invite-only sign-up:** `SIGNUP_ALLOWLIST` (addresses and `@domains`);
  email and Google sign-up both honour it, existing accounts always sign in.
- The container starts as root only to hand the mounted volume to the app
  user (uid 1000), then drops privileges.
- Rehearsed locally with production settings and a root-owned volume: the
  invite list blocked a stranger, an invited account signed up and scanned,
  and the account, scan and photo survived recreating the container.
- `docs/HOSTING.md` compares hosts. Free: your own PC behind a Cloudflare
  quick tunnel (`deploy/tunnel.env`, `make_secrets.py --tunnel`), or Oracle
  Always Free (ARM, untested). Paid: Fly.io, about US$13–14 a month. Ruled
  out: Hugging Face (SMTP blocked, PRO needed), Render and Koyeb free (512 MB,
  no persistent disk).
- `deploy/as-app.sh` runs admin commands as the app user, so a root shell
  cannot leave a database file the app cannot write.
- Local email now goes through Gmail (`.env`, an app password).
- Still to do after the first deploy: schedule `send-digests`, the launch
  blockers below (DOA permission, agronomist and Malay reviews).

### 2026-11-28 — Restructured the code (Clean Code)

- The web app moved into the `phytoscan/` package: `api/` (thin routes, one
  Blueprint per area), `services/` (the rules), `database/`, `ml/`, plus
  `factory.py`, `config.py`, `errors.py`, `http.py`, `cli.py`. Training moved
  to `training/`. Root keeps only entry points (`wsgi.py`, `manage.py`). **File paths in older entries below refer to the layout
  before this change** (for example `auth.py` is now `phytoscan/api/auth.py`,
  `phytoscan/api/account.py` and `phytoscan/services/accounts.py`).
- Services raise `ApiError` instead of returning error responses; the
  120-line scan route became `run_scan` and small named steps; long
  functions split (field validation, nearby outbreaks, seeding, the factory);
  duplicated helpers merged (`json_error`, `json_body`, `timestamp`,
  bounding boxes); dead code removed; private names no longer imported
  across modules; imports ordered.
- The project root holds only what tools expect there (README, Dockerfile,
  ignore files, `.env.example`) and the two entry points `wsgi.py` and
  `manage.py`. Run locally with `python -m phytoscan`; requirements live in
  `requirements/`, server settings in `deploy/`, plans and research in
  `docs/` (this file moved there).
- The 3,647-line `index.html` became a page shell, one template per screen,
  `static/css/app.css` and 17 feature scripts in `static/js/`, served with
  a version so browsers pick up changes.
- Behaviour unchanged: the same 163 tests pass, and the browser checks for
  language, tabs, search, fields, alerts, notes, push and Thai advice pass.

### 2026-11-28 — Follow-ups from phases 1–5

- **Accounts:** MFA secrets encrypted at rest; change email with confirmation;
  sign out other devices; "Sign in with Google" (off until credentials are set).
- **Community:** notifications (notes, replies, hidden posts, nearby
  diseases) with an optional daily email; blocking; replies; "helpful" marks;
  map clustering.
- **Advice:** Malaysia's DOA as the first national source, with a country and
  language choice; the old unsourced treatment lists removed (they included
  products now banned in Malaysia); a monthly source-freshness check.
- **Fields:** flowering date (works outside the tropics), season history,
  "found it", fields on the map.
- **Hosting:** S3-compatible storage, privacy and terms page, favicon and share
  image, configurable map tiles, SRI hashes on CDN files, ResNet50 off by
  default in production, and a Dockerfile fix (the app could not create its
  photo folder as the unprivileged user).
- **Migration safety:** upgrading the local SQLite database to this revision
  emptied the owner's `scans` and `uploads` (Alembic batch mode drops the
  old `users` table, and with foreign keys on, the drop cascaded). All 5 scans
  were restored from the uncheckpointed WAL; photos had stayed on disk.
  `migrations/env.py` now switches foreign keys off while migrating SQLite and
  checks references afterwards, and `tests/test_migrations.py` migrates a
  database that has data in it. Postgres was never affected (it runs real
  ALTER TABLE). Back up `database/app.db*` before migrating.
- **Tests:** 138 (40 new), plus a 30-step browser check with two accounts.

### 2026-11-28 — Tidier screens, search, language fixes

- Long screens split into tabs (minimalist-ui: flat 1px surfaces, underline
  tabs, +/− sections, small uppercase tags, quiet entry motion with a
  reduced-motion fallback; the green theme kept). Profile went from 5,100 px
  to about 1,400 px on a phone.
- Search over your whole history and over shared scans (disease names in
  English, Malay, or the national sources' local names; field, note, person),
  with disease and time filters and paging.
- Language: a switch in the top bar; Language first in Profile → Settings
  (it was 2,500 px down the page); a language picked before signing in is now
  kept (sign-in used to reset it to the account's English).
- Privacy is a Profile tab (collapsible sections, in Malay too), shared with
  the standalone /privacy page; it now covers profile pictures, push and
  Thailand.
- **Tests:** 163, plus a 23-step browser check.

### 2026-11-28 — Profile pictures, push, Bahasa Melayu, Thailand

- Profile pictures; push notifications (Web Push, no new dependency);
  the interface in Bahasa Melayu; Thailand's Rice Department as the second
  national source; a ready permission letter for DOA Malaysia; a test that
  nothing shared is visible without an account.
- **Tests:** 158, plus browser checks: Malay interface (16 steps) and
  profile picture, real push delivery and Thai advice (10 steps).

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
8. ✅ **Phase 5: field profiles and nearby-outbreak alerts.**
9. Ongoing: the shared OOD gate, more varied training photos, confidence
   calibration, segmentation-based affected area, real regional prevalence.
