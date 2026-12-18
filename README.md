# EPOD Calculator — Web App

Flask + Redis + Docker web version of the EPOD TCore-Hour Calculator.  
Runs in any browser, supports multiple simultaneous users.

---

## Quick Start (VM / Server)

### 1. Install Docker

```bash
# Ubuntu / Debian
sudo apt update
sudo apt install -y docker.io docker-compose-plugin

# Verify
docker --version
docker compose version
```

> **Note:** Older systems may only have `docker-compose` (v1, with a hyphen).  
> Install the modern plugin with: `sudo apt install docker-compose-plugin`

### 2. Clone the repo

```bash
git clone https://github.com/bcsolomon/EPOD_Reporting.git
cd EPOD_Reporting
```

### 3. Set a secret key

```bash
echo "SECRET_KEY=$(openssl rand -hex 32)" > .env
```

### 4. Build and run

```bash
docker compose up --build -d
```

Open in browser: `http://<your-server-ip>:5001` (or `http://localhost:5001` on your own machine).

The only requirement is Docker with the Compose plugin (Docker Desktop on Mac/Windows includes both).
Load a profile and usage CSVs with the buttons or by dragging them onto the page.

---

## Updating

After pushing changes from your laptop:

```bash
cd EPOD_Reporting
git pull
docker compose up --build -d
```

---

## Run Locally (Laptop)

```bash
git clone https://github.com/bcsolomon/EPOD_Reporting.git
cd EPOD_Reporting
echo "SECRET_KEY=local-dev-secret" > .env
docker compose up --build
# Open http://localhost:5001
```

---

## Development Workflow (Laptop → GitHub → VM)

```bash
# On your laptop — push changes
cd /path/to/EPOD_Reporting
git add -A
git commit -m "describe your change"
git push

# On the VM — pull and redeploy
git pull
docker compose up --build -d
```

---

## Configuration

All config is via environment variables, set in `.env` or `docker-compose.yml`:

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | `change-me-in-production` | Flask session signing key — **always set this** |
| `REDIS_URL` | `redis://redis:6379/0` | Redis connection string |
| `SESSION_TTL_HOURS` | `24` | How long session data persists in Redis |
| `PROFILES_DIR` | `/app/profiles` | Where saved profiles are stored |
| `PORT` | `5001` | Listening port |

---

## Multi-User Notes

- Each browser session gets its own isolated workspace (CSV data + calculations)
- Saved profiles (`.json` files) are shared across all users via the `epod_profiles` Docker volume
- Session data is stored in Redis and expires after `SESSION_TTL_HOURS` (default 24h)
- Redis data is **not persisted to disk** — sessions clear on container restart (intentional)
- Profiles survive restarts via the `epod_profiles` named volume

---

## Profile Format

Profiles are JSON files (`*.epod_profile.json`), edited via **New / Edit** and downloaded with **⬇ Save**:

```json
{
  "system_id": "EXAMPLE-SYSTEM",
  "model": "Enter Model",
  "nodes": 4,
  "cpu_cores_per_node": 32,
  "system_tcore_total": 20.72,
  "licensed_tcore_pct": 50.0,
  "elastic_tier1_pct": 50.0,
  "elastic_tier2_pct": 0.0,
  "tier1_price_per_tcore_hour": 0.0,
  "tier2_price_per_tcore_hour": 0.0,
  "tier1_contracted_tcore_hours": 2000.0,
  "tier2_contracted_tcore_hours": 0.0,
  "contract_start_date": "2025-08-01",
  "contract_end_date": "2026-07-31"
}
```

- `tier1_contracted_tcore_hours` / `tier2_contracted_tcore_hours` — entitlement per contract term (0 = none).
- `contract_start_date` — system availability date. Usage resets on each anniversary.
- `contract_end_date` — defaults to 12 months from the start; can be edited for one-off terms.
  If the edited end date leaves less than a full year after the last anniversary, the final
  term is extended rather than split.
- Older profiles without the four contract fields still load; the fields are added on save.

The **Contract Term** tab shows contracted / consumed / remaining per tier for the term,
a month-by-month table, and a consumed-vs-remaining line chart with a straight-line projection
(average daily burn over the loaded data) to the end of the term.

---

## Supported CSV Formats

The app accepts Viewpoint elastic performance exports in two variants:

| Format | Header style | Interval | Example filename |
|---|---|---|---|
| Viewpoint GUI export | `Start Time` (title-case) | Hourly or sub-hourly | `elasticPerf_*.csv` |
| Viewpoint API export | `startTime` (camelCase) | 10-min intervals | `January_VP_Export.csv` |

Already-calculated EPOD output files are detected and rejected with a clear error message.

---

## File Structure

```
EPOD_Reporting/
  app.py              — Flask routes and Redis-backed session management
  epod_engine.py      — Pure calculation engine (shared with desktop app)
  templates/
    index.html        — Single-page frontend (Chart.js, jsPDF, vanilla JS)
  Dockerfile
  docker-compose.yml
  requirements.txt
  .gitignore
  .env                — Secret key (never commit this)
```

---

## Stopping / Removing

```bash
# Stop containers (keeps data)
docker compose down

# Stop and remove all volumes (wipes profiles and sessions)
docker compose down -v
```
