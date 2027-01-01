# NexoraExtract — Web Data Intelligence

A local-first product catalog extraction and price-comparison workbench by **NexoraTech**. It has a real Python HTTP extraction engine, configurable XPath fields, persistent SQLite jobs/runs, local scheduling, quality checks and CSV/XLSX/JSON exports.

## Quick start

Windows: install Python 3.11 or 3.12, extract this folder, and double-click **start.bat**. macOS/Linux: run `./start.sh`. First run needs internet to install dependencies. Or:

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open http://127.0.0.1:8767. Click **Run sample extraction** to exercise the real backend with three bundled fictional HTML catalogs. There are 37 input cards, one duplicate, 36 unique records and 12 cross-source comparisons. No external site is required.

## Live HTML extraction

1. Obtain permission for automated access to the exact source pages. Check its terms and robots.txt.
2. Create a job, select permitted public HTML pages, and enter up to ten page URLs (one per line).
3. Confirm permission. Customize the XPath card and relative field selectors for the site's actual markup. The defaults target product cards like those in the included fixture.
4. Run extraction. Review status and logs, search records, compare normalized prices, and download CSV/XLSX/JSON.
5. Optionally set a 15-minute or longer interval. Scheduled jobs run only while the app is running; pause them from Saved jobs.

The engine uses direct HTTP(S) and lxml, not a headless browser. Dynamic JavaScript-rendered catalogs, logins, CAPTCHA, proxies, arbitrary redirects, authentication, and scraping personal contact data are not supported. Explicit page lists are supported; no automatic crawl of unknown links. Nonstandard ports, private/reserved destinations and redirects are rejected. robots.txt is checked per origin (unavailable except 404 means skip); the engine observes supported crawl delays and at least two seconds between requests for each host. Only one bounded retry for transient 502/503/504. 403/429 are not bypassed. Response and record limits apply. Use low rates and avoid unnecessary traffic. The live mode has not been verified against a real external website in this restricted environment.

## Quality and exports

Deduplication uses source plus resolved link (or normalized name when missing). Name is mandatory. Prices are normalized when possible; currencies must match to compare. Bare dollar symbols are not assumed USD. Name matches may identify different products; review them. CSV/XLSX protect formula-like strings; JSON preserves original values. Price history records observations, not forecasts. The data remains in ~/.nexoraextract/extract.db unless NEXORAEXTRACT_HOME is configured.

## Portfolio preview

Open `nexoraextract/static/index.html` directly or copy its three static files into a GitHub Pages folder. It uses clearly labeled synthetic sample data and session-only interaction, supports browsing/CSV/JSON export, but does not connect to the Python backend. Actual Excel, HTTP scraping, schedules and SQLite require the local app.

## Test

```sh
pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
```

The app binds to loopback only and rejects cross-origin writes. It is not a multiuser/public-hosting service or a security audit. Never expose it directly to the internet.

## Stack

Python · FastAPI · lxml · SQLite · OpenPyXL · HTML/CSS/JavaScript

Independent portfolio project; no client claims, fictional sample stores and products.
