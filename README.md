# EPOD Calculator

Web app for reporting Teradata Elastic Performance on Demand (EPOD) usage. Load a system profile and Viewpoint usage exports, and it calculates elastic TCore-hours by month and against the contract term.

It runs in Docker and is used from a browser. Several people can use one deployment at the same time.

---

## Deploy

**Requirement:** Docker, with Docker Compose, installed and running.

**Install and start:**

```bash
git clone https://github.com/bcsolomon/EPOD_Reporting.git
cd EPOD_Reporting
docker compose up --build -d
```

Open `http://localhost:5001`, or `http://<server-ip>:5001` from another machine.

The browser needs internet access: the charting and PDF libraries load from a public CDN.

**Update to the latest version:**

```bash
git pull
docker compose up --build -d
```

**Stop:**

```bash
docker compose down        # stop; saved profiles are kept
docker compose down -v     # stop and delete saved profiles
```

---

## Use

### 1. Load or create a profile

A profile describes one system. Use **Load Profile**, or drag a profile `.json` file onto the page. To create or change one, click **New / Edit**.

| Field | Meaning |
|---|---|
| Site ID | Identifies the system. The profile is saved and downloaded under this name. |
| Model | System model, shown on reports. |
| Nodes, CPU Cores per Node | System size. |
| Total System TCore | From the SPA. |
| Licensed TCore % | Share of system TCore that is licensed. |
| Elastic Tier 1 %, Tier 2 % | Share available as elastic. Licensed + Tier 1 + Tier 2 must equal 100. Set Tier 2 to 0 for a single-tier system. |
| Tier 1 / Tier 2 Price | Optional price per TCore-hour, used for the cost figures. |
| Contract Start | The system availability date. Elastic usage resets on each anniversary of this date. |
| Contract End | Filled in as 12 months from the start. Edit it for terms that are not exactly 12 months. |
| Tier 1 / Tier 2 Contracted TCore-Hours | Entitlement for each contract term. Leave at 0 if there is none. |

**Save Profile** stores the profile on the server, where everyone using the deployment can load it. **⬇ Save** downloads it to your computer as `<Site ID>.epod_profile.json`.

### 2. Add usage data

Click **Add CSV File(s)**, or drag CSV files onto the page. These are the elastic performance exports from Viewpoint (`elasticPerf_*.csv`), hourly or 10-minute interval. Add as many months as you need; each file is listed and can be removed with the **×** next to it.

### 3. Calculate

Click **Calculate All Months**. Use the arrows under **Viewing Month** to move between months.

| Tab | Shows |
|---|---|
| Data | Hour-by-hour usage for the month being viewed. Hours with elastic usage are highlighted. |
| Charts | Elastic usage by date, hour of day and day of week, and TCore utilization. |
| Trending | Elastic usage over a day, week, month, year or custom date range. |
| Monthly Summary | Elastic TCore-hours and cost for every month loaded. |
| Contract Term | Contracted, consumed and remaining TCore-hours for the contract term, with a projection to the end of the term. |

### 4. Export

The **Actions** panel exports the month being viewed, or all months, as CSV or PDF.

---

## Contract term tracking

The **Contract Term** tab needs a contract start date in the profile. It counts elastic usage from the contract start, not the calendar year, so a term running August to August is tracked August to August.

- **Reset:** consumed hours reset on each anniversary of the contract start date. Use **Prev Term** / **Next Term** to view other terms of a multi-year contract.
- **Adjusted end dates:** if the end date is edited so that less than a full year follows the last anniversary, the final term is extended to the end date instead of starting a short new term. A 13-month contract is tracked as a single 13-month term.
- **Projection:** the dashed lines carry the average daily usage so far in the term forward to the term end. The tab also shows the date the entitlement is projected to run out, if it would before the term ends.
- **Missing months:** months inside the term with no CSV loaded are marked "No data" and count as zero. Load every month of the term for an accurate total.

---

## Configuration

The defaults work without any setup. Changes are made in `docker-compose.yml`, followed by `docker compose up -d`.

| Setting | Default | How to change |
|---|---|---|
| Port | `5001` | Change the first number in `ports: "5001:5001"`, e.g. `"8080:5001"`. |
| Session lifetime | 24 hours | Change `SESSION_TTL_HOURS`. This is how long an idle session's uploaded data is kept. |
| Session signing key | random, generated on first start | Optional. To supply your own, put `SECRET_KEY=<value>` in a `.env` file next to `docker-compose.yml`. |

---

## Data handling

- Each browser session has its own uploaded CSVs and results. Other users cannot see them.
- Uploaded data is held in memory only. It is removed after `SESSION_TTL_HOURS` without use, and when the containers restart.
- Saved profiles are shared by everyone using the deployment and are kept across restarts and updates.

---

## License and disclaimer

Released under the MIT License; see [LICENSE](LICENSE).

This tool is provided as is, without warranty or support. The usage, entitlement and cost figures it produces are estimates for analysis and planning. They are not billing statements and do not replace the terms of a customer's contract.
