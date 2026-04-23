"""
THIS IS A:
Grant Deadline Scraper — fundsforngospremium.com
Scrapes grants with filter support → writes to Google Sheets → flags closing deadlines.

Setup:
  pip install playwright gspread google-auth python-dotenv
  playwright install chromium

Google Sheets auth:
  1. console.cloud.google.com → New project
  2. Enable Google Sheets API + Google Drive API
  3. Create Service Account → download JSON key
  4. Share your Google Sheet with the service account email
  5. Set GOOGLE_CREDS_JSON in .env
  
"""

import os
import asyncio
from datetime import datetime
from dotenv import load_dotenv
from playwright.async_api import async_playwright, Page
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

# ── Config ─────────────────────────────────────────────────────────────────
LOGIN_URL     = "https://grants.fundsforngospremium.com/login"
SEARCH_URL    = "https://grants.fundsforngospremium.com/advancesearch"
EMAIL         = os.getenv("FUNDSFORNGOS_EMAIL")
PASSWORD      = os.getenv("FUNDSFORNGOS_PASSWORD")
GOOGLE_CREDS  = os.getenv("GOOGLE_CREDS_JSON")
SHEET_NAME    = os.getenv("SHEET_NAME", "Safina Grant Tracker")
WARNING_DAYS  = int(os.getenv("WARNING_DAYS", "14"))
HEADLESS      = os.getenv("HEADLESS", "true").lower() == "true"

# ── Filters — edit these to match what you select on the site ──────────────
# Set to None or [] to skip a filter
FILTERS = {
    "regions":        ["Africa"],
    "countries":      ["Kenya"],
    "sectors":        [
        "Agriculture Food & Nutrition",
        "Civil Society Development",
        "Community Development",
        "Economic Development",
        "Education",
        "Environment",
        "Health",
        "Information Technology",        # exact DOM label
        "Innovation",
        "Leadership",
        "Livelihood",
        "Poverty Alleviation",
        "Sustainable Development",
        "Women & Gender",
    ],
    "opportunity_types": [
        "Awards, Prizes and Challenges",  # exact DOM label
        "Scholarship",
        "Events",
        "Grant",
        "Training",
        "Fellowship",
    ],
    "grant_sizes":    ["$10,000 to $100,000", "$1000 to $10,000", "Less than $1000"],  # exact DOM labels
    "donor_agency":   None,        # e.g. "USAID" — None = all
    "ongoing_only":   True,
    "include_expired": False,
}
# ───────────────────────────────────────────────────────────────────────────

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]


def parse_date(raw: str) -> datetime | None:
    for fmt in ["%B %d, %Y", "%d %B %Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"]:
        try:
            return datetime.strptime(raw.strip(), fmt)
        except ValueError:
            continue
    return None


def days_remaining(deadline: datetime) -> int:
    return (deadline.date() - datetime.today().date()).days


def flag_status(days: int) -> str:
    if days < 0:
        return "Closed"
    elif days <= WARNING_DAYS:
        return f"URGENT — {days}d left"
    elif days <= WARNING_DAYS * 2:
        return f"Soon — {days}d left"
    else:
        return f"Open — {days}d left"


async def login(page: Page):
    await page.goto(LOGIN_URL, wait_until="networkidle")
    await page.fill('input[type="email"], input[name="email"]', EMAIL)
    await page.fill('input[type="password"], input[name="password"]', PASSWORD)
    await page.click('button[type="submit"], input[type="submit"]')
    await page.wait_for_load_state("networkidle")
    print("Logged in")


async def select_multiselect(page: Page, nth: int, values: list[str]):
    """
    Open the nth multi-select dropdown on the filter row and pick values.
    nth is 1-based, matching left-to-right order on the page.
    """
    if not values:
        return
    # The filter dropdowns are react-select style controls
    controls = page.locator('[class*="control"]')
    control = controls.nth(nth - 1)
    await control.click()
    await page.wait_for_timeout(400)
    for value in values:
        option = page.locator(f'[class*="option"]').filter(has_text=value)
        try:
            await option.first.click(timeout=3000)
            await page.wait_for_timeout(200)
        except Exception:
            print(f"  Could not select: '{value}' — skipping")
    await page.keyboard.press("Escape")
    await page.wait_for_timeout(300)


async def apply_filters(page: Page):
    print("Applying filters...")

    # Dropdown order left to right (confirmed from DOM):
    # 1: Region, 2: Country, 3: Sectors, 4: Opportunity Type, 5: Grant Size, 6: Donor Agency
    if FILTERS.get("regions"):
        await select_multiselect(page, 1, FILTERS["regions"])
    if FILTERS.get("countries"):
        await select_multiselect(page, 2, FILTERS["countries"])
    if FILTERS.get("sectors"):
        await select_multiselect(page, 3, FILTERS["sectors"])
    if FILTERS.get("opportunity_types"):
        await select_multiselect(page, 4, FILTERS["opportunity_types"])
    if FILTERS.get("grant_sizes"):
        await select_multiselect(page, 5, FILTERS["grant_sizes"])

    # Donor Agency — 6th control (0-based index 5)
    if FILTERS.get("donor_agency"):
        donor_input = page.locator('[class*="control"]').nth(5)
        await donor_input.click()
        await page.keyboard.type(FILTERS["donor_agency"])
        await page.wait_for_timeout(500)
        option = page.locator('[class*="option"]').filter(has_text=FILTERS["donor_agency"])
        try:
            await option.first.click(timeout=3000)
        except Exception:
            pass

    # Ongoing Grants toggle
    try:
        ongoing = page.locator('label:has-text("Ongoing Grants") input, label:has-text("Ongoing Grants") + input')
        is_on = await ongoing.first.is_checked()
        if FILTERS.get("ongoing_only") != is_on:
            await page.locator('label:has-text("Ongoing Grants")').click()
    except Exception:
        pass

    # Include Expired toggle
    try:
        expired = page.locator('label:has-text("Include Expired") input, label:has-text("Include Expired") + input')
        is_on = await expired.first.is_checked()
        if FILTERS.get("include_expired") != is_on:
            await page.locator('label:has-text("Include Expired")').click()
    except Exception:
        pass

    await page.click('button:has-text("Search")')
    await page.wait_for_load_state("networkidle")
    await page.wait_for_timeout(1000)
    print("Filters applied and search executed")


async def scrape_grants(page: Page) -> list[dict]:
    grants = []
    page_num = 1

    while True:
        print(f"  Page {page_num}...")
        try:
            await page.wait_for_selector(
                '[class*="grant-card"], [class*="grant-item"], .col-md-6 > .card, .grants-list > div',
                timeout=15000,
            )
        except Exception:
            print("  No grant cards found — run with HEADLESS=false to inspect selectors")
            break

        cards = await page.query_selector_all(
            '[class*="grant-card"], [class*="grant-item"], .col-md-6 > .card, .grants-list > div'
        )
        if not cards:
            break

        for card in cards:
            try:
                # Title and link
                title_el = await card.query_selector('a[href*="grant"], h3 a, h4 a, [class*="title"] a, a')
                title = (await title_el.inner_text()).strip() if title_el else "Unknown"
                href = await title_el.get_attribute("href") if title_el else ""
                if href and not href.startswith("http"):
                    href = "https://grants.fundsforngospremium.com" + href

                # Parse structured fields from card text
                full_text = await card.inner_text()
                lines = [l.strip() for l in full_text.splitlines() if l.strip()]

                def extract(prefix):
                    for line in lines:
                        if line.startswith(prefix):
                            return line[len(prefix):].strip()
                    return ""

                category     = extract("Category:")
                donor_agency = extract("Donor Agency:")
                grant_size   = extract("Grant Size:")
                post_date    = extract("Post Date:")
                deadline_raw = extract("Deadline Date:")

                deadline_dt = parse_date(deadline_raw) if deadline_raw else None
                days = days_remaining(deadline_dt) if deadline_dt else None

                grants.append({
                    "title":          title,
                    "category":       category,
                    "donor_agency":   donor_agency,
                    "grant_size":     grant_size,
                    "post_date":      post_date,
                    "deadline":       deadline_dt.strftime("%Y-%m-%d") if deadline_dt else deadline_raw or "N/A",
                    "days_remaining": days if days is not None else "",
                    "status":         flag_status(days) if days is not None else "No date",
                    "link":           href,
                    "scraped_at":     datetime.now().strftime("%Y-%m-%d %H:%M"),
                })
            except Exception as e:
                print(f"  Error on card: {e}")
                continue

        # Next page
        next_btn = page.locator('a[aria-label="Next"], .pagination .next a, a:has-text("Next"), a:has-text("»")')
        if await next_btn.count() > 0:
            await next_btn.first.click()
            await page.wait_for_load_state("networkidle")
            page_num += 1
        else:
            break

    print(f"Total grants scraped: {len(grants)}")
    return grants


def write_to_sheets(grants: list[dict]):
    creds = Credentials.from_service_account_file(GOOGLE_CREDS, scopes=SCOPES)
    client = gspread.authorize(creds)

    try:
        sheet = client.open(SHEET_NAME).sheet1
    except gspread.SpreadsheetNotFound:
        sheet = client.create(SHEET_NAME).sheet1
        print(f"Created new sheet: {SHEET_NAME}")

    # Sort: soonest deadlines first, closed/undated at bottom
    open_grants   = sorted([g for g in grants if isinstance(g["days_remaining"], int) and g["days_remaining"] >= 0], key=lambda x: x["days_remaining"])
    closed_grants = [g for g in grants if isinstance(g["days_remaining"], int) and g["days_remaining"] < 0]
    undated       = [g for g in grants if g["days_remaining"] == ""]
    sorted_grants = open_grants + closed_grants + undated

    headers = [
        "Title", "Category", "Donor Agency", "Grant Size",
        "Post Date", "Deadline", "Days Left", "Status", "Link", "Scraped At"
    ]
    rows = [headers] + [[
        g["title"], g["category"], g["donor_agency"], g["grant_size"],
        g["post_date"], g["deadline"], g["days_remaining"],
        g["status"], g["link"], g["scraped_at"],
    ] for g in sorted_grants]

    sheet.clear()
    sheet.update("A1", rows)
    sheet.format("A1:J1", {"textFormat": {"bold": True}})

    urgent = [g for g in open_grants if g["days_remaining"] <= WARNING_DAYS]
    print(f"Sheet updated: {len(grants)} grants written to '{SHEET_NAME}'")
    print(f"{len(urgent)} closing within {WARNING_DAYS} days:")
    for g in urgent:
        print(f"  {g['title']} | {g['donor_agency']} | {g['status']}")


async def main():
    if not EMAIL or not PASSWORD:
        raise ValueError("Set FUNDSFORNGOS_EMAIL and FUNDSFORNGOS_PASSWORD in .env")
    if not GOOGLE_CREDS or not os.path.exists(GOOGLE_CREDS):
        raise ValueError("Set GOOGLE_CREDS_JSON in .env — path to service account JSON")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=HEADLESS)
        page = await (await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        )).new_page()

        await login(page)
        await page.goto(SEARCH_URL, wait_until="networkidle")
        await apply_filters(page)
        grants = await scrape_grants(page)
        await browser.close()

    if grants:
        write_to_sheets(grants)
    else:
        print("No grants scraped — check selectors with HEADLESS=false")


if __name__ == "__main__":
    asyncio.run(main())