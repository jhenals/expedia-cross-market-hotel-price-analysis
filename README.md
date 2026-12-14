# Digital Markets & Price Discrimination Analysis

Digital Economics Project  
Expedia.com | Milan | 25 January to 1 February 2027 | 2 adults, 1 room

This project captures the same Milan hotel search from six VPN country
storefronts, parses the captured pages and API responses, and builds the final
hotel-by-country dataset. 

## Pipeline

```text
Patchright capture
  -> data/raw/<platform>_<country>_<timestamp>/
  -> parse.py
  -> data/interim/parsed_<platform>_<country>_<timestamp>.json
  -> build_hotel_list.py --from-all
  -> data/final/hotels.csv
  -> fx.py
  -> data/interim/fx_snapshot.json
  -> build_dataset.py
  -> data/final/dataset_expedia.csv
  -> validate.py
  -> data/final/validation_report.txt
```

## Requirements

- Python 3.11-3.13
- Google Chrome
- A VPN with the required exit countries
- Internet access

## Setup

Create the virtual environment (on Linux, use `python3` if `python` is not
available):

```text
python -m venv .venv
```

Activate it with the command for your system:

| System | Command |
|---|---|
| Windows PowerShell | `.\.venv\Scripts\Activate.ps1` |
| Windows Command Prompt | `.venv\Scripts\activate.bat` |
| Linux | `source .venv/bin/activate` |

Then install the dependencies:

```text
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
patchright install chrome
```

All commands in the sections below are the same on Windows and Linux. Run them
from the project root with the virtual environment activated.

## 1. Start with the correct country and VPN

Before each capture, connect the VPN to the target country. The scraper checks
the detected egress IP and records the check in the run metadata.

Optional VPN check:

```text
python -m expedia_scraper.check_vpn --country IT --note "Italy exit"
python -m expedia_scraper.check_vpn --country FR --note "France exit"
python -m expedia_scraper.check_vpn --country DE --note "Germany exit"
python -m expedia_scraper.check_vpn --country HU --note "Hungary exit"
python -m expedia_scraper.check_vpn --country RO --note "Romania exit"
python -m expedia_scraper.check_vpn --country BG --note "Bulgaria exit"
```

## 2. Capture the six countries

Run one headed browser capture for each country. Keep all six captures in the
same morning or afternoon. Connect to each country's VPN before running its
capture.

```text
python -m expedia_scraper.capture --country IT --headed
python -m expedia_scraper.capture --country FR --headed
python -m expedia_scraper.capture --country DE --headed
python -m expedia_scraper.capture --country HU --headed
python -m expedia_scraper.capture --country RO --headed
python -m expedia_scraper.capture --country BG --headed
```

The headed browser is recommended because it provides a visible, controllable
browser session. The default browser channel is Chrome.

Useful capture options:

```text
python -m expedia_scraper.capture --country IT --headed --max-properties 1000
python -m expedia_scraper.capture --country IT --headed --channel chrome
python -m expedia_scraper.capture --country IT --headed --platform expedia
```

Each successful capture is stored under `data/raw/` together with:

- `page.html`
- `page.png`
- API response JSON files
- `metadata.json`

> **Note - ensuring enough hotel results:** Automatic loading may stop before
> all available hotels have appeared. While the headed browser is open, watch
> the terminal messages such as `loaded 150 property cards`; this reports the
> number loaded so far, not that Expedia has no more results. To collect as
> many available hotels as possible, manually click **Show more**, wait for
> the next batch to appear, and repeat until the button is no longer shown.
> This does not change the search, dates, guests or room count.
>
> After the capture finishes, check the final card count in the terminal. If
> fewer than 150 property cards loaded (including zero), treat that capture as
> incomplete: delete only its folder from `data/raw/` and rerun capture for the
> same country. During the retry, repeat the manual **Show more** steps. For
> example, to retry Italy, connect to the Italy VPN and run this command:
>
> ```text
> python -m expedia_scraper.capture --country IT --headed
> ```
>
> Replace `IT` with the country being recaptured. Once all six countries have
> successful captures, continue to Step 3 and parse them together.

## 3. Process captures and validate the dataset

After all six countries have successful captures, run the commands below in
order.

```text
python -m expedia_scraper.parse --all
python -m expedia_scraper.build_hotel_list --from-all
python -m expedia_scraper.fx
python -m expedia_scraper.build_dataset
python -m expedia_scraper.validate
```

### What each command does

1. `python -m expedia_scraper.parse --all` parses all captured runs under
   `data/raw/` and writes the parsed results to `data/interim/`.
2. `python -m expedia_scraper.build_hotel_list --from-all` combines the six
   parsed captures. Hotels are selected only when a usable price is present
   for that property in all six countries. Missing stars, ratings, review
   counts, or distances remain blank; they do not exclude a hotel. The sample
   is capped at 150 and must contain at least 100 hotels.

   If `data/final/hotels.csv` already exists and you intend to rebuild it, add
   `--force` to this command.
3. `python -m expedia_scraper.fx` fetches and saves the exchange-rate snapshot
   at `data/interim/fx_snapshot.json`.
4. `python -m expedia_scraper.build_dataset` combines the hotel sample,
   parsed captures and FX snapshot to create the final CSV and Excel datasets.
   They are saved only in `data/final/`.
5. `python -m expedia_scraper.validate` checks the resulting dataset and writes
   `data/final/validation_report.txt`.

The deliverable outputs are:

| File | Description |
|---|---|
| `data/final/hotels.csv` | Frozen hotel sample used to build the dataset |
| `data/final/dataset_expedia.csv` | 14-column deliverable dataset |
| `data/final/dataset_expedia.xlsx` | Excel version of the deliverable |
| `data/final/dataset_expedia_audit.csv` | Deliverable plus diagnostic columns |
| `data/final/dataset_expedia_audit.xlsx` | Excel version of the audit dataset |
| `data/final/validation_report.txt` | Phase II validation checks |

If the official FX API is unavailable, replace the `fx` command with:

```text
python -m expedia_scraper.fx --manual HUF=400 RON=5.05 BGN=1.95583
```

## 4. Run the analysis

The Stata analysis is kept outside this folder. Copy
`data/final/dataset_expedia.xlsx` (or the `.csv`) into the folder that contains
`phase3_analysis.do`, set that folder as Stata's working directory, and run:

```stata
do phase3_analysis.do
```

## Validation expectations

- 100-150 distinct hotels
- Every selected hotel has a recorded price in all six countries
- Missing stars, ratings, review counts, or distances are retained as blanks
- Exactly 6 rows per hotel
- Unique `hotel_id` and `country_id` pairs
- Static hotel characteristics identical across countries
- Country IDs 1-6 present
- Prices converted through one dated FX snapshot
- All captures from the same day
- Extraction window ideally no longer than one morning or afternoon

## Module reference

| Module | Purpose |
|---|---|
| `config.py` | Fixed dates, countries, paths and protocol values |
| `platforms.py` | Platform URLs and result-card selectors |
| `check_vpn.py` | Check and record VPN exit country |
| `capture.py` | Automated headed or headless capture |
| `parse.py` | Parse captured API payloads and DOM data |
| `build_hotel_list.py` | Build the frozen hotel sample |
| `fx.py` | Save the dated EUR conversion snapshot |
| `build_dataset.py` | Merge six countries into the final dataset |
| `validate.py` | Run dataset integrity checks |

## Collection rules

- Collect public listing data only.
- Use no accounts or logins.
- Keep the search itinerary identical across countries.
- Do not change the dates, guests, room count or sort order.
- Do not change country, locale or timezone between capture and parsing.
- Stop if Expedia presents a security challenge and keep the evidence.
