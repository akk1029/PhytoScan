# Hosting PhytoScan

Everything needed to put PhytoScan online: what the app needs from a host, the
options that were compared, and step-by-step instructions for the three that
work. Facts and prices were checked on **2026-11-28**; hosting offers change
often, so recheck the linked pages before relying on them.

**Contents**

1. [What the app needs](#1-what-the-app-needs)
2. [The options at a glance](#2-the-options-at-a-glance)
3. [Before any option: secrets, invite list, email](#3-before-any-option-secrets-invite-list-email)
4. [Option A — your own PC + Cloudflare Tunnel (free)](#4-option-a--your-own-pc--cloudflare-tunnel-free)
5. [Option B — Oracle Cloud Always Free (free, more work)](#5-option-b--oracle-cloud-always-free-free-more-work)
6. [Option C — Fly.io (about US$13–14 a month)](#6-option-c--flyio-about-us1314-a-month)
7. [Running the server: admin, digests, backups, updates](#7-running-the-server-admin-digests-backups-updates)
8. [Options that were ruled out](#8-options-that-were-ruled-out)
9. [Before a public launch](#9-before-a-public-launch)
10. [Sources](#10-sources)

---

## 1. What the app needs

| Need | Why | Where it is set |
| --- | --- | --- |
| **About 1 GB of memory** (2 GB to be safe) | TensorFlow plus three models: about 490 MB idle, about 1 GB after the first scan (measured in Docker). | `ENABLED_MODELS` |
| **A disk that survives restarts** | The SQLite database and kept photos. A container's own disk is wiped on redeploy. | `DATA_DIR`, `DATABASE_URL`, `PHOTO_DIR` |
| **HTTPS** | Browsers only allow location (Map tab, nearby alerts) and push notifications over HTTPS. | the host or tunnel |
| **Outgoing email (SMTP, port 587)** | Confirmation, password reset, daily summaries. | `MAIL_*`, `SMTP_*` |
| **Docker** | The image (python 3.10, tensorflow-cpu 2.10.1, gunicorn) is what was tested. **x86-64 (amd64)**; ARM is untested. | `Dockerfile` |
| **One always-running process** | One gunicorn worker holds the models; SQLite allows one writer. | `deploy/gunicorn.conf.py` |

The image is about 2.7 GB (ResNet50 left out). On start it verifies the
weights, applies database migrations, then starts gunicorn
(`deploy/docker-entrypoint.sh`). It starts as root only to hand the data
volume to the app user (uid 1000), then drops to that user.

## 2. The options at a glance

| | **A. Own PC + Cloudflare Tunnel** | **B. Oracle Always Free** | **C. Fly.io** |
| --- | --- | --- | --- |
| Cost | Free (your electricity) | Free (card needed to verify) | About US$13–14 / month |
| Online when | Your PC is on and awake | Always | Always |
| Address | Random `*.trycloudflare.com`, **new on every start**; fixed with your own domain (about US$10 / year) | Fixed IP; HTTPS needs a domain or a tunnel | Fixed `https://<name>.fly.dev` |
| Memory | Your PC's | Docs: 24 GB ARM (reported cut to 12 GB in 2026) | 2 GB |
| Setup | About 15 minutes; already tested pieces | Hours; ARM build untested | About 30 minutes; rehearsed locally |
| You look after | Keeping the PC on | Linux updates, firewall, backups, idle reclaim | Almost nothing |
| Best for | **Private testing now** | Free always-on, if you accept the work | A dependable test or launch |

**Recommendation:** use **A** for private testing with a few people. Move to
**C** (or **B**) when testers need it online around the clock. The database
does not move automatically between them; see
[Moving to another host](#moving-to-another-host).

## 3. Before any option: secrets, invite list, email

### Secrets file

Run once per host, from the project folder with the `phytoscan_gpu` env active:

```
python deploy/make_secrets.py --tunnel             # option A -> deploy/tunnel.local.env
python deploy/make_secrets.py phytoscan-yourname   # option C -> deploy/secrets.local.env
```

The file is git-ignored and never copied into the Docker image. It holds:

- `SECRET_KEY`, `MFA_ENCRYPTION_KEY`, `VAPID_PRIVATE_KEY`: generated. **Keep
  them**; changing them signs everyone out, and losing `MFA_ENCRYPTION_KEY`
  makes stored two-step sign-in secrets unreadable. A password manager is a
  good place for a copy. The script refuses to overwrite an existing file.
- `PUBLIC_BASE_URL`: the site address for emailed links. Set for Fly; left
  empty for a quick tunnel (account emails then use the address the visitor
  came in on; only the daily summaries need it set).
- `VAPID_SUBJECT`: a contact for push services (`mailto:you@…` or the site).
- `SIGNUP_ALLOWLIST` and the email lines: **you fill these in**.

### Invite list

`SIGNUP_ALLOWLIST` is a comma-separated list of addresses and `@domains`, for
example `you@gmail.com,friend@gmail.com,@upm.edu.my`. Only these can create an
account (email or Google sign-up); existing accounts always sign in.

> **Empty means anyone can sign up.** Fill it in before the site goes online.

### Email (Gmail)

Gmail works for testing and small use (Gmail's limit is about 500 messages a
day). Local testing already uses it: the project's `.env` (git-ignored) holds
the Gmail settings, and `flask --app manage send-test-email <address>` sent
successfully on 2026-11-28.

1. Turn on 2-Step Verification for the Google account.
2. Create an app password at myaccount.google.com → Security → App passwords.
3. In the secrets file:

   ```
   MAIL_BACKEND=smtp
   MAIL_FROM=PhytoScan <you@gmail.com>
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USER=you@gmail.com
   SMTP_PASSWORD=<the 16-letter app password, no spaces>
   SMTP_STARTTLS=true
   ```

An app password can be revoked at any time on the same page; make a new one
if it is ever exposed. For a real launch, a sending service with your own
domain (Brevo, Resend) lands in spam less often; see `.env.example`.

## 4. Option A — your own PC + Cloudflare Tunnel (free)

The app runs in Docker on your PC; Cloudflare's free quick tunnel gives it a
public HTTPS address without opening ports on your router. Docker Desktop is
already installed. The container uses its own fresh database (in the Docker
volume `phytoscan_data`), separate from the development database in
`database/app.db`.

**Limits:** the site is only up while the PC is on and awake (turn off sleep
while testing); quick tunnels allow 200 requests at once, which is plenty for
a few testers; the address changes every time `cloudflared` restarts, so send
testers the new link, and links in older emails stop working. Cloudflare
describes quick tunnels as being for testing.

### One-time setup

```
winget install --id Cloudflare.cloudflared -e
python deploy/make_secrets.py --tunnel
```

Fill in `deploy/tunnel.local.env`: `SIGNUP_ALLOWLIST`, `VAPID_SUBJECT`, and the
email lines (the same Gmail values as `.env`).

### Start

From the project folder in PowerShell:

```
docker build -t phytoscan .
docker run -d --name phytoscan --restart unless-stopped -p 127.0.0.1:8000:8000 `
  --env-file deploy/tunnel.env --env-file deploy/tunnel.local.env `
  -v phytoscan_data:/data phytoscan
```

`deploy/tunnel.env` holds the non-secret production settings (the same as
`fly.toml`). Wait about a minute, check http://127.0.0.1:8000/healthz, then
open the tunnel in a second window:

```
cloudflared tunnel --url http://localhost:8000
```

It prints the public address (`https://<random words>.trycloudflare.com`).
Sign up there, then make yourself admin:

```
docker exec phytoscan sh /app/deploy/as-app.sh flask --app manage make-admin you@example.com
```

### Day to day

| Task | Command |
| --- | --- |
| Logs | `docker logs -f phytoscan` |
| Stop / start the app | `docker stop phytoscan` / `docker start phytoscan` |
| New address | Close and rerun `cloudflared tunnel --url http://localhost:8000` |
| Update to new code | `docker build -t phytoscan .`, then `docker rm -f phytoscan` and the `docker run` above (data stays in the volume) |
| Change the invite list | Edit `deploy/tunnel.local.env`, then recreate the container as for an update |

The local development server (`python -m phytoscan`, port 5000) can keep
running alongside; it uses a different port and database.

**A fixed address:** buy a domain (about US$10 a year), add it to a free
Cloudflare account, and create a named tunnel (`cloudflared tunnel login`,
`cloudflared tunnel create phytoscan`, `cloudflared tunnel route dns
phytoscan app.yourdomain.com`). Then set `PUBLIC_BASE_URL` to that address.

## 5. Option B — Oracle Cloud Always Free (free, more work)

Oracle's Always Free tier includes an ARM server (Ampere A1). Its documentation
says 4 CPUs and 24 GB of memory; a July 2026 report says Oracle quietly halved
this to 2 CPUs and 12 GB, and some accounts had servers disabled after the
change. Either size is plenty.

**Not tried yet.** Known obstacles:

- **ARM, not x86.** The image uses `tensorflow-cpu==2.10.1`, which was tested
  on x86-64 only. It needs an ARM build of TensorFlow; a newer TensorFlow
  would mean re-checking the saved models and the tests. This is the main
  risk.
- Sign-up needs a card for verification (Always Free resources are not
  charged), and new A1 servers often fail with "out of capacity".
- Oracle may reclaim an Always Free server whose CPU stays under 20% (95th
  percentile) for 7 days; a lightly used test site can look idle.
- You run the server: Linux updates, firewall, Docker, HTTPS (a domain or a
  Cloudflare tunnel as in option A), and backups.

**Outline, if you try it:**

1. Create an Always Free account (region: Singapore) and an Ampere A1 VM with
   Ubuntu, 2 CPUs and 12 GB.
2. Install Docker, copy the project, and build the image with an ARM
   TensorFlow (`docker build --platform linux/arm64 …`). Run `pytest` and a
   real scan before trusting it.
3. Run it exactly as in option A, using `make_secrets.py` and
   `deploy/tunnel.env`. Use a named Cloudflare tunnel for HTTPS, or put Caddy in
   front with a domain.
4. Set up backups (copy `/data/app.db` off the server regularly).

## 6. Option C — Fly.io (about US$13–14 a month)

`fly.toml` is ready: one always-on machine in Singapore (`sin`, closest to
Malaysia and Thailand), `shared-cpu-1x` with 2 GB, a 3 GB volume at `/data`,
HTTPS, and a `/healthz` check. Rehearsed locally on 2026-11-28 with a
root-owned volume and production settings: the invite list blocked a
stranger, an invited account signed up and scanned, and the account, scan and
photo survived recreating the container.

**Cost:** the 2 GB machine is about $12.70 a month, a 3 GB volume about $0.45,
and daily volume snapshots and traffic a few cents. Fly no longer has a free
tier for new accounts. Check fly.io/pricing when you add your card.

`flyctl` is installed (winget names the command `flyctl`; there is no `fly`).
Open a new PowerShell window after installing it so the command is found.

### First deploy

1. **Account:** `flyctl auth signup` (or `flyctl auth login`), then add a card
   at fly.io/dashboard → Billing.
2. **App name:** it becomes `https://<name>.fly.dev` and must be unique on Fly,
   for example `phytoscan-yourname`. Put it in `fly.toml` (`app = "…"`), then:

   ```
   flyctl apps create <name>
   ```

3. **Data volume** (3 GB, Singapore):

   ```
   flyctl volumes create phytoscan_data --region sin --size 3 --app <name>
   ```

4. **Secrets:** `python deploy/make_secrets.py <name>`, fill in
   `deploy/secrets.local.env`, then load it (comment and empty lines are
   skipped):

   ```
   (Get-Content deploy/secrets.local.env) -match '^[A-Z_]+=.' | flyctl secrets import
   ```

5. **Deploy** (Fly builds the image on its own servers; about 10 minutes the
   first time):

   ```
   flyctl deploy
   ```

6. **Check:** `flyctl status`, `flyctl logs`, and
   `https://<name>.fly.dev/healthz`.
7. **Make yourself admin** after signing up on the site:

   ```
   flyctl ssh console -C "sh /app/deploy/as-app.sh flask --app manage make-admin you@example.com"
   ```

### Day to day

| Task | Command |
| --- | --- |
| Deploy a new version | `flyctl deploy` |
| Logs | `flyctl logs` |
| Invite more people | `flyctl secrets set SIGNUP_ALLOWLIST="a@x.com,@farm.my"` (restarts the app) |
| Open sign-up to everyone | `flyctl secrets unset SIGNUP_ALLOWLIST` |
| Test email | `flyctl ssh console -C "sh /app/deploy/as-app.sh flask --app manage send-test-email you@example.com"` |
| A shell on the server | `flyctl ssh console` |
| Stop paying | `flyctl apps destroy <name>` (deletes the app **and its volume**; back up first) |

## 7. Running the server: admin, digests, backups, updates

**Admin commands** run inside the container through `deploy/as-app.sh`, so
any file they create on the data volume stays owned by the app user.
`docker exec` and `flyctl ssh console` start as root, and a database file
created by root would stop the app from writing. Available commands:
`make-admin`, `make-moderator`, `send-digests`, `send-test-email`,
`check-sources`, `vapid-keys` (`flask --app manage --help`).

**Daily summaries** are sent by `flask --app manage send-digests`; nothing
schedules it yet. Options: Windows Task Scheduler running `docker exec
phytoscan sh /app/deploy/as-app.sh flask --app manage send-digests` (option A);
cron on the server (B); a Fly scheduled machine, or a GitHub Actions schedule
that runs the `flyctl ssh console -C` command (C). Set `PUBLIC_BASE_URL` first,
or the links in summaries point at `http://127.0.0.1:5000`.

**Backups:**

- A: `docker cp phytoscan:/data ./backup-data` copies the database and photos.
- C: Fly snapshots volumes daily and keeps them 5 days
  (`flyctl volumes snapshots list <volume id>`); for your own copy,
  `flyctl ssh sftp get /data/app.db ./app-backup.db`.
- Back up before any migration that changes tables (see the note in
  `docs/FUTURE_PLAN.md` about the 2026-11 migration incident).

### Moving to another host

Each host has its own database. To move, stop the app, copy `/data`
(`app.db` and `photos/`) from the old host to the new host's data volume, and
reuse the **same** secrets file so sessions and two-step sign-in keep working.

## 8. Options that were ruled out

| Host | Why not |
| --- | --- |
| **Hugging Face Spaces** | Docker Spaces need a PRO plan (US$9 / month); outgoing connections are limited to ports 80, 443 and 8080, so SMTP email is blocked; free storage does not survive restarts; private Spaces have cookie problems with sign-in. |
| **Render (free)** | 512 MB of memory (the models need about 1 GB); no persistent disk on the free plan, so scans and photos vanish on redeploy; sleeps after 15 minutes idle. |
| **Koyeb (free)** | 512 MB and 0.1 CPU; scales to zero after an hour without traffic. |
| **Google Cloud free tier** | The free e2-micro VM has 1 GB, too tight for TensorFlow and three models. |
| **Railway** | A trial credit, not an ongoing free plan. |
| **Fly.io free tier** | No longer offered to new accounts (option C is the paid plan). |

## 9. Before a public launch

Hosting for private testing is fine now. Before opening sign-up to everyone
(`SIGNUP_ALLOWLIST` empty):

- **DOA Malaysia's permission** to show its Rice Check Padi advice (letter in
  `docs/permission_request_DOA_Malaysia.md`), and the Thai Rice Department's
  terms.
- **Agronomist review** of the advice, and a **native Malay review** of the
  translation.
- An email sender with your own domain, a privacy contact (`CONTACT_EMAIL`),
  map tiles suitable for heavier use (`MAP_TILE_URL`), and scheduled digests
  and backups.

See `docs/FUTURE_PLAN.md` for the full list.

## 10. Sources

Checked 2026-11-28.

- Oracle Always Free resources: https://docs.oracle.com/en-us/iaas/Content/FreeTier/resourceref.htm
- Oracle free tier limits halved (InfoQ, July 2026): https://infoq.com/news/2026/07/oracle-cloud-free-tier-limits/
- Oracle idle instance reclamation: https://community.oracle.com/CustomerConnect/discussion/671904/reclamation-of-idle-compute-instances
- Cloudflare quick tunnels: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/do-more-with-tunnels/trycloudflare/
- Cloudflare Tunnel setup: https://developers.cloudflare.com/tunnel/setup
- Free Docker hosting limits (vendor comparisons; treat with care): https://xcloud.host/best-free-docker-hosting/ and https://snapdeploy.dev/blog/free-docker-hosting-2026-platforms-compared
- Render vs Koyeb (Koyeb): https://www.koyeb.com/docs/compare/render-vs-koyeb
- Fly.io pricing: https://fly.io/docs/about/pricing/
