# OVO Energy Usage Data Scraper

A Python tool that automates downloading your OVO Energy half-hourly electricity and gas usage data across a date range and saves it to a CSV file. The scraper uses browser automation to navigate your OVO account and extract usage tables.

## Features

- **Automated data extraction**: Downloads half-hourly usage data from your OVO Energy account
- **Wide CSV format**: Outputs one row per day with 48 columns for each half-hour period (00:00, 00:30, 01:00, etc.)
- **Smart append functionality**: Automatically merges new data with existing CSV files, avoiding re-scraping of existing dates
- **Multiple fuel types**: Supports both electricity and gas usage data
- **Authentication persistence**: Saves browser session to avoid repeated logins
- **Rate limiting detection**: Automatically detects and handles OVO's rate limiting
- **Debug mode**: Captures HTML and network traffic for troubleshooting
- **Flexible date ranges**: Scrape anything from a few days to a full year of data

## Output Format

The script outputs a "wide" CSV format with:
- **date**: The date (YYYY-MM-DD)
- **00:00, 00:30, 01:00, 01:30, ..., 23:30**: 48 columns representing each half-hour period with kWh usage values

Example:
```csv
date,00:00,00:30,01:00,01:30,...,23:00,23:30
2025-07-02,0.15,0.11,0.13,0.13,...,0.15,0.13
2025-07-03,0.35,0.27,0.11,0.11,...,0.17,0.16
```

## Setup

### Prerequisites
- Python 3.10 or higher
- An OVO Energy account with online access

### Installation

1. Clone this repository:
```bash
git clone https://github.com/zotty/OvoEnergy-useage-data-scraper.git
cd OvoEnergy-useage-data-scraper
```

2. Create and activate a virtual environment (recommended):
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

3. Install dependencies:
```powershell
pip install -r requirements.txt
python -m playwright install chromium
```

## Authentication

### First-time setup (Interactive Login)
Save your browser session after logging in manually:

```powershell
python .\src\ovo_scraper.py --login --storage .\auth\storage_state.json
```

This opens a browser window where you log in to your OVO account. Once logged in and your dashboard loads, return to the terminal and press Enter. Your session will be saved for future use.

### Automated Login (Optional)
For automated login using credentials (stored in environment variables for security):

```powershell
$env:OVO_EMAIL = "your.email@example.com"
$env:OVO_PASSWORD = "your-password"
python .\src\ovo_scraper.py --login-auto --storage .\auth\storage_state.json
```

**Note**: Automated login may not work if MFA is enabled. Use interactive login (`--login`) instead.

## Usage

### Basic Usage
Download electricity usage data for a date range:

```powershell
python .\src\ovo_scraper.py --fuel electricity --start 2024-07-01 --end 2025-06-30 --out .\my_usage.csv --storage .\auth\storage_state.json
```

### Command Line Options

| Option | Description | Default |
|--------|-------------|---------|
| `--fuel` | Type of usage data (`electricity` or `gas`) | `electricity` |
| `--start` | Start date (YYYY-MM-DD) | Required |
| `--end` | End date (YYYY-MM-DD) | Required |
| `--out` | Output CSV file path | `ovo_usage.csv` |
| `--storage` | Path to browser session file | `auth/storage_state.json` |
| `--overwrite` | Overwrite output file instead of appending | `false` (appends by default) |
| `--debug` | Save debug files (HTML, network traffic) | `false` |
| `--base` | Override base URL (for paym.ovoenergy.com users) | Auto-detected |

### Examples

**Download gas usage data:**
```powershell
python .\src\ovo_scraper.py --fuel gas --start 2024-01-01 --end 2024-12-31 --out .\gas_usage.csv --storage .\auth\storage_state.json
```

**Overwrite existing file instead of appending:**
```powershell
python .\src\ovo_scraper.py --start 2024-07-01 --end 2024-07-31 --out .\july_usage.csv --storage .\auth\storage_state.json --overwrite
```

**Enable debug mode for troubleshooting:**
```powershell
python .\src\ovo_scraper.py --start 2024-07-01 --end 2024-07-05 --out .\test.csv --storage .\auth\storage_state.json --debug
```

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

## File Structure

```
OvoEnergy-useage-data-scraper/
 src/
    ovo_scraper.py          # Main scraper script
 auth/
    storage_state.json      # Browser session storage (created after login)
 .debug/                     # Debug output directory (created when using --debug)
 requirements.txt            # Python dependencies
 README.md                   # This file
 .gitignore                 # Git ignore file
```

