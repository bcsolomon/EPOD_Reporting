"""
app.py — Flask web application for EPOD Calculator
Multi-user safe: session data stored in Redis, shared across all workers.
"""

import os
import re
import time
import secrets
import json
import math
import uuid
import pickle
from pathlib import Path
from flask import Flask, request, jsonify, render_template, session

import redis

from epod_engine import (
    DEFAULT_PROFILE, MONTHS,
    parse_csv, get_available_months,
    run_all_months, get_all_hourly,
    filter_hourly_by_range, summarise_hourly,
    build_chart_data, build_trend_data,
    derive_profile_values, load_profile, save_profile,
    build_contract_data, parse_iso_date, default_contract_end, CONTRACT_KEYS,
)

app = Flask(__name__)

# ── Redis connection ───────────────────────────────────────────────────────
REDIS_URL   = os.environ.get("REDIS_URL", "redis://redis:6379/0")
REDIS_TTL   = int(os.environ.get("SESSION_TTL_HOURS", "24")) * 3600  # 24h default

_redis: redis.Redis = None

def get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.from_url(REDIS_URL, decode_responses=False)
    return _redis

# ── Profiles directory ────────────────────────────────────────────────────
PROFILES_DIR = Path(os.environ.get("PROFILES_DIR", "/app/profiles"))
PROFILES_DIR.mkdir(parents=True, exist_ok=True)

# ── Session signing key ───────────────────────────────────────────────────
# Signs the session cookie. Use SECRET_KEY from the environment if one is set;
# otherwise generate a random key on first start and keep it in the profiles
# volume, so it survives restarts and is shared by all gunicorn workers.
def _load_secret_key() -> str:
    env = os.environ.get("SECRET_KEY", "").strip()
    if env:
        return env
    key_file = PROFILES_DIR / ".secret_key"
    try:
        # O_EXCL: only one worker creates the file; the others read it below
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(50):                      # wait out a concurrent writer
        key = key_file.read_text().strip()
        if key:
            return key
        time.sleep(0.1)
    raise RuntimeError(f"Could not read session key from {key_file}")

app.secret_key = _load_secret_key()

# ── Example profile ────────────────────────────────────────────────────────
# Loaded into each new session as a starting point — never written to disk.
# Users should edit and save their own named profile.
EXAMPLE_PROFILE = {
    "system_id":                  "EXAMPLE-SYSTEM",
    "model":                      "Enter Model",
    "nodes":                      4,
    "cpu_cores_per_node":         32,
    "system_tcore_total":         20.72,
    "licensed_tcore_pct":         50.0,
    "elastic_tier1_pct":          50.0,
    "elastic_tier2_pct":          0.0,
    "tier1_price_per_tcore_hour": 0.0,
    "tier2_price_per_tcore_hour": 0.0,
    "tier1_contracted_tcore_hours": 0.0,
    "tier2_contracted_tcore_hours": 0.0,
    "contract_start_date":          "",
    "contract_end_date":            "",
}


def normalize_contract_fields(profile: dict):
    """
    Bring a profile up to the current format (adds the contract entitlement
    and term fields to older profiles) and validate them.
    Returns an error string, or None if OK. Mutates `profile`.
    """
    for k in CONTRACT_KEYS:
        profile.setdefault(k, DEFAULT_PROFILE[k])
    for k in ("tier1_contracted_tcore_hours", "tier2_contracted_tcore_hours"):
        try:
            profile[k] = float(profile[k] or 0)
        except (TypeError, ValueError):
            return f"{k} must be a number"
        if profile[k] < 0:
            return f"{k} cannot be negative"
    start_s = str(profile["contract_start_date"] or "").strip()
    end_s   = str(profile["contract_end_date"] or "").strip()
    start, end = parse_iso_date(start_s), parse_iso_date(end_s)
    if start_s and not start:
        return "Contract start date must be YYYY-MM-DD"
    if end_s and not end:
        return "Contract end date must be YYYY-MM-DD"
    if end and not start:
        return "Contract end date requires a contract start date"
    if start and not end:
        end = default_contract_end(start)      # 12-month term by default
    if start and end < start:
        return "Contract end date must be on or after the start date"
    profile["contract_start_date"] = start.isoformat() if start else ""
    profile["contract_end_date"]   = end.isoformat()   if end   else ""
    return None


# ── Workspace helpers (Redis-backed) ──────────────────────────────────────

def _ws_key(sid: str) -> str:
    return f"epod:ws:{sid}"

def _empty_workspace() -> dict:
    return {
        "csv_rows":     [],
        "profile":      dict(EXAMPLE_PROFILE),
        "all_results":  {},
        "all_hourly":   [],
        "filename":     None,
        "loaded_files": [],   # list of {filename, rows} for each uploaded file
        "profile_name": None,   # None = example profile, not yet saved
    }

def get_workspace() -> dict:
    """Load workspace for this session from Redis. Creates one if missing."""
    sid = session.setdefault("id", str(uuid.uuid4()))
    key = _ws_key(sid)
    raw = get_redis().get(key)
    if raw is None:
        return _empty_workspace()
    return pickle.loads(raw)

def save_workspace(ws: dict) -> None:
    """Persist workspace back to Redis with TTL."""
    sid = session.get("id")
    if not sid:
        return
    get_redis().setex(_ws_key(sid), REDIS_TTL, pickle.dumps(ws))


# ── Pages ─────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    resp = app.make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


# ── Clear session ──────────────────────────────────────────────────────────

@app.route("/api/clear", methods=["POST"])
def clear_session():
    ws      = get_workspace()
    profile = ws["profile"]
    p_name  = ws["profile_name"]
    fresh   = _empty_workspace()
    fresh["profile"]      = profile
    fresh["profile_name"] = p_name
    fresh["loaded_files"] = []
    save_workspace(fresh)
    return jsonify({"ok": True})


# ── Profile endpoints ─────────────────────────────────────────────────────

@app.route("/api/profiles", methods=["GET"])
def list_profiles():
    profiles = sorted(p.stem for p in PROFILES_DIR.glob("*.json"))
    return jsonify({"profiles": profiles})


@app.route("/api/profile/<name>", methods=["GET"])
def get_profile(name):
    path = PROFILES_DIR / f"{name}.json"
    if not path.exists():
        return jsonify({"error": "Profile not found"}), 404
    ws = get_workspace()
    ws["profile"]      = load_profile(str(path))
    ws["profile_name"] = name
    save_workspace(ws)
    return jsonify({"profile": ws["profile"], "name": name})


@app.route("/api/profile", methods=["POST"])
def save_profile_endpoint():
    data    = request.json
    profile = data.get("profile", {})
    # The profile is named after its Site ID (system_id). A supplied name is
    # only a fallback for profile files that have no Site ID.
    name = str(profile.get("system_id") or data.get("name") or "").strip()
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", name).strip(".")   # safe as a file name
    if not name:
        return jsonify({"error": "Site ID required — the profile is saved under it"}), 400

    lic   = float(profile.get("licensed_tcore_pct", 0))
    t1    = float(profile.get("elastic_tier1_pct", 0))
    t2    = float(profile.get("elastic_tier2_pct", 0))
    total = round(lic + t1 + t2, 4)
    if abs(total - 100.0) > 0.01:
        return jsonify({"error": f"Licensed% + Tier1% + Tier2% must equal 100 (got {total})"}), 400

    err = normalize_contract_fields(profile)
    if err:
        return jsonify({"error": err}), 400

    # Save to shared profiles dir (available to all users)
    path = PROFILES_DIR / f"{name}.json"
    save_profile(profile, str(path))

    ws = get_workspace()
    ws["profile"]      = profile
    ws["profile_name"] = name
    save_workspace(ws)
    return jsonify({"ok": True, "name": name})


@app.route("/api/profile/active", methods=["GET"])
def get_active_profile():
    ws = get_workspace()
    pv = derive_profile_values(ws["profile"])
    return jsonify({
        "profile":      ws["profile"],
        "derived":      {k: round(v, 6) if isinstance(v, float) else v
                         for k, v in pv.items()},
        "profile_name": ws["profile_name"],
    })


@app.route("/api/profile/active", methods=["POST"])
def set_active_profile():
    ws = get_workspace()
    ws["profile"] = {**DEFAULT_PROFILE, **request.json}
    save_workspace(ws)
    return jsonify({"ok": True})


@app.route("/api/profile/clear", methods=["POST"])
def clear_profile():
    """Reset profile to the example placeholder without touching CSV data."""
    ws = get_workspace()
    ws["profile"]      = dict(EXAMPLE_PROFILE)
    ws["profile_name"] = None
    ws["all_results"]  = {}   # results depend on profile, so invalidate
    ws["all_hourly"]   = []
    save_workspace(ws)
    pv = derive_profile_values(ws["profile"])
    return jsonify({
        "ok":      True,
        "profile": ws["profile"],
        "derived": {k: round(v, 6) if isinstance(v, float) else v
                    for k, v in pv.items()},
        "profile_name": None,
    })


# ── CSV upload ────────────────────────────────────────────────────────────

@app.route("/api/upload", methods=["POST"])
def upload_csv():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400
    f = request.files["file"]
    if not f.filename.lower().endswith(".csv"):
        return jsonify({"error": "Please upload a .csv file"}), 400

    content      = f.read().decode("utf-8-sig")
    ws           = get_workspace()
    new_rows     = parse_csv(content=content)

    # Tag every row with its source filename for later removal
    for r in new_rows:
        r["_source"] = f.filename

    existing     = ws.get("loaded_files", [])
    existing_idx = next((i for i, lf in enumerate(existing)
                         if lf["filename"] == f.filename), None)
    if existing_idx is not None:
        # Re-upload of same file: drop old rows from this source, add new ones
        existing[existing_idx] = {"filename": f.filename, "rows": len(new_rows)}
        ws["csv_rows"] = [r for r in ws["csv_rows"]
                          if r.get("_source") != f.filename] + new_rows
    else:
        existing.append({"filename": f.filename, "rows": len(new_rows)})
        ws["csv_rows"] = ws["csv_rows"] + new_rows

    ws["csv_rows"]     = sorted(ws["csv_rows"], key=lambda r: r["start_time"])
    ws["loaded_files"] = existing
    ws["filename"]     = f.filename
    ws["all_results"]  = {}
    ws["all_hourly"]   = []
    save_workspace(ws)

    all_rows = ws["csv_rows"]
    months   = get_available_months(all_rows)
    n        = len(new_rows)
    n_total  = len(all_rows)
    first    = all_rows[0]["start_time"][:10]  if all_rows else "—"
    last     = all_rows[-1]["start_time"][:10] if all_rows else "—"

    return jsonify({
        "ok":           True,
        "rows":         n,
        "rows_total":   n_total,
        "filename":     f.filename,
        "loaded_files": existing,
        "months":       [{"year": y, "month": m, "label": f"{MONTHS[m-1]} {y}"}
                         for y, m in months],
        "date_range":   {"first": first, "last": last},
    })


# ── Remove individual CSV file ────────────────────────────────────────

@app.route("/api/remove-file", methods=["POST"])
def remove_file():
    filename = (request.json or {}).get("filename")
    if not filename:
        return jsonify({"error": "filename required"}), 400
    ws = get_workspace()
    ws["csv_rows"]     = [r for r in ws["csv_rows"]
                          if r.get("_source") != filename]
    ws["loaded_files"] = [lf for lf in ws.get("loaded_files", [])
                          if lf["filename"] != filename]
    ws["all_results"]  = {}
    ws["all_hourly"]   = []
    save_workspace(ws)

    all_rows = ws["csv_rows"]
    months   = get_available_months(all_rows)
    first    = all_rows[0]["start_time"][:10] if all_rows else "—"
    last     = all_rows[-1]["start_time"][:10] if all_rows else "—"
    return jsonify({
        "ok":           True,
        "loaded_files": ws["loaded_files"],
        "rows_total":   len(all_rows),
        "months":       [{"year": y, "month": m, "label": f"{MONTHS[m-1]} {y}"}
                         for y, m in months],
        "date_range":   {"first": first, "last": last},
    })


# ── Calculation ───────────────────────────────────────────────────────────

@app.route("/api/calculate", methods=["POST"])
def calculate():
    ws = get_workspace()
    if not ws["csv_rows"]:
        return jsonify({"error": "No CSV loaded. Please upload a CSV first."}), 400

    all_results = run_all_months(ws["csv_rows"], ws["profile"])
    all_hourly  = get_all_hourly(all_results)

    ws["all_results"] = all_results
    ws["all_hourly"]  = all_hourly
    save_workspace(ws)

    months_summary = []
    for (y, m), result in sorted(all_results.items()):
        s = result["summary"]
        months_summary.append({
            "year":               y,
            "month":              m,
            "label":              f"{MONTHS[m-1]} {y}",
            "total_elastic":      round(s["total_elastic_tcore_hours"], 4),
            "total_elastic_floor": s["total_elastic_floor"],
            "tier1":              round(s["total_tier1_elastic_tcore_hours"], 4),
            "tier2":              round(s["total_tier2_elastic_tcore_hours"], 4),
            "tier1_cost":         round(s["tier1_cost"], 2),
            "tier2_cost":         round(s["tier2_cost"], 2),
            "total_cost":         round(s["total_cost"], 2),
        })

    grand = sum(r["total_elastic"] for r in months_summary)
    return jsonify({
        "ok":            True,
        "months":        months_summary,
        "grand_elastic": round(grand, 4),
        "grand_floor":   round(grand),
        "month_count":   len(months_summary),
    })


@app.route("/api/month/<int:year>/<int:month>", methods=["GET"])
def get_month(year, month):
    ws     = get_workspace()
    result = ws["all_results"].get((year, month))
    if not result:
        return jsonify({"error": "Month not calculated. Run Calculate first."}), 404

    chart          = build_chart_data(result["hourly"])
    hourly_display = [{
        **r,
        "tcore_consumed": round(r["tcore_consumed"], 6),
        "tier1_elastic":  round(r["tier1_elastic"],  6),
        "tier2_elastic":  round(r["tier2_elastic"],  6),
        "total_elastic":  round(r["total_elastic"],  6),
    } for r in result["hourly"]]

    return jsonify({
        "summary": result["summary"],
        "hourly":  hourly_display,
        "chart":   chart,
    })


# ── Trending ──────────────────────────────────────────────────────────────

@app.route("/api/trend", methods=["POST"])
def trend():
    ws = get_workspace()
    if not ws["all_hourly"]:
        return jsonify({"error": "No calculated data. Run Calculate first."}), 400

    data  = request.json
    grain = data.get("grain", "month")

    from datetime import date as dt
    start = dt.fromisoformat(data["start"])
    end   = dt.fromisoformat(data["end"])

    hourly  = filter_hourly_by_range(ws["all_hourly"], start, end)
    summary = summarise_hourly(hourly, ws["profile"])
    trend   = build_trend_data(hourly, grain)

    return jsonify({"summary": summary, "trend": trend, "rows": len(hourly)})


# ── Contract term / entitlement ───────────────────────────────────────────

@app.route("/api/contract", methods=["GET"])
def contract():
    ws = get_workspace()
    if not ws["all_hourly"]:
        return jsonify({"error": "No calculated data. Run Calculate first."}), 400
    term = request.args.get("term", default=None, type=int)
    return jsonify(build_contract_data(ws["all_hourly"], ws["profile"], term))


# ── Data range ────────────────────────────────────────────────────────────

@app.route("/api/data-range", methods=["GET"])
def data_range():
    ws = get_workspace()
    if not ws["all_hourly"]:
        return jsonify({"min": None, "max": None})
    dates = sorted(set(r["date"] for r in ws["all_hourly"]))
    return jsonify({"min": dates[0], "max": dates[-1]})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=False)
