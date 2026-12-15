# SigaTacloban

SigaTacloban is a FastAPI and vanilla HTML/CSS/JavaScript decision-support application for BFP Tacloban. It uses MySQL/MariaDB, SQLAlchemy, and Asia/Manila for incident reporting. The API serves the front end on the same origin; open `http://127.0.0.1:8000/` after starting the API.

## Requirements

- Windows with XAMPP and its MySQL/MariaDB service
- Python 3.11 or newer
- Node.js for the front-end tests (no npm install is required)

## XAMPP and database setup

1. Start **MySQL** in the XAMPP Control Panel.
2. In phpMyAdmin, create a database using `utf8mb4`. Alternatively, open the MySQL command line and run:

   ```sql
   CREATE DATABASE sigatacloban
     CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   CREATE USER 'sigatacloban'@'127.0.0.1' IDENTIFIED BY 'use-a-unique-password';
   GRANT ALL PRIVILEGES ON sigatacloban.* TO 'sigatacloban'@'127.0.0.1';
   FLUSH PRIVILEGES;
   ```

3. From the project root, create and activate a virtual environment, then install the declared dependencies:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env`. Set `DATABASE_URL` to the database/user created above and replace `JWT_SECRET_KEY` with a unique random value of at least 32 characters. Set `SEED_USER_PASSWORD` to a private password of at least 12 characters; the value in `.env.example` is only a local demo default. For a local HTTP-only setup, keep `COOKIE_SECURE=false`.

   Example database URL:

   ```text
   mysql+pymysql://sigatacloban:URL_ENCODED_PASSWORD@127.0.0.1:3306/sigatacloban?charset=utf8mb4
   ```

   URL-encode special characters in the database password. Keep `.env` private; it is not a source of default or shared account passwords.

5. Apply numbered migrations, then seed the four managed accounts and 138 PSGC-coded barangay reference rows:

   ```powershell
   python scripts/migrate.py
   python scripts/seed.py
   ```

   Alerts require migration `009_persistent_alerts.sql`; email notifications require `010_email_notifications.sql`. Run `python scripts/migrate.py` from the project root using the app's configured `DATABASE_URL`. Seed and remove clearly marked alert-test data with `python scripts/seed_mock_alerts.py` and `python scripts/seed_mock_alerts.py --remove`.

   Email notifications default to disabled. To inspect messages without sending them, set `EMAIL_ENABLED=true` and `EMAIL_MODE=log` in `.env`; full messages are written to `logs/email_outbox.log`. To send through SMTP, set `EMAIL_ENABLED=true`, `EMAIL_MODE=smtp`, and the SMTP settings in `.env`. Seeded mock alerts are excluded unless `EMAIL_INCLUDE_MOCK_ALERTS=true`. Use an SMTP app password or provider-issued credential; never commit `.env`.

   The seed script hashes `SEED_USER_PASSWORD` separately for each managed account using Argon2id. It does not print passwords or hashes. To update barangay reference rows without touching users, run `python scripts/seed.py --barangays-only`. Do not run `scripts/seed.py --force` unless intentionally replacing the managed account passwords.

   To recheck the sourced barangay list, boundary centroids, and PSGC codes before seeding, run:

   ```powershell
   python scripts/validate_barangays.py
   ```

   Source regeneration is available through `python scripts/generate_barangays_seed.py`; it downloads the current PSGC mirror list and OpenStreetMap boundary relations and records the sources in the CSV.

   Station records can be managed from **Coverage** by the `admin` and `prevention` roles. Creating or editing a station requires a location inside the Tacloban boundary bounding box; deactivation retains the record and history. `COVERAGE_MINUTE_BANDS` and `COVERAGE_TARGET_MINUTES` configure the displayed minute rings and underserved threshold (defaults: `4,8,12` and `8`). Coverage divides straight-line haversine distance from each stored barangay polygon's area-weighted centroid by the server's `280 m/min` assumption. It is an estimate, not road-network or observed response time. The new `005_station_address.sql` migration adds the optional station address column.

## Start the application

From the activated virtual environment and project root:

```powershell
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000/` or `http://127.0.0.1:8000/login.html`. The FastAPI static mount serves the front end and API on the same origin, so do not open the HTML directly or use Live Server at port 5501 with the current origin-based API configuration. API documentation is available at `http://127.0.0.1:8000/docs`; the health endpoint is `http://127.0.0.1:8000/health`.

The browser client uses the real API (`USE_MOCKS = false`). Map tiles and Open-Meteo weather data require internet access. Request logs are single-line JSON on the API process output. Each response includes `X-Request-ID`; a valid client-provided ID is retained, while malformed IDs are replaced. Logs include request method, path, status, duration, and request ID, not cookies or request bodies.

## ML workbench dependencies

The optional ML foundation dependencies are listed below (the core numeric and
scikit-learn versions are pinned for Python 3.11 on Windows):

```text
numpy==1.26.4
pandas==2.2.3
scikit-learn==1.5.2
joblib==1.4.2
matplotlib>=3.9,<4.0
```

Install them in the activated project virtual environment:

```powershell
python -m pip install -r requirements.txt
```

### Reset local development passwords

Set `NEW_PASSWORD` in PowerShell and run the script from the project root. It asks for confirmation unless `--yes` is supplied; `--email` can be repeated to limit the reset. The script refuses `APP_ENV=production` unless `--force` is explicitly supplied. Prefer the environment variable over `--password`, which may be visible in process listings.

```powershell
$env:NEW_PASSWORD = 'YOUR_NEW_LOCAL_PASSWORD'
python -m scripts.reset_passwords --yes
```

The script hashes a separate Argon2id value for each selected account, adds one `password_reset` audit record per user, and verifies each hash without printing the password or hash. It updates only the user password and `updated_at_utc`, plus the required audit rows. Authentication uses stateless JWTs and has no stored-session table, so existing tokens are not revoked and expire normally. Failed-login throttling is process-local; restart the API process to clear any existing in-memory counters.

## Apply ML foundation migrations

The ML foundation is delivered through numbered SQL migration `db/006_ml_foundation.sql`.
Apply all pending migrations from the project root:

```powershell
python scripts/migrate.py
```

The migration script records the migration filename and checksum in `schema_migrations`,
so rerunning it leaves already-applied migrations unchanged.

## Back up and restore the database

Use the XAMPP MySQL tools, typically under `C:\xampp\mysql\bin`. The backup is written outside the repository. In PowerShell:

```powershell
$backupDir = Join-Path $env:USERPROFILE 'Documents\SigaTaclobanBackups'
New-Item -ItemType Directory -Force $backupDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backupFile = Join-Path $backupDir "sigatacloban-$stamp.sql"
& 'C:\xampp\mysql\bin\mysqldump.exe' --host=127.0.0.1 --user=sigatacloban --password --single-transaction --routines --triggers "--result-file=$backupFile" sigatacloban
if ($LASTEXITCODE -ne 0) { throw 'Database backup failed.' }
```

The dump command prompts for the database password. If XAMPP provides `mariadb-dump.exe` instead, use that executable.

If `mysqldump` is unavailable, the project also provides a Python table-and-view exporter. It uses `DATABASE_URL` without placing credentials on the command line, writes under `Documents\SigaTaclobanBackups` by default, and refuses databases containing triggers, routines, or events:

```powershell
python scripts/backup_mysql.py
```

To restore, stop the API first. Open **Command Prompt** (`cmd.exe`), substitute the actual backup path, then run:

```cmd
"C:\xampp\mysql\bin\mysql.exe" --host=127.0.0.1 --user=sigatacloban --password sigatacloban < "C:\Users\YOUR_USER\Documents\SigaTaclobanBackups\sigatacloban-YYYYMMDD-HHMMSS.sql"
```

This restores into the existing `sigatacloban` database and can overwrite its data. Confirm the target database and backup file before running the command. The MySQL client prompts for the password.

## Tests

Python route, import, role, security, and report tests use isolated SQLite databases; they do not import data into the configured XAMPP database:

```powershell
python -m pytest -q
Push-Location .\sigatacloban-web
npm test
Pop-Location
```

See [docs/limitations.md](docs/limitations.md) for what is mocked or not yet available.

## Incident CSV imports

Users with the `manage_incidents` permission can open **Import CSV** on the Incidents page. The modal validates CSV type and the server-reported 10 MB limit, uploads to `POST /api/imports/incidents`, refreshes the incident list and map after success, and shows rejected-row details. **Import history** lists previous batches and provides rejected-row CSV downloads. Import endpoints remain role-protected by the existing FastAPI permission dependency.

### Capstone source-data reconciliation and monthly panel

The source-specific importer reads `SigaTacloban_incidents_import.csv` and uses the enriched workbook only for data-quality flags (inferred/unknown barangays and casualty values recorded as N/A). Review the ID collisions before applying the authorized in-place reconciliation:

```powershell
python scripts/import_source_incidents.py --dry-run --reconcile-id-collisions
python scripts/import_source_incidents.py --reconcile-id-collisions
python scripts/build_ml_dataset.py
```

Before reconciling, the importer exports the existing rows to `data/reconciliation/pre_import_20_rows.csv` and records an audit event per updated incident. Synthetic cause, response time, coordinates, and severity remain marked in `mock_fields`; unknown, unresolved, and inferred barangay labels do not contribute to panel targets. The panel builder uses Open-Meteo archive data for the fixed Tacloban city-center coordinate (11.2433, 125.0039), leaving old incident-derived weather-cache rows intact but unused.

### Train the next-month barangay risk models

After applying the ML migration and configuring `.env`, run:

```powershell
python scripts/train_risk_model.py
```

The script backfills city-center weather for 2016-01-01 through 2025-12-31, rebuilds `data/ml_panel_preview.csv`, and evaluates the probability of at least one recorded incident in the next calendar month. It uses a chronological 2017-2022 train, 2023 validation, and 2024-2025 test split; it selects classifier hyperparameters on validation PR-AUC and reports test metrics against a smoothed historical-rate baseline. Reports and fitted joblib pipelines are saved under `reports/ml/<run_id>/`. The script records a draft model version, which remains unapproved. Models and metrics are for academic decision support only, not operational forecasting. Severity and response-time targets remain disabled because their available values are synthetic or researcher-derived.

## Saved What-If planning scenarios

Users with the `run_what_if` permission—BFP Administrator and Fire Prevention/Planning—can save private planning scenarios from the What-If page. A scenario stores its name, selected barangay, the fixed planning thresholds and seven-day window, and an optional historical planning score. Scenarios are private to their creator and are restored by selecting Load. Rename and delete actions affect only the creator's scenario.
