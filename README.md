# OVO Usage Scraper

This small tool automates downloading your OVO daily usage tables ("before midday" and "after midday") across a date range and saves them to a single CSV.

Notes:
- You must have an OVO account. The script uses your logged-in browser storage (cookies) saved to a local file.
- It navigates the same daily Usage page you see in the portal.
- Selectors are resilient but may need tweaks if OVO changes the page.

## Setup

1) Create and activate a Python 3.10+ environment.

2) Install dependencies:

```powershell
pip install -r requirements.txt
python -m playwright install chromium
```

## First-time login (one-off)
Save a storage_state after logging in manually:

```powershell
python .\src\ovo_scraper.py --login --storage .\auth\storage_state.json
```

A browser window opens. Log in to OVO, wait for your dashboard to load, then return to the console and press Enter. Your cookies/session will be saved to `auth/storage_state.json`.

Alternatively, attempt a non-interactive login using local environment variables (safer than typing secrets on the CLI):

```powershell
$env:OVO_EMAIL = "your.email@example.com"
$env:OVO_PASSWORD = "your-password"
& ".\.venv\Scripts\python.exe" .\src\ovo_scraper.py --login-auto --storage .\auth\storage_state.json
```

Notes:
- If MFA or extra verification is required, automated login may not succeed; use `--login` instead.
- Do NOT commit credentials. Environment variables avoid storing secrets in your history.

## Run the scraper
Pick your range (for ~1 year). For example, July 1, 2024 through June 30, 2025:

```powershell
python .\src\ovo_scraper.py --fuel electricity --start 2024-07-01 --end 2025-06-30 --out .\ovo_usage.csv --storage .\auth\storage_state.json
```

The output CSV columns are:
- date
- time_period ("before midday" / "after midday")
- slot_start (e.g., 00:00)
- slot_end (e.g., 00:30)
- kwh (as text from the table)
- cost (if present)
- unit (kwh)

## Interactive navigation (optional)
If the scraper isn’t reaching the exact daily usage view, use interactive mode to open a headed browser with your session, navigate yourself, then press Enter to capture the final URL and network calls. Artifacts are saved in `.debug/`.

```powershell
python .\src\ovo_scraper.py --navigate --storage .\auth\storage_state.json --debug
```

You can provide a starting URL:

```powershell
python .\src\ovo_scraper.py --navigate --start-url "https://account.ovoenergy.com/usage?fuel=electricity&date=2025-07-01&datePeriod=daily&unit=kwh" --storage .\auth\storage_state.json --debug
```

Artifacts written:
- `interactive-*-current-url.txt` – the exact URL after your navigation
- `interactive-*-graphql-*.json` – GraphQL responses captured as you navigated
- `interactive-*-graphql-urls.txt` – list of GraphQL URLs requested

## Tips
- If you get empty data for a day, it may be a missing reading day or the UI changed. You can open the same date in your browser to verify.
- If the session expires, re-run with `--login` to refresh storage.
- To scrape gas, pass `--fuel gas`.
- If your account is served from `paym.ovoenergy.com`, pass `--base https://paym.ovoenergy.com/usage` when scraping.
- Use interactive mode first to discover the exact working URL format for your account, then reuse it as the base.

## Disclaimer
This script automates your own account access. Please respect OVO's terms of service.
