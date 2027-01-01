# NexoraExtract — Portfolio Case Study
## Problem
Product data is frequently distributed across differently structured catalogs. Manual extraction and comparison make reporting repetitive and error-prone.

## Solution
A local extraction workbench with selectable HTML schema, controlled fetching, reusable job configuration, deduplication, normalized price fields, cross-source price comparisons and export.

## Verified sample run
- 3 synthetic HTML catalogs, 37 input product cards, 36 unique records.
- 1 duplicate removed; 0 records missing prices or availability.
- 12 same-name, same-currency cross-source product comparisons.
- Actual CSV, Excel and JSON outputs in examples/.
- 15 passing automated tests of extraction, persistence, exports, scheduling controls and HTTP policy enforcement.

## Architecture
Browser dashboard ↔ FastAPI local API ↔ job queue / periodic scheduler ↔ HTML extraction and validation ↔ SQLite run store ↔ CSV/XLSX/JSON.
The HTTP engine checks public DNS, robots.txt, response size and bounded request pacing. It does not bypass access controls.

## Portfolio framing
This is an independent working local application with fictional sample catalogs, not a client engagement. The static browser showcase uses session-only sample data; live HTTP extraction needs the local engine and a permitted HTML source. External-site compatibility and browser rendering need validation on the target machine.
