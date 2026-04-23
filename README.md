<<<<<<< HEAD
# Grant Deadline Scraper — Setup Guide

## Install

```bash
pip install playwright gspread google-auth python-dotenv
playwright install chromium
```

## Configure

```bash
cp .env.example .env
# Edit .env with your credentials
```

## Google Sheets Auth (one-time)

1. Go to https://console.cloud.google.com → create a project
2. Enable **Google Sheets API** and **Google Drive API**
3. Go to IAM → Service Accounts → Create → download the JSON key
4. Open your Google Sheet → Share it with the service account email (ends in @...gserviceaccount.com)
5. Set `GOOGLE_CREDS_JSON=/path/to/that-key.json` in `.env`

## Run manually

```bash
python scraper.py
```

Set `HEADLESS=false` in `.env` first time so you can see what the browser is doing
and verify the selectors are picking up the right elements.

## Schedule with cron (Linux Mint / WSL2)

Run every day at 8am:

```bash
crontab -e
```

Add:
```
0 8 * * * cd /path/to/grant_scraper && python scraper.py >> scraper.log 2>&1
```

## If selectors break

The site may update its HTML. Run with `HEADLESS=false`, open DevTools,
inspect a grant card, and update the selector in `scrape_grants()`:

```python
items = await page.query_selector_all("YOUR_NEW_SELECTOR")
```

Also check the deadline extraction — if the site labels it differently
(e.g., "Submission Date"), add that keyword to the `any(kw in line.lower() ...)` check.
=======
# scrappers
A collection of different scrapers
>>>>>>> f02882ba75ff4fb0874771eaa3cfd05f119aa253
