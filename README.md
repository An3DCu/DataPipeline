# DataPipeline

DataPipeline collects job ads into MongoDB from Adzuna in 8 countries, from the Working Nomads job board and from PDF, DOCX and Excel files. It also reads scanned postings with OCR. Every ad keeps a trail of where it came from.

This is a work in progress. Version 0.2 adds the job board, the documents and the scans. Cleaning, search and a page of my own come next.

## Getting started

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) must be running. It runs MongoDB and MySQL.
- [uv](https://docs.astral.sh/uv/) installs Python 3.14 and the pinned packages.
- An Adzuna developer account gives the id and the key. Make one at [developer.adzuna.com](https://developer.adzuna.com/).
- Microsoft Edge renders the job board's listing without a window. Windows comes with it.
- Tesseract 5.4.0 reads the scans. `winget install --id UB-Mannheim.TesseractOCR --version 5.4.0.20240606 --exact` installs it on Windows.

### Setup

```powershell
git clone https://github.com/An3DCu/DataPipeline.git
cd DataPipeline
uv sync
uv run python scripts/get_tessdata.py
Copy-Item .env.example .env
```

`get_tessdata.py` fetches the six language packs. They come to 58 MB. It checks each pack's hash.

On macOS or Linux, the last line is `cp .env.example .env`.

The steps were tested on Windows 11 with PowerShell.

### Configuration

Open `.env` and fill in the empty values. Git ignores `.env`.

| Variable | What it is | Where to get it |
|---|---|---|
| `ADZUNA_APP_ID` | Your Adzuna application id | Your account at developer.adzuna.com |
| `ADZUNA_APP_KEY` | Your Adzuna application key | The same account page |
| `ADZUNA_MONTHLY_CALLS` | The calls your account allows in a month | Your account. Trial access allows 1,500 |
| `MONGO_ROOT_PASSWORD` | MongoDB's setup account | Any long random string |
| `MONGO_APP_PASSWORD` | The MongoDB account the pipeline uses | Any long random string |
| `MYSQL_ROOT_PASSWORD` | MySQL's setup account | Any long random string |
| `MYSQL_APP_PASSWORD` | The MySQL account the pipeline will use | Any long random string |
| `MONGO_PORT`, `MYSQL_PORT` | The ports on this machine | Keep 27018 and 3307 unless another database uses them |
| `TESSERACT_CMD` | Where tesseract.exe sits | The installer puts it in `C:\Program Files\Tesseract-OCR\tesseract.exe`. Leave it empty when Tesseract is on PATH |

### Run

```powershell
docker compose up -d --wait
```

Both databases listen on 127.0.0.1 only. Each source has a stage of its own.

#### Adzuna

```powershell
uv run datapipeline run collect
```

A sweep asks Adzuna for 10 pages of IT jobs and 2 pages of each of 26 other categories in every country. It plans 496 calls. Retries can add more. A sweep that the month's calls can't cover doesn't start. One that stops early is saved as partial. The next `run collect` finishes it.

The first sweep took 27 minutes and printed this:

```text
Collecting run r0001: 8 countries, 27 categories, 496 calls.
Calls left this month: 1,500 of 1,500.

country  calls    ads    new  seen again
de          61  3,017  3,012           5
at          56  2,600  2,600           0
nl          62  3,059  3,059           0
gb          62  3,100  3,100           0
fr          61  3,006  3,006           0
pl          60  2,951  2,951           0
it          58  2,783  2,783           0
us          62  3,100  3,100           0
all        482 23,616 23,611           5

The batch is complete. Calls left this month: 1,018.
```

#### Working Nomads

```powershell
uv run datapipeline run scrape
```

`run scrape` reads Working Nomads' robots.txt first. Nothing is crawled when it disallows the job listing. Edge opens the listing without a window and clicks Show more until it has 200 job links. The requests library then fetches each job page at one request every 5 seconds. Links to employers' own sites are never followed.

The crawl took about 19 minutes and printed this:

```text
Scraping run r0005: workingnomads.com, the newest 200 jobs.
robots.txt allows the crawl. One request every 5 seconds.
The listing gave 200 job links after 4 clicks.

pages    ads    new  seen again  skipped
  200    106    106           0        0

The batch is complete. 94 pages had no job posting.
```

Working Nomads leaves the JobPosting block off some job pages. The scraper reads only that block. Those pages give no ad.

#### Documents

```powershell
uv run datapipeline run documents
```

`run documents` reads the PDF, DOCX and Excel files in `samples/documents`. `--folder` names another folder. Each posting becomes an ad. `uv run python scripts/make_samples.py` writes the samples again.

The first run printed this:

```text
Reading run r0002: 4 documents in samples/documents.

file                            postings    new  seen again
kanal-careers-brochure.pdf             3      3           0
nordlicht-data-engineer.pdf            1      1           0
open-roles.xlsx                       10     10           0
zorza-logistics-planner.docx           1      1           0
all                                   15     15           0

The batch is complete.
```

#### Scans

```powershell
uv run datapipeline run scans
```

`run scans` reads the PNG, JPEG, TIFF and PDF files in `samples/scans`. `--folder` names another folder. The part of a file's name after its last hyphen picks the language pack. `flyer-2-deu.jpg` reads with the German pack. A name without one of the six codes reads with all six. Each scan is kept with its text. Scans don't become ads yet.

Each page is straightened first. My code tries every angle from -10 to 10 degrees in quarter steps. It keeps the angle where the lines run level. Tesseract then turns the page black and white with its Sauvola method. That method picks a threshold for each part of the page. Faded ink stays readable where one threshold for the whole page loses it. Each page keeps the mean confidence of its words. A page with a confidence under 80 is flagged and named in the summary. `uv run python scripts/make_scans.py` draws the samples again.

On Tesseract 5.4.0 the samples printed this:

```text
Reading run r0007: 7 scans in samples/scans.

file                  language  pages  words  confidence
flyer-1-eng.jpg       eng           1     41        95.1
flyer-2-deu.jpg       deu           1     36        95.0
flyer-3-nld.jpg       nld           1     34        92.4
flyer-4-fra.jpg       fra           1     46        94.7
flyer-5-pol.jpg       pol           1     40        95.4
flyer-6-ita.jpg       ita           1     39        84.8
posting-scan-eng.pdf  eng           2     66        95.7
all                                 8    302

The batch is complete.
```

### Tests

```powershell
uv run pytest
uv run pytest -m stores
uv run pytest -m ocr
```

The first runs the unit tests on hand-built data and the samples. The second runs the tests against MongoDB. It needs Compose running. The third reads the sample scans with Tesseract. It needs Tesseract and the packs. No test calls Adzuna or Working Nomads.

## Credits and license

- The job ads come from the [Adzuna API](https://developer.adzuna.com/).
- No Adzuna data is in this repo.
- Everyone collects with their own key.
- Job pages come from [Working Nomads](https://www.workingnomads.com/).
- Working Nomads' robots.txt allows the crawl.
- No page or ad from Working Nomads is in this repo.
- The sample scans use Noto Sans by the Noto Project Authors.
- Noto Sans is under the SIL Open Font License 1.1 ([samples/fonts/OFL.txt](samples/fonts/OFL.txt)).
- The language packs come from [tesseract-ocr/tessdata_best](https://github.com/tesseract-ocr/tessdata_best) under Apache-2.0.
- Git ignores the language packs.
- The license is MIT. See [LICENSE](LICENSE).

## Contact

Anad Čuruković · [an3dcu.github.io](https://an3dcu.github.io) · [LinkedIn](https://linkedin.com/in/anadcurukovic) · ancur26@proton.me
