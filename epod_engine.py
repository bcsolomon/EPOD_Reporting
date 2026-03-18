"""
epod_engine.py — Pure calculation engine, no GUI dependencies.
Shared by both the Flask web app and the desktop tkinter app.
"""

import csv
import json
import math
import calendar
from datetime import datetime, date, timedelta
from collections import defaultdict

# ─────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────
PROFILE_EXTENSION = ".epod_profile.json"
DEFAULT_PROFILE = {
    "system_id":                  "",
    "model":                      "",
    "nodes":                      4,
    "cpu_cores_per_node":         32,
    "system_tcore_total":         20.72,
    "licensed_tcore_pct":         50.0,
    "elastic_tier1_pct":          50.0,
    "elastic_tier2_pct":          0.0,
    "tier1_price_per_tcore_hour": 0.0,
    "tier2_price_per_tcore_hour": 0.0,
}
MONTHS    = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]
DOW_ORDER = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]


# ─────────────────────────────────────────────
#  Formatting helpers
# ─────────────────────────────────────────────

def fmt_num(v, decimals=4):
    if isinstance(v, float):
        return f"{v:,.{decimals}f}"
    return f"{v:,}"

def fmt_tcore(v):
    return fmt_num(v, 4)

def fmt_cost(v):
    if v == 0: return "—"
    return f"${v:,.2f}"


# ─────────────────────────────────────────────
#  Profile derivation
# ─────────────────────────────────────────────

def derive_profile_values(p):
    nodes  = p["nodes"]
    cpus   = p["cpu_cores_per_node"]

    if "system_tcore_total" in p:
        system_tcore   = p["system_tcore_total"]
        tcore_per_node = system_tcore / nodes if nodes else 0
    else:
        tcore_per_node = p.get("tcore_per_node", 0)
        system_tcore   = nodes * tcore_per_node

    cpu_secs_ph  = nodes * cpus * 3600
    cpu_secs_tch = cpu_secs_ph / system_tcore if system_tcore else 1

    def _pct(key_new, key_old):
        if key_new in p:
            return p[key_new] / 100.0
        v = p.get(key_old, 0)
        return v if v <= 1.0 else v / 100.0

    lic_frac = _pct("licensed_tcore_pct",  "licensed_tcore_pct")
    t1_frac  = _pct("elastic_tier1_pct",   "elastic_tier1_tcore_pct")
    t2_frac  = _pct("elastic_tier2_pct",   "elastic_tier2_tcore_pct")

    licensed = system_tcore * lic_frac
    t1max    = system_tcore * t1_frac
    t2max    = system_tcore * t2_frac

    return {
        **p,
        "tcore_per_node":           tcore_per_node,
        "system_tcore":             system_tcore,
        "cpu_secs_per_clock_hour":  cpu_secs_ph,
        "cpu_secs_per_tcore_hour":  cpu_secs_tch,
        "licensed_tcore":           licensed,
        "tier1_limit_tcore":        licensed + t1max,
        "tier2_limit_tcore":        licensed + t1max + t2max,
        "tier1_max":                t1max,
        "tier2_max":                t2max,
    }


# ─────────────────────────────────────────────
#  Row calculation
# ─────────────────────────────────────────────

def calculate_row(cpu_usage, pv, total_seconds=None):
    """
    Supports both hourly (standard) and sub-hourly (e.g. 10-min) interval data.
    Pass total_seconds from the CSV row for interval-aware calculation.
    """
    if total_seconds and total_seconds > 0:
        cpu_capacity  = pv["cpu_cores_per_node"] * total_seconds
        licensed_cpu  = cpu_capacity * (pv["licensed_tcore"] / pv["system_tcore"])
        tier1_cpu_max = cpu_capacity * (pv["tier1_max"]       / pv["system_tcore"])
        tier2_cpu_max = cpu_capacity * (pv["tier2_max"]       / pv["system_tcore"])
        overflow = cpu_usage - licensed_cpu
        tc   = cpu_usage / pv["cpu_secs_per_tcore_hour"]
        diff = overflow  / pv["cpu_secs_per_tcore_hour"]
        if overflow <= 0:
            t1 = t2 = 0.0
        elif overflow <= tier1_cpu_max:
            t1 = overflow / pv["cpu_secs_per_tcore_hour"]; t2 = 0.0
        else:
            t1 = tier1_cpu_max / pv["cpu_secs_per_tcore_hour"]
            t2 = max(0.0, (overflow - tier1_cpu_max) / pv["cpu_secs_per_tcore_hour"])                  if pv["tier2_max"] > 0 else 0.0
    else:
        tc   = cpu_usage / pv["cpu_secs_per_tcore_hour"]
        diff = tc - pv["licensed_tcore"]
        if diff <= 0:
            t1 = t2 = 0.0
        elif diff <= pv["tier1_max"]:
            t1, t2 = diff, 0.0
        else:
            t1 = pv["tier1_max"]
            t2 = max(0.0, tc - pv["tier1_limit_tcore"]) if pv["tier2_max"] > 0 else 0.0
    return {
        "tcore_consumed": tc, "tcore_diff": diff,
        "tier1_elastic": t1, "tier2_elastic": t2, "total_elastic": t1 + t2,
    }


# ─────────────────────────────────────────────
#  CSV parsing
# ─────────────────────────────────────────────

def parse_csv(filepath=None, content=None):
    """
    Parse a Viewpoint elastic performance CSV.
    Handles two formats:
      1. Viewpoint export — has a 'Start Time' header row (may have disclaimer first)
      2. UsageSummary Excel export — no header, data starts row 1:
         datetime, GMT offset, node type, node count, cpu count,
         PM COD, PSF COD CPU, total seconds, total CPU usage, integrity check
    Accepts either a filepath or raw string content.
    """
    if content:
        lines = content.splitlines()
    else:
        with open(filepath, newline="", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()

    # Reject already-calculated EPOD output files
    if lines and "tcore_consumed" in lines[0].lower():
        raise ValueError(
            "This looks like an EPOD results export, not a raw Viewpoint usage CSV. "
            "Please upload the original elasticPerf CSV from Viewpoint.")

    # Match both title-case (Viewpoint GUI) and camelCase (API/newer export) headers
    HEADER_ALIASES = {
        "Start Time":      ["startTime"],
        "Total CPU Usage": ["totalCpuUsage"],
        "Node Type":       ["nodeType"],
        "Node Count":      ["nodeCount"],
        "CPU Count":       ["cpuCount"],
        "Total Seconds":   ["totalSecs"],
        "Integrity Check": ["integrityCheck"],
    }

    def _find_col(headers, *names):
        """Return index of first matching header name (case-insensitive), or -1."""
        canonical = {h.lower(): i for i, h in enumerate(headers)}
        for name in names:
            idx = canonical.get(name.lower())
            if idx is not None:
                return idx
        return -1

    header_idx = next(
        (i for i, l in enumerate(lines)
         if "Start Time" in l or "startTime" in l), None)
    rows = []

    if header_idx is not None:
        # ── Format 1: Viewpoint export with named headers (title-case or camelCase)
        reader  = csv.reader(lines[header_idx:])
        headers = [h.strip() for h in next(reader)]
        i_ts  = _find_col(headers, "Start Time",      "startTime")
        i_cpu = _find_col(headers, "Total CPU Usage",  "totalCpuUsage")
        if i_ts < 0 or i_cpu < 0:
            raise ValueError("CSV missing required column: 'Start Time' and 'Total CPU Usage' (or camelCase equivalents)")
        i_nt  = _find_col(headers, "Node Type",       "nodeType")
        i_nc  = _find_col(headers, "Node Count",      "nodeCount")
        i_cc  = _find_col(headers, "CPU Count",       "cpuCount")
        i_ts2 = _find_col(headers, "Total Seconds",   "totalSecs")
        i_chk = _find_col(headers, "Integrity Check", "integrityCheck")
        for row in reader:
            if len(row) <= i_cpu: continue
            ts = row[i_ts].strip()
            if not ts or ts == "Start Time": continue
            try:    cpu = float(row[i_cpu])
            except: continue
            rows.append({
                "start_time":      ts,
                "node_type":       row[i_nt].strip()           if i_nt  >= 0 else "",
                "node_count":      int(float(row[i_nc] or 0))  if i_nc  >= 0 else 0,
                "cpu_count":       int(float(row[i_cc] or 0))  if i_cc  >= 0 else 0,
                "total_seconds":   int(float(row[i_ts2] or 0)) if i_ts2 >= 0 else 0,
                "total_cpu_usage": cpu,
                "integrity_check": row[i_chk].strip()          if i_chk >= 0 else "",
            })
    else:
        # ── Format 2: UsageSummary Excel export — no header row ────────
        for row in csv.reader(lines):
            if len(row) < 9: continue
            ts = row[0].strip()
            if not ts or "Start Time" in ts: continue
            try:    float(row[8])
            except: continue
            rows.append({
                "start_time":      ts,
                "node_type":       row[2].strip()              if len(row) > 2 else "",
                "node_count":      int(float(row[3] or 0))     if len(row) > 3 else 0,
                "cpu_count":       int(float(row[4] or 0))     if len(row) > 4 else 0,
                "total_cpu_usage": float(row[8] or 0)          if len(row) > 8 else 0.0,
                "integrity_check": row[9].strip()              if len(row) > 9 else "",
            })

    return rows


def _parse_dt(ts):
    try:    return datetime.strptime(ts, "%Y/%m/%d %H:%M:%S")
    except: pass
    try:    return datetime.fromisoformat(ts.replace("/", "-"))
    except: return None


# ─────────────────────────────────────────────
#  Month-level calculation
# ─────────────────────────────────────────────

def get_available_months(csv_rows):
    months = set()
    for row in csv_rows:
        dt = _parse_dt(row["start_time"])
        if dt:
            months.add((dt.year, dt.month))
    return sorted(months)


def run_calculation_for_month(csv_rows, profile, year, month):
    pv = derive_profile_values(profile)

    # Aggregate sub-hourly intervals into hourly buckets before calculating.
    # The licensed/elastic threshold is defined per clock hour, so the
    # comparison must happen on the full hour's CPU seconds, not each interval.
    hourly_buckets = {}   # (date_iso, hour) -> {cpu_usage, day_of_week}
    for row in csv_rows:
        dt = _parse_dt(row["start_time"])
        if not dt or dt.year != year or dt.month != month:
            continue
        key = (dt.date().isoformat(), dt.hour)
        if key not in hourly_buckets:
            hourly_buckets[key] = {
                "date":        dt.date().isoformat(),
                "hour":        dt.hour,
                "day_of_week": dt.strftime("%a"),
                "cpu_usage":   0.0,
            }
        hourly_buckets[key]["cpu_usage"] += row["total_cpu_usage"]

    # Now calculate once per aggregated hour.
    # Pass total_seconds=None to use the TCore-based branch — the sub-hourly
    # branch in calculate_row uses cpu_cores_per_node (single node capacity)
    # which is wrong for multi-node systems with aggregated CPU seconds.
    hourly = []
    for key in sorted(hourly_buckets):
        b    = hourly_buckets[key]
        calc = calculate_row(b["cpu_usage"], pv, total_seconds=None)
        hourly.append({
            "date":            b["date"],
            "hour":            b["hour"],
            "day_of_week":     b["day_of_week"],
            "total_cpu_usage": b["cpu_usage"],
            "tcore_consumed":  calc["tcore_consumed"],
            "licensed_limit":  pv["licensed_tcore"],
            "tier1_limit":     pv["tier1_limit_tcore"],
            "tcore_diff":      calc["tcore_diff"],
            "tier1_elastic":   calc["tier1_elastic"],
            "tier2_elastic":   calc["tier2_elastic"],
            "total_elastic":   calc["total_elastic"],
            "elastic_flag":    1 if calc["total_elastic"] > 0 else 0,
        })
    t1 = sum(r["tier1_elastic"] for r in hourly)
    t2 = sum(r["tier2_elastic"] for r in hourly)
    te = t1 + t2
    return {
        "hourly": hourly,
        "summary": {
            "year": year, "month": month,
            "month_label": f"{MONTHS[month-1]} {year}",
            "total_tier1_elastic_tcore_hours": t1,
            "total_tier2_elastic_tcore_hours": t2,
            "total_elastic_tcore_hours":       te,
            "total_elastic_floor":             round(te),
            "tier1_cost":  t1 * profile.get("tier1_price_per_tcore_hour", 0),
            "tier2_cost":  t2 * profile.get("tier2_price_per_tcore_hour", 0),
            "total_cost":  te * (profile.get("tier1_price_per_tcore_hour", 0) +
                                 profile.get("tier2_price_per_tcore_hour", 0)),
            "row_count":   len(hourly),
            "elastic_hours": sum(1 for r in hourly if r["elastic_flag"]),
        }
    }


def run_all_months(csv_rows, profile):
    return {
        (y, m): run_calculation_for_month(csv_rows, profile, y, m)
        for y, m in get_available_months(csv_rows)
    }


def get_all_hourly(all_results):
    rows = []
    for r in all_results.values():
        rows.extend(r["hourly"])
    return sorted(rows, key=lambda x: (x["date"], x["hour"]))


def filter_hourly_by_range(all_hourly, start_date, end_date):
    s = start_date.isoformat() if hasattr(start_date, 'isoformat') else start_date
    e = end_date.isoformat()   if hasattr(end_date,   'isoformat') else end_date
    return [r for r in all_hourly if s <= r["date"] <= e]


def summarise_hourly(hourly, profile):
    t1 = sum(r["tier1_elastic"] for r in hourly)
    t2 = sum(r["tier2_elastic"] for r in hourly)
    te = t1 + t2
    return {
        "total_tier1_elastic_tcore_hours": t1,
        "total_tier2_elastic_tcore_hours": t2,
        "total_elastic_tcore_hours":       te,
        "total_elastic_floor":             round(te),
        "tier1_cost": t1 * profile.get("tier1_price_per_tcore_hour", 0),
        "tier2_cost": t2 * profile.get("tier2_price_per_tcore_hour", 0),
        "total_cost": te * (profile.get("tier1_price_per_tcore_hour", 0) +
                            profile.get("tier2_price_per_tcore_hour", 0)),
        "row_count":    len(hourly),
        "elastic_hours": sum(1 for r in hourly if r["elastic_flag"]),
    }


def build_chart_data(hourly):
    by_date = defaultdict(float)
    by_hour = defaultdict(float)
    by_dow  = defaultdict(float)
    date_consumed = defaultdict(list)
    for r in hourly:
        by_date[r["date"]]       += r["total_elastic"]
        by_hour[r["hour"]]       += r["total_elastic"]
        by_dow[r["day_of_week"]] += r["total_elastic"]
        date_consumed[r["date"]].append(r["tcore_consumed"])
    return {
        "elastic_by_date": [[d, by_date[d]] for d in sorted(by_date)],
        "elastic_by_hour": [[h, by_hour[h]] for h in range(24)],
        "elastic_by_dow":  [[d, by_dow[d]]  for d in DOW_ORDER],
        "utilization": [
            [d, max(vs), sum(vs)/len(vs)]
            for d, vs in sorted(date_consumed.items())
        ],
    }


def build_trend_data(hourly, grain):
    """
    Aggregate hourly data into the right bucket size for the trending chart.

    Bucketing strategy:
      day       → hour of day (0-23)
      week      → each date in the week
      month     → each date in the month
      year      → each month  (YYYY-MM)
      2year     → each month  (YYYY-MM)
      custom    → auto: ≤2d=hour, ≤90d=day, ≤730d=week(Mon), else month
    """
    if not hourly:
        return {"labels": [], "elastic": [], "tcore_max": [],
                "tcore_avg": [], "licensed": 0}

    # Determine bucket function based on grain + actual span
    if grain == "custom":
        dates = sorted(set(r["date"] for r in hourly))
        span  = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days if len(dates) > 1 else 0
        if span <= 2:
            effective = "day"
        elif span <= 90:
            effective = "month"   # daily buckets
        elif span <= 730:
            effective = "week_bucket"
        else:
            effective = "year"    # monthly buckets
    else:
        effective = grain

    by_x       = defaultdict(float)
    tcore_by_x = defaultdict(list)

    for r in hourly:
        if effective == "day":
            key = r["hour"]
        elif effective in ("week", "month"):
            key = r["date"]
        elif effective == "week_bucket":
            d   = date.fromisoformat(r["date"])
            mon = d - timedelta(days=d.weekday())   # Monday of that week
            key = mon.isoformat()
        elif effective in ("year", "2year"):
            key = r["date"][:7]    # YYYY-MM
        else:
            key = r["date"]

        by_x[key]       += r["total_elastic"]
        tcore_by_x[key].append(r["tcore_consumed"])

    if effective == "day":
        xs      = list(range(24))
        xlabels = [f"{h:02d}:00" for h in xs]
    else:
        xs      = sorted(by_x.keys())
        # For month-level keys show short label
        xlabels = [str(x)[5:] if len(str(x)) == 10 else str(x) for x in xs]

    licensed = hourly[0]["licensed_limit"] if hourly else 0

    return {
        "labels":    xlabels,
        "elastic":   [by_x.get(x, 0) for x in xs],
        "tcore_max": [max(tcore_by_x[x])                      if tcore_by_x.get(x) else 0 for x in xs],
        "tcore_avg": [sum(tcore_by_x[x])/len(tcore_by_x[x])   if tcore_by_x.get(x) else 0 for x in xs],
        "licensed":  licensed,
    }


# ─────────────────────────────────────────────
#  Profile I/O
# ─────────────────────────────────────────────

def load_profile(fp):
    with open(fp) as f:
        data = json.load(f)
    return {**DEFAULT_PROFILE, **data}


def save_profile(profile, fp):
    with open(fp, "w") as f:
        json.dump(profile, f, indent=2)
