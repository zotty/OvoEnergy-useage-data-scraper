import asyncio
from datetime import date, datetime, timedelta
from typing import List, Dict, Optional, Tuple
import csv
import sys
import re
import json
import os
import asyncio

from dateutil.parser import isoparse
from playwright.async_api import async_playwright, BrowserContext, Page

BASE_URL = "https://account.ovoenergy.com/usage"

# Contract
# inputs: date range, fuel (electricity/gas), output csv path, storage_state path
# outputs: CSV with columns: date,time_period,slot_start,slot_end,kwh,cost(optional),unit
# error modes: auth expired, page structure changed, missing day data

class RateLimitedError(Exception):
    pass


def daterange(start: date, end: date):
    cur = start
    while cur <= end:
        yield cur
        cur += timedelta(days=1)


async def ensure_logged_in(storage_state_path: str) -> None:
    """
    Opens a headed browser for the user to log in once, then saves storage state.
    Run when storage state is missing/expired.
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()
        await page.goto("https://account.ovoenergy.com/")
        print("Please log in manually, then press Enter here once your dashboard has loaded...")
        input()
        await context.storage_state(path=storage_state_path)
        await browser.close()


async def create_context(p, storage_state_path: str) -> BrowserContext:
    browser = await p.chromium.launch(headless=True)
    context = await browser.new_context(storage_state=storage_state_path)
    return context


async def ensure_logged_in_with_credentials(storage_state_path: str, username: str, password: str) -> None:
    """
    Attempt automated login using provided credentials and save storage state.
    Notes:
    - If MFA or unexpected flows appear, this may fail; fall back to --login.
    - Credentials should be supplied via environment variables or flags locally.
    """
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context()
        page = await context.new_page()

        # Go to account home; it should redirect or have a sign-in link
        await page.goto("https://account.ovoenergy.com/")

        # Try to accept cookie banner if present
        try:
            accept = page.locator("#accept-recommended-btn-handler")
            if await accept.count() > 0:
                await accept.click()
        except Exception:
            pass

        # Try common entry points to the sign-in form
        try:
            # If already redirected to a login form, great. Otherwise click a sign-in button/link.
            sign_in = page.get_by_role("link", name=re.compile("sign|log", re.I))
            if await sign_in.count() > 0:
                await sign_in.first.click()
        except Exception:
            pass

        # Fill email/username
        filled = False
        try:
            await page.wait_for_selector("#username, input[type=email], input[name*=email i]", timeout=8000)
            for locator in [
                page.locator("#username"),
                page.get_by_label("Email", exact=False),
                page.get_by_placeholder("Email", exact=False),
                page.locator("input[type=email]"),
                page.locator("input[name*=email i]")
            ]:
                if await locator.count() > 0:
                    await locator.first.fill(username)
                    filled = True
                    break
        except Exception:
            pass
        if not filled:
            # Fallback to a generic text input if needed
            try:
                await page.get_by_role("textbox").first.fill(username)
                filled = True
            except Exception:
                pass

        # Fill password
        filled_pw = False
        try:
            await page.wait_for_selector("#password, input[type=password]", timeout=8000)
            for locator in [
                page.locator("#password"),
                page.get_by_label("Password", exact=False),
                page.get_by_placeholder("Password", exact=False),
                page.locator("input[type=password]")
            ]:
                if await locator.count() > 0:
                    await locator.first.fill(password)
                    filled_pw = True
                    break
        except Exception:
            pass

        # Submit
        submitted = False
        # Prefer the form's submit button by id if present
        for btn in [
            page.locator("#enter"),
            page.get_by_role("button", name=re.compile("sign in|log in|continue|submit", re.I)),
            page.locator("input[type=submit]"),
        ]:
            try:
                if await btn.count() > 0:
                    await btn.first.click()
                    submitted = True
                    break
            except Exception:
                continue

        # Wait for navigation to an authenticated area
        try:
            await page.wait_for_load_state("networkidle")
        except Exception:
            pass

        # Heuristic: if we can open the usage page and it loads without redirecting to login, assume success
        try:
            await page.goto("https://account.ovoenergy.com/usage")
            await page.wait_for_load_state("networkidle")
            # If login form still present, try paym domain
            if await page.locator("form[name=loginForm], #username, #password").count() > 0:
                await page.goto("https://paym.ovoenergy.com/usage")
                await page.wait_for_load_state("networkidle")
        except Exception:
            pass

        # Verify authenticated: login form should not be visible on either domain
        auth_ok = True
        try:
            if await page.locator("form[name=loginForm], #username, #password").count() > 0:
                auth_ok = False
        except Exception:
            pass

        if not auth_ok:
            print("Automated login may have failed (login form still visible). Try --login for manual sign-in.")
        else:
            # Save storage state
            await context.storage_state(path=storage_state_path)
            print(f"Saved storage to {storage_state_path}")
        await browser.close()


async def interactive_navigate(storage_state_path: str, start_url: Optional[str] = None, debug_dir: Optional[str] = None) -> None:
    """Open a headed browser with existing session for manual navigation.
    When you press Enter in this terminal, capture the current page URL and any
    GraphQL responses to the debug directory for analysis.
    """
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    debug_dir = debug_dir or os.path.join(os.getcwd(), ".debug")
    os.makedirs(debug_dir, exist_ok=True)
    url_log_file = os.path.join(debug_dir, f"interactive-{ts}-graphql-urls.txt")
    url_out_file = os.path.join(debug_dir, f"interactive-{ts}-current-url.txt")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        context = await browser.new_context(storage_state=storage_state_path if os.path.exists(storage_state_path) else None)
        page = await context.new_page()

        # Capture GraphQL requests and responses while you navigate
        gql_urls: List[str] = []
        counters = {"req": 0, "resp": 0}

        async def _save_req(req):
            try:
                idx = counters["req"]; counters["req"] += 1
                post = req.post_data or ""
                # Try to pretty print JSON bodies
                out_path = os.path.join(debug_dir, f"interactive-{ts}-graphql-req-{idx}.json")
                try:
                    parsed = json.loads(post)
                    with open(out_path, "w", encoding="utf-8") as jf:
                        json.dump(parsed, jf, ensure_ascii=False, indent=2)
                except Exception:
                    # Fallback to raw
                    with open(os.path.join(debug_dir, f"interactive-{ts}-graphql-req-{idx}.txt"), "w", encoding="utf-8") as tf:
                        tf.write(post)
            except Exception:
                pass

        def _on_request(req):
            try:
                if "api.eu1.prod.kaluza.com/graphql" in req.url and req.method == "POST":
                    if counters["req"] < 50:
                        asyncio.create_task(_save_req(req))
            except Exception:
                pass

        async def _save_resp(resp):
            idx = counters["resp"]; counters["resp"] += 1
            gql_urls.append(resp.url)
            try:
                data = await resp.json()
                with open(os.path.join(debug_dir, f"interactive-{ts}-graphql-resp-{idx}.json"), "w", encoding="utf-8") as jf:
                    json.dump(data, jf, ensure_ascii=False, indent=2)
            except Exception:
                try:
                    body = await resp.body()
                    with open(os.path.join(debug_dir, f"interactive-{ts}-graphql-resp-{idx}.bin"), "wb") as bf:
                        bf.write(body)
                except Exception:
                    pass

        def _on_response(resp):
            try:
                if "api.eu1.prod.kaluza.com/graphql" in resp.url and resp.request.method == "POST":
                    if counters["resp"] < 50:
                        asyncio.create_task(_save_resp(resp))
            except Exception:
                pass

        page.on("request", _on_request)
        page.on("response", _on_response)

        target = start_url or "https://account.ovoenergy.com/usage"
        print(f"Opening browser to: {target}")
        await page.goto(target, wait_until="load")
        print("\nInteractive mode: Navigate to the desired usage view (daily).\n"
              "When ready, return here and press Enter to capture the current URL and requests...")
        try:
            await asyncio.get_event_loop().run_in_executor(None, sys.stdin.readline)
        except Exception:
            pass
        # Save current URL and HTML
        try:
            with open(url_out_file, "w", encoding="utf-8") as fh:
                fh.write(page.url + "\n")
        except Exception:
            pass
        try:
            html = await page.content()
            with open(os.path.join(debug_dir, f"interactive-{ts}-page.html"), "w", encoding="utf-8") as hf:
                hf.write(html)
        except Exception:
            pass
        # Save URL list
        if gql_urls:
            try:
                with open(url_log_file, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(gql_urls))
            except Exception:
                pass
        print(f"Captured URL -> {url_out_file}\nCaptured GraphQL -> {debug_dir}")
        await browser.close()

async def resolve_usage_base(page: Page, test_date: date, fuel: str, unit: str = "kwh") -> str:
    """Try both account and paym domains and return the one that appears authenticated."""
    def build_url(base: str) -> str:
        params = {
            "fuel": fuel,
            "date": test_date.isoformat(),
            "datePeriod": "daily",
            "unit": unit,
        }
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return f"{base}?{query}"

    for base in ["https://account.ovoenergy.com/usage", "https://paym.ovoenergy.com/usage"]:
        try:
            url = build_url(base)
            await page.goto(url)
            await page.wait_for_load_state("networkidle")
            # If login form detected, skip
            if await page.locator("form[name=loginForm], #username, #password").count() > 0:
                continue
            # Accept cookies if banner visible
            try:
                accept = page.locator("#accept-recommended-btn-handler")
                if await accept.count() > 0:
                    await accept.click()
            except Exception:
                pass
            return base
        except Exception:
            continue
    # Default to account if nothing worked
    return "https://account.ovoenergy.com/usage"


async def scrape_day(page: Page, fuel: str, the_date: date, unit: str = "kwh", debug_dir: Optional[str] = None, base_url: Optional[str] = None) -> List[Dict]:
    params = {
        "fuel": fuel,
        "date": the_date.isoformat(),
        "datePeriod": "daily",
        "unit": unit,
    }
    # Build URL with query params
    query = "&".join(f"{k}={v}" for k, v in params.items())
    base = base_url or BASE_URL
    url = f"{base}?{query}"

    # Optional debugging: set up GraphQL capture BEFORE navigation so we don't miss them
    url_log: List[str] = []
    capture_tasks: List[asyncio.Task] = []
    # Maintain separate counters to avoid mixing request/response numbering
    capture_counter = {"req": 0, "resp": 0}
    urls_log_path = None
    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
        urls_log_path = os.path.join(debug_dir, f"usage-{the_date.isoformat()}-json-urls.txt")

        async def _dump_graphql_request(req):
            try:
                idx = capture_counter["req"]; capture_counter["req"] += 1
                # Save request body
                post = req.post_data or ""
                try:
                    parsed = json.loads(post)
                    with open(os.path.join(debug_dir, f"usage-{the_date.isoformat()}-graphql-req-{idx}.json"), "w", encoding="utf-8") as jf:
                        json.dump(parsed, jf, ensure_ascii=False, indent=2)
                except Exception:
                    with open(os.path.join(debug_dir, f"usage-{the_date.isoformat()}-graphql-req-{idx}.txt"), "w", encoding="utf-8") as tf:
                        tf.write(post)
            except Exception:
                pass

        async def _dump_graphql_response(resp):
            try:
                # Small guard to avoid excessive files
                idx = capture_counter["resp"]
                capture_counter["resp"] += 1
                # Log URL
                url_log.append(resp.url)
                try:
                    data = await resp.json()
                    with open(os.path.join(debug_dir, f"usage-{the_date.isoformat()}-graphql-resp-{idx}.json"), "w", encoding="utf-8") as jf:
                        json.dump(data, jf, ensure_ascii=False, indent=2)
                except Exception:
                    try:
                        body = await resp.body()
                        with open(os.path.join(debug_dir, f"usage-{the_date.isoformat()}-graphql-resp-{idx}.bin"), "wb") as bf:
                            bf.write(body)
                    except Exception:
                        pass
            except Exception:
                pass

        def _on_request(req):
            try:
                if "api.eu1.prod.kaluza.com/graphql" in req.url and req.method == "POST":
                    if capture_counter["req"] < 20:
                        task = asyncio.create_task(_dump_graphql_request(req))
                        capture_tasks.append(task)
            except Exception:
                pass

        def _on_response(resp):
            try:
                if "api.eu1.prod.kaluza.com/graphql" in resp.url and resp.request.method == "POST":
                    if capture_counter["resp"] < 20:
                        task = asyncio.create_task(_dump_graphql_response(resp))
                        capture_tasks.append(task)
            except Exception:
                pass

        page.on("request", _on_request)
        page.on("response", _on_response)

    await page.goto(url)

    # Wait for tables region to be visible; adjust selectors as needed
    # We'll search for tables under headings containing 'before midday' and 'after midday'
    # Use data-testid if present; fallback to text matching.
    await page.wait_for_load_state("networkidle")
    # Detect outage/rate-limit message early
    try:
        body_text = (await page.text_content("body")) or ""
        if re.search(r"we\s*'?re\s+very\s+sorry\s+that\s+you\s+can\'?t\s+log\s+in\s+to\s+your\s+account\s+at\s+the\s+moment", body_text, re.I):
            raise RateLimitedError("OVO outage/rate-limit message detected.")
    except RateLimitedError:
        raise
    except Exception:
        pass
    # Give React/UI time to render usage tables if they load after network idle
    try:
        await page.wait_for_timeout(800)
    except Exception:
        pass

    # If debug, write HTML and capture a few GraphQL response bodies/URLs
    results: List[Dict] = []
    if debug_dir:
        # Wait a touch longer for UI
        try:
            await page.wait_for_timeout(1200)
        except Exception:
            pass
        try:
            html = await page.content()
            with open(os.path.join(debug_dir, f"usage-{the_date.isoformat()}.html"), "w", encoding="utf-8") as fh:
                fh.write(html)
        except Exception:
            pass
        # Ensure any capture tasks complete briefly and log URLs
        try:
            if capture_tasks:
                await asyncio.wait(capture_tasks, timeout=2.5)
        except Exception:
            pass
        if url_log:
            try:
                with open(urls_log_path, "w", encoding="utf-8") as fh:
                    for u in url_log:
                        fh.write(u + "\n")
            except Exception:
                pass

    async def parse_section(time_label: str, name_pattern: str) -> List[Dict]:
        entries: List[Dict] = []
        # Look for heading by text
        import re as _re
        heading = page.get_by_role("heading", name=_re.compile(name_pattern, _re.I))
        if await heading.count() == 0:
            return entries
        # Find the first table that follows this heading
        section = heading.first
        table = section.locator("xpath=following::table[1]")
        if await table.count() == 0:
            # fallback: any table within the same ancestor container
            table = section.locator("xpath=ancestor::*//table[1]")
        if await table.count() == 0:
            return entries

        # Helper: parse '12:30am'/'7:00pm' into minutes since midnight, then to HH:MM
        def _time_label_to_range_30m(lbl: str) -> Tuple[str, str]:
            m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*([ap]m)\s*$", lbl, re.I)
            if not m:
                return "", ""
            hh = int(m.group(1))
            mm = int(m.group(2))
            ap = m.group(3).lower()
            if ap == "am":
                if hh == 12:
                    hh = 0
            else:  # pm
                if hh != 12:
                    hh = (hh + 12) % 24
            start_total = hh * 60 + mm
            end_total = (start_total + 30) % (24 * 60)
            def fmt(total: int) -> str:
                return f"{total // 60:02d}:{total % 60:02d}"
            return fmt(start_total), fmt(end_total)

        rows = table.locator("tbody tr")
        n = await rows.count()
        for i in range(n):
            row = rows.nth(i)
            # Time is in a th with data-testid rowHeader, value is in the first td
            time_el = row.locator("th[data-testid=rowHeader] span[data-testid=usage-table-date]")
            val_el = row.locator("td span[data-testid=usage-table-data]")
            time_text = (await time_el.inner_text()).strip() if await time_el.count() > 0 else ""
            kwh_text = (await val_el.inner_text()).strip() if await val_el.count() > 0 else ""

            # Fallback to previous cells-based approach if selectors don't match
            if not time_text or not kwh_text:
                cells = row.locator("td")
                c = await cells.count()
                if c == 0:
                    continue
                time_text = (await cells.nth(0).inner_text()).strip()
                kwh_text = (await cells.nth(1).inner_text()).strip() if c > 1 else ""

            # Compute 30-min slot range from a single time label, else handle 'HH:MM - HH:MM'
            slot_start = ""
            slot_end = ""
            if re.search(r"am|pm", time_text, re.I):
                slot_start, slot_end = _time_label_to_range_30m(time_text)
            elif "-" in time_text:
                parts = [p.strip() for p in time_text.split("-", 1)]
                if len(parts) == 2:
                    slot_start, slot_end = parts

            # Strip unit from kWh text e.g. '0.15 kWh' -> '0.15'
            kwh_text_clean = kwh_text
            m_kwh = re.match(r"^\s*([0-9]*\.?[0-9]+)\s*kwh\s*$", kwh_text, re.I)
            if m_kwh:
                kwh_text_clean = m_kwh.group(1)

            entry = {
                "date": the_date.isoformat(),
                "time_period": time_label,
                "slot_start": slot_start,
                "slot_end": slot_end,
                "kwh": kwh_text_clean,
                "cost": "",  # cost not shown in table
                "unit": unit,
            }
            entries.append(entry)
        return entries

    before = await parse_section("before midday", r"before\s*midday")
    after = await parse_section("after midday", r"after\s*midday")
    results.extend(before)
    results.extend(after)

    # Fallback: if nothing found, parse any visible tables and infer time rows
    if not results:
        tables = page.locator("table:visible")
        tcount = await tables.count()
        inferred: List[Dict] = []
        for ti in range(tcount):
            table = tables.nth(ti)
            rows = table.locator("tbody tr")
            n = await rows.count()
            if n == 0:
                continue
            for i in range(n):
                row = rows.nth(i)
                cells = row.locator("td")
                c = await cells.count()
                if c == 0:
                    continue
                time_text = (await cells.nth(0).inner_text()).strip()
                # Match time range like 00:00 - 00:30 (flexible whitespace)
                if not re.match(r"^\d{2}:\d{2}\s*-\s*\d{2}:\d{2}$", time_text):
                    continue
                kwh_text = (await cells.nth(1).inner_text()).strip() if c > 1 else ""
                cost_text = (await cells.nth(2).inner_text()).strip() if c > 2 else ""
                parts = [p.strip() for p in re.split(r"-", time_text, maxsplit=1)]
                slot_start = parts[0] if len(parts) == 2 else ""
                slot_end = parts[1] if len(parts) == 2 else ""
                inferred.append({
                    "date": the_date.isoformat(),
                    # Assign time_period by table index if unknown: first half-day table -> before, others -> after
                    "time_period": "before midday" if ti == 0 else "after midday",
                    "slot_start": slot_start,
                    "slot_end": slot_end,
                    "kwh": kwh_text,
                    "cost": cost_text,
                    "unit": unit,
                })
        results.extend(inferred)

    return results


async def run(fuel: str, start_date: str, end_date: str, output_csv: str, storage_state_path: str, unit: str = "kwh", debug: bool = False, base: Optional[str] = None, overwrite: bool = False):
    start = isoparse(start_date).date()
    end = isoparse(end_date).date()

    async with async_playwright() as p:
        context = await create_context(p, storage_state_path)
        page = await context.new_page()

        all_rows: List[Dict] = []
        debug_dir: Optional[str] = ".debug" if debug else None
        # Resolve base URL if not provided
        resolved_base = base
        if not resolved_base:
            try:
                resolved_base = await resolve_usage_base(page, start, fuel, unit)
                print(f"Using base: {resolved_base}")
            except Exception:
                resolved_base = BASE_URL
        for d in daterange(start, end):
            try:
                day_rows = await scrape_day(page, fuel, d, unit, debug_dir=debug_dir, base_url=resolved_base)
                if not day_rows:
                    print(f"No rows for {d}")
                all_rows.extend(day_rows)
            except RateLimitedError as e:
                print(str(e))
                print("Stopping now; likely rate limited. Try again tomorrow.")
                break
            except Exception as e:
                print(f"Error on {d}: {e}")
                continue

        # Pivot new data to have one row per day
        new_data_by_day: Dict[str, Dict[str, str]] = {}
        for row in all_rows:
            day = row["date"]
            if day not in new_data_by_day:
                new_data_by_day[day] = {}
            # Use slot_start as the time key, e.g. "00:30"
            if row["slot_start"]:
                new_data_by_day[day][row["slot_start"]] = row["kwh"]

        # Define headers: date + 48 half-hour slots
        time_slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]
        fieldnames = ["date"] + time_slots

        # Read existing data if not overwriting, to merge/upsert
        final_data_by_day: Dict[str, Dict[str, str]] = {}
        if not overwrite and os.path.isfile(output_csv):
            try:
                with open(output_csv, "r", newline="", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    # Ensure fieldnames match what we expect
                    if set(reader.fieldnames or []) == set(fieldnames):
                        for row in reader:
                            date_key = row.pop("date", None)
                            if date_key:
                                final_data_by_day[date_key] = row
                    else:
                        print(f"Warning: CSV {output_csv} has mismatched headers. Overwriting.")

            except (IOError, csv.Error) as e:
                print(f"Warning: Could not read existing CSV {output_csv}. It might be corrupted. Overwriting. Error: {e}")

        # Merge new data into existing data
        final_data_by_day.update(new_data_by_day)

        # Write pivoted CSV
        with open(output_csv, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            # Sort by date
            for day, slots in sorted(final_data_by_day.items()):
                row_to_write = {"date": day}
                row_to_write.update(slots)
                writer.writerow(row_to_write)

        await context.close()


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="OVO usage scraper (daily)")
    parser.add_argument("--fuel", default="electricity", choices=["electricity", "gas"])
    parser.add_argument("--start", required=False, help="Start date YYYY-MM-DD")
    parser.add_argument("--end", required=False, help="End date YYYY-MM-DD")
    parser.add_argument("--out", default="ovo_usage.csv", help="Output CSV path")
    parser.add_argument("--storage", default="auth/storage_state.json", help="Path to Playwright storage state JSON")
    parser.add_argument("--login", action="store_true", help="Run an interactive login to refresh storage state")
    parser.add_argument("--login-auto", action="store_true", help="Attempt automated login using credentials")
    parser.add_argument("--username", default=None, help="OVO username/email (prefer env var OVO_EMAIL)")
    parser.add_argument("--password", default=None, help="OVO password (prefer env var OVO_PASSWORD)")
    parser.add_argument("--debug", action="store_true", help="Dump HTML and JSON URLs per day to .debug/")
    parser.add_argument("--navigate", action="store_true", help="Open a headed browser for manual navigation; captures URL and GraphQL traffic")
    parser.add_argument("--start-url", default=None, help="Optional URL to open first in --navigate mode")
    parser.add_argument("--base", default=None, help="Override usage base URL (account/paym). Example: https://paym.ovoenergy.com/usage")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite the output file instead of appending/merging")

    args = parser.parse_args(argv)

    if args.login:
        asyncio.run(ensure_logged_in(args.storage))
        print(f"Saved storage to {args.storage}")
        return 0

    if args.navigate:
        debug_dir = ".debug" if args.debug else None
        asyncio.run(interactive_navigate(args.storage, start_url=args.start_url, debug_dir=debug_dir))
        return 0

    if args.login_auto:
        import os
        username = args.username or os.environ.get("OVO_EMAIL")
        password = args.password or os.environ.get("OVO_PASSWORD")
        if not username or not password:
            print("Missing credentials. Provide --username/--password or set OVO_EMAIL/OVO_PASSWORD env vars.")
            return 2
        asyncio.run(ensure_logged_in_with_credentials(args.storage, username, password))
        print(f"Saved storage to {args.storage}")
        return 0

    # Validate required args for scraping mode
    if not args.start or not args.end:
        print("Missing --start/--end. Provide dates to scrape, or use --login / --login-auto to only authenticate.")
        return 2

    asyncio.run(run(args.fuel, args.start, args.end, args.out, args.storage, debug=args.debug, base=args.base, overwrite=args.overwrite))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
