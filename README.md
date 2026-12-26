# DataPipeline

DataPipeline collects job ads into MongoDB from Adzuna in 8 countries, from the Working Nomads job board and from PDF, DOCX and Excel files. It also reads scanned postings with OCR. It reads photos, career films and their soundtracks too. Each is public domain or CC0. Every ad keeps a trail of where it came from.

This is a work in progress. Version 0.3 adds the photos, the soundtracks and the films. Cleaning, search and a page of my own come next.

## Getting started

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) must be running. It runs MongoDB, MySQL and the archive.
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
uv run python scripts/get_media.py
Copy-Item .env.example .env
```

`get_tessdata.py` fetches the six language packs. They come to 58 MB. It checks each pack's hash.

`get_media.py` fetches the 7 photos, the 4 soundtracks, the 4 films and the whisper.cpp model. They come to 716 MB. It checks each file's hash. Git ignores the fetched files. The fetch took about 4 minutes.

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
| `ARCHIVE_ACCESS_KEY` | The archive's account name | Any long random string |
| `ARCHIVE_SECRET_KEY` | The archive's password | Any long random string |
| `MONGO_PORT`, `MYSQL_PORT`, `ARCHIVE_PORT` | The ports on this machine | Keep 27018, 3307 and 7071 unless something else uses them |
| `TESSERACT_CMD` | Where tesseract.exe sits | The installer puts it in `C:\Program Files\Tesseract-OCR\tesseract.exe`. Leave it empty when Tesseract is on PATH |

### Run

```powershell
docker compose up -d --wait
```

Both databases and the archive listen on 127.0.0.1 only. Each source has a stage of its own.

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

That run left out the 94 pages without a JobPosting block. The scraper now reads such pages from their HTML.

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

`run scans` reads the PNG, JPEG, TIFF and PDF files in `samples/scans`. `--folder` names another folder. The part of a file's name after its last hyphen picks the language pack. `flyer-2-deu.jpg` reads with the German pack. A name without one of the six codes reads with all six. Each scan is kept with its text. Each scan gives an ad.

Each page is straightened first. My code tries every angle from -10 to 10 degrees in quarter steps. It keeps the angle where the lines run level. Tesseract then turns the page black and white with its Sauvola method. That method picks a threshold for each part of the page. Faded ink stays readable where one threshold for the whole page loses it. Each page keeps the mean confidence of its words. A page with a confidence under 80 is flagged and named in the summary. `uv run python scripts/make_scans.py` draws the samples again.

On Tesseract 5.4.0 the samples printed this in an empty store:

```text
Reading run r0001: 7 scans in samples/scans.

file                  language  pages  words  confidence  ad
flyer-1-eng.jpg       eng           1     41        95.1  new
flyer-2-deu.jpg       deu           1     36        95.0  new
flyer-3-nld.jpg       nld           1     34        92.4  new
flyer-4-fra.jpg       fra           1     46        94.7  new
flyer-5-pol.jpg       pol           1     40        95.4  new
flyer-6-ita.jpg       ita           1     39        84.8  new
posting-scan-eng.pdf  eng           2     66        95.7  new
all                                 8    302              7 new, 0 seen again

The batch is complete.
```

#### Photos

```powershell
uv run datapipeline run images
```

`run images` reads the photos in `media/images`. Each gets a copy without its metadata, a thumbnail and a WebP copy. The record keeps a fixed list of EXIF tags. GPS, serial number and owner tags aren't on it.

The three media tables come from a fresh clone with an empty store. Its run ids start again at r0001.

The first run printed this:

```text
Reading run r0001: 7 photos in media/images.

file                                                                     kind  width  height  turned  seen
2018-10-20_Busan_Harbor_Bridge_with_Container_Terminal.jpg               jpeg   1280     960  no      new
BOSS_SISU_forklift_at_Dover_pic2.JPG                                     jpeg   4320    3240  no      new
Electrician_installing_outdoor_connections_on_multifamily_house.JPG      jpeg   1834    1723  no      new
Sagawa_Kyubin_Tamatsu_distribution_center.JPG                            jpeg    640     480  no      new
Swedish-American_foreman_at_the_SKF_roller_bearing_factory_8d27986v.jpg  jpeg    988    1024  no      new
Wework-coworking-space-berlin.jpg                                        jpeg   2592    1944  no      new
Workers_in_the_Fitzgibbons_tank_factory_8d38934v.jpg                     jpeg    799    1024  no      new
all                                                                      7 new, 0 seen again

The batch is complete.
```

#### Soundtracks

```powershell
uv run datapipeline run audio
```

`run audio` transcribes the MP3s in `media/audio` with whisper.cpp's small model. Each file gets a freshly loaded model. The words are kept in chunks with their times. Sound tags like [MUSIC PLAYING] are kept apart from the words.

The first run took about 10 minutes and printed this:

```text
Reading run r0002: 4 audio files in media/audio.

file                     kind  length  language  chunks  words  seen
HowtoKee1949.mp3         mp3    11:22  en 0.999      11  1,432  new
OfficeCo1952.mp3         mp3    11:26  en 0.990      11  1,328  new
OfficeEt1950.mp3         mp3    13:14  en 0.998      12  1,430  new
selling_as_a_career.mp3  mp3    10:33  en 0.984      11  1,139  new
all                                                  45  5,329  4 new, 0 seen again

The batch is complete.
```

#### Films

```powershell
uv run datapipeline run video
```

`run video` reads the films in `media/video` with PyAV. It keeps the first frame at or after each 30-second mark as a WebP image. Frames are turned upright, given square pixels and capped at 1280 px. The soundtrack is decoded in memory and transcribed like the MP3s. No sound file is kept.

The first run took about 10 minutes and printed this:

```text
Reading run r0003: 4 films in media/video.

file                           kind  length  frames  language  chunks  words  seen
HowtoKee1949_512kb.mp4         mp4    11:22      23  en 0.999      11  1,434  new
OfficeCo1952_512kb.mp4         mp4    11:27      23  en 0.992      11  1,314  new
OfficeEt1950_512kb.mp4         mp4    13:15      27  en 0.999      13  1,416  new
selling_as_a_career_512kb.mp4  mp4    10:33      22  en 0.985      11  1,173  new
all                                              95                46  5,337  4 new, 0 seen again

The batch is complete.
```

The transcripts were made on Windows only. On Linux the packages install and the unit tests pass.

### Tests

```powershell
uv run pytest
uv run pytest -m stores
uv run pytest -m ocr
uv run pytest -m whisper
```

The first runs the unit tests on hand-built data and the samples. The second runs the tests against MongoDB. It needs Compose running. The third reads the sample scans with Tesseract. It needs Tesseract and the packs. The fourth transcribes the four MP3s and the four films. It needs the model and the media. It took about 20 minutes. No test calls Adzuna or Working Nomads.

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
- The photos come from [Wikimedia Commons](https://commons.wikimedia.org/).
- Five photos are CC0. Two are public domain.
- The photos are by Gunnar.Kaestle, AlfvanBeem, Tomwsulcer, mti, Davidmoerike and Marjory Collins.
- The films and their soundtracks come from [Prelinger Archives](https://archive.org/details/prelinger) at the Internet Archive.
- The Archive grants access "for scholarship and research purposes only".
- Prelinger's Public Domain Dedication "still governs films to which it has been affixed."
- Coronet Instructional Films made How to Keep a Job and Selling as a Career.
- Encyclopaedia Britannica Films made Office Courtesy and Office Etiquette.
- Selling as a Career's item page declares it public domain.
- The whisper.cpp model is ggerganov's ggml copy of OpenAI's Whisper small. It's under MIT.
- PyAV's wheel bundles FFmpeg with the GPL codecs libx264 and libx265.
- FFmpeg can load an NVIDIA driver's files when they're already installed. No NVIDIA file comes with the packages.
- No photo, soundtrack, film or model is in this repo.
- The license is MIT. See [LICENSE](LICENSE).

## Contact

Anad Čuruković · [an3dcu.github.io](https://an3dcu.github.io) · [LinkedIn](https://linkedin.com/in/anadcurukovic) · ancur26@proton.me
