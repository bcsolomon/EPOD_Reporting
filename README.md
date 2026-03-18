# EPOD Calculator — Web App

Flask + Docker web version of the EPOD TCore-Hour Calculator.  
Runs in any browser, supports multiple simultaneous users.

## Run locally (Docker)

```bash
# Pull and run
docker run -p 5001:5001 bcsolomon/epod-calculator:latest

# Open in browser
open http://localhost:5001
```

## Run with docker-compose (recommended — persists profiles)

```bash
docker-compose up -d
```

## Build locally

```bash
docker build -t epod-calculator .
docker run -p 5001:5001 epod-calculator
```

## Deploy to any server

```bash
# On the server, install Docker then:
docker-compose up -d

# Or without compose:
docker run -d \
  -p 5001:5001 \
  -v epod_profiles:/app/profiles \
  -e SECRET_KEY=your-secret-here \
  --name epod \
  --restart unless-stopped \
  bcsolomon/epod-calculator:latest
```

## GitHub Actions (auto-build on push)

1. Push `epod-web/` to your GitHub repo
2. Add two repository secrets:
   - `DOCKERHUB_USERNAME` — your Docker Hub username
   - `DOCKERHUB_TOKEN`    — Docker Hub access token (Hub → Account Settings → Security)
3. Every push to `main` that changes files in `epod-web/` automatically builds and pushes `:latest`

## Multi-user notes

- Each browser session gets its own isolated workspace (CSV data + calculations)
- Profile JSON files are shared across all users (stored in the `epod_profiles` volume)
- For persistent sessions across server restarts, add Redis (see `docker-compose.yml` comments)
- Default port: **5001** — change in `docker-compose.yml` if needed

## File structure

```
epod-web/
  app.py           — Flask routes and session management
  epod_engine.py   — Pure calculation engine (shared with desktop app)
  templates/
    index.html     — Single-page frontend (Chart.js, vanilla JS)
  Dockerfile
  docker-compose.yml
  requirements.txt
  .github/
    workflows/
      docker-build.yml  — GitHub Actions CI/CD
```
