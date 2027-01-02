# DataPipeline

DataPipeline collects job ads into MongoDB from Adzuna in 8 countries, from the Working Nomads job board and from PDF, DOCX and Excel files. It also reads scanned postings with OCR. It cleans the ads, merges the copies and loads them into MySQL. It reads photos, career films and their soundtracks too. Each is public domain or CC0. Every ad keeps a trail of where it came from.

This is a work in progress. Version 0.4 adds the cleaning, the clean tables, the market numbers and the archive. Search and a page of my own come next.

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

`get_media.py` fetches the 7 photos, the 4 soundtracks, the 4 films, the whisper.cpp model and the search model. They come to about 1.2 GB. It checks each file's hash. Git ignores the fetched files. The fetch took about 4 minutes before the search model joined.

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
| `MYSQL_APP_PASSWORD` | The MySQL account the pipeline uses | Any long random string |
| `ARCHIVE_ACCESS_KEY` | The archive's account name | Any long random string |
| `ARCHIVE_SECRET_KEY` | The archive's password | Any long random string |
| `MONGO_PORT`, `MYSQL_PORT`, `ARCHIVE_PORT` | The ports on this machine | Keep 27018, 3307 and 7071 unless something else uses them |
| `TESSERACT_CMD` | Where tesseract.exe sits | The installer puts it in `C:\Program Files\Tesseract-OCR\tesseract.exe`. Leave it empty when Tesseract is on PATH |

### Run

```powershell
docker compose up -d --wait
```

Both databases and the archive listen on 127.0.0.1 only. Each source has a stage of its own.

#### Every stage

```powershell
uv run datapipeline run all
uv run datapipeline run all --collect
```

`run all` runs documents, scans, images, audio, video, archive, reread, clean, index and market in that order. It calls no site. It needs no Adzuna account.

`--collect` puts `run collect` and `run scrape` in front. A new sweep plans 496 Adzuna calls. A sweep that stopped early is finished first.

The settings, the stores, Tesseract, the files and the models are checked before the first stage. Each missing thing gets a line. No stage runs until all of them are there. Edge and robots.txt are only checked when the crawl starts.

The run ends when a stage fails or when you press Ctrl+C. The stages before it keep their results. The last lines name the stage and how to go on. Following them never starts a second sweep.

With the samples and the fetched files the first run took 17 minutes in an empty store. Audio and video took most of it. They skip files that they know already. The second run took 11 seconds.

A run that loses MySQL in the middle ends like this:

```text
[8 of 10] run clean
MySQL isn't answering on 127.0.0.1:3307. Start it with docker compose up -d.

run all stopped at clean. The 7 stages before it are done.
Run datapipeline run all again to go on.
```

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

#### Rereading

```powershell
uv run datapipeline run reread
```

`run reread` reads the stored job pages, documents and scans again. It sends no request to any site. An ad that comes out different gets the new values. Its trail keeps the old ones. A page that gave no ad before can give one now.

Version 0.4 reads more from a job page than version 0.3 did. The first reread printed this:

```text
Rereading run r0015: 200 job pages, 4 documents and 7 scans from the store.

source         read    ads  changed    new
workingnomads   200    200       97     94
document          4     15        5      0
scan              7      7        0      7
all             211    222      102    101

The batch is complete.
```

#### Cleaning

```powershell
uv run datapipeline run clean
```

`run clean` cleans the raw ads and rebuilds five tables in MySQL. The raw ads never change.

| Table | What a row holds |
|---|---|
| `ads` | A clean ad |
| `ad_copies` | A raw ad that went into a clean ad |
| `ad_steps` | A value that a rule changed |
| `ad_skills` | A skill that a clean ad names |
| `dropped_ads` | An ad without a title or a company |

The clean ads also go into `clean.ads` in MongoDB. Both stores are compared before the new ads take over. When they differ, the old ads stay in place.

On my store it printed this:

```text
Cleaning 23,833 ads from the raw store.

source            raw  dropped  copies   clean
adzuna         23,611      810     515  22,286
workingnomads     200        0       0     200
document           15        0       0      15
scan                7        0       0       7
all            23,833      810     515  22,508

table            rows
ads            22,508
ad_copies      23,023
ad_steps       20,679
ad_skills       3,089
dropped_ads       810

clean.ads holds the same 22,508 ads.
The clean tables are rebuilt.
```

Each rule has a name. `ad_steps` keeps the name with the old and the new value.

| Rule | What it does |
|---|---|
| `text_cleanup` | Turns HTML codes into characters and takes out extra spaces and four kinds of invisible characters |
| `title_gender_marker` | Takes markers such as (m/w/d) out of the title |
| `title_tidy` | Takes stray marks and empty brackets out of the title |
| `title_capitals` | Writes a title in all capitals in sentence case. Short names like SAP keep their capitals |
| `category_table` | Maps the other sources' categories onto Adzuna's |
| `pay_zero` | Empties a lowest pay of 0 |
| `pay_year_range` | Marks pay without a period as a year's pay when both ends are in range |
| `remote_title` | Marks an ad as remote when its title offers remote work |
| `remote_job_board` | Marks every Working Nomads ad as remote |
| `fill_gap` | Fills an empty field from another copy of the ad |
| `stated_pay` | Replaces Adzuna's pay estimate with the pay another copy states |
| `newest_link` | Takes the link of the copy that was seen last |

Adzuna sends no pay period. Without one, pay from 10,000 to 500,000 counts as a year's pay in EUR, GBP and USD. In PLN the range goes from 20,000 to 1,000,000. Pay without a period keeps its value when it's outside the range. It doesn't count in the pay numbers. Pay is never converted.

No speaker of the languages has checked the lists of words behind the rules.

#### When ads merge

- Two ads from one source merge when their title, company and place are the same.
- Job board ads and ads with only a country or no place need the same text too.
- Ads from two sources merge when their title, company and country are the same. Each source may have only one such ad.
- Stated pay that differs always keeps ads apart.
- The copy that was seen first gives the ad its id.
- The copy that was seen last gives the ad its link.
- An ad without a title or a company is dropped.

#### Skills

Skills are matched in the title and the text against a list of 75. Adzuna sends only 500 characters of an ad's text. The other sources' texts are cut at the same length. The full ads name more skills than the tables show.

#### Market numbers

```powershell
uv run datapipeline run market
uv run datapipeline run market --country de
```

`run market` shows the clean ads, their pay and their top skills per country. `--country de` shows them per category. The categories also show how many ads Adzuna itself has.

The table has two ad columns. `newest` counts the ads that the last full sweep or crawl saw. Ads from documents and scans always count. `all` counts the older ones too. Pay and skills use all ads.

Pay is shown as the middle and both quarters. Adzuna's estimates don't count. Pay shows from 10 ads that state both ends of a year's pay. It stays hidden when one company has more than half of them. A skill shows from 5 ads.

A sweep takes 10 pages of IT jobs and 2 of each other category. Pay per country leans on IT.

No output is shown here. The numbers come from Adzuna's ads.

#### The archive

```powershell
uv run datapipeline run archive
```

`run archive` copies the raw pages, documents and scans into an S3 store on this machine. A file's name starts with its source and run. Each file has the bytes and the hash it was received with. Every run reads all files back and replaces a damaged one.

The first run on my store printed this:

```text
Archiving 720 files from the raw store.

source          files   sent  there      size
adzuna            482    482      0   32.9 MB
workingnomads     202    202      0   26.6 MB
document            8      8      0    0.1 MB
scan               28     28      0    9.0 MB
all               720    720      0   68.5 MB

Every file was read back and has its hash.
The archive is complete.
```

#### The search index

```powershell
uv run datapipeline run index
```

`run index` makes the clean ads, the films and the photos searchable. The model multilingual-e5-small turns each ad's title and text into a vector. Texts with a similar meaning get close vectors. That often works across languages too. The index sits in `data/search`. Git ignores it.

A second build embeds only new texts. `--fresh` embeds every text again. After `run clean` the index has to be built again. A search says so and stops. It needs MongoDB running to know that.

On my store the first build took about 7 and a half minutes and printed this:

```text
Indexing 43,944 clean ads, 46 film parts and 7 photos.
Embedding 40,121 new texts. 0 are known already.
5,000 of 40,121 texts are done.
10,000 of 40,121 texts are done.
15,000 of 40,121 texts are done.
20,000 of 40,121 texts are done.
25,000 of 40,121 texts are done.
30,000 of 40,121 texts are done.
35,000 of 40,121 texts are done.
40,000 of 40,121 texts are done.

kind         entries  newest
ads           43,944  22,763
film parts        46
photos             7

The search index is ready.
```

The vectors sit in Chroma. It runs inside Python and starts no server. Chroma 1.5.9 has known security holes in its server. So don't start one with this version.

#### Search

```powershell
uv run datapipeline search "nurse"
uv run datapipeline search "nurse" --older
```

`search` shows the 10 ads that fit best with their links. Keywords and meaning give one ranking together. An ad is a keyword hit when it holds every word. A search covers the newest ads. `--older` adds the older ones and shows when each was last seen.

A film or a photo shows below the ads when its meaning fits at least as well as the tenth ad's.

Most hits are in the language of the search. An English search can also find a German ad.

No output is shown here. The hits are mostly Adzuna's ads.

#### The page

```powershell
uv run datapipeline serve
uv run datapipeline serve --port 8010
```

`serve` starts my page at [http://127.0.0.1:8000](http://127.0.0.1:8000). `--port` picks another port. It needs MongoDB, MySQL and the search model. Ctrl+C stops it. Run `run clean` and `run index` before it. Until then the page says what's missing. An index from before this version has to be built once more.

- The search shows the ads, films and photos that fit best.
- The market shows the pay, the skills and Adzuna's own totals for each country.
- Each ad has a page with its trail. The trail is drawn as a line from the raw files to the clean ad.

Each Adzuna ad carries the label that Adzuna's terms ask for. Each pay estimate is marked with Adzuna Jobsworth. My made-up samples are marked too. The pages load nothing from another site. They follow the computer's light or dark setting.

The same data is there as JSON.

| Address | What it gives |
|---|---|
| `/api/search?words=nurse` | The ads, films and photos that fit best |
| `/api/search?words=nurse&older=true` | The same with the older ads |
| `/api/market` | The market numbers of every country |
| `/api/market/de` | One country's numbers per category |
| `/api/ads/<id>` | One ad with its trail |
| `/openapi.json` | A description of these addresses |

An ad's trail lists its copies. Each copy has its steps and every time it was seen. Each of those times names the raw file and its hash. The file has the name that `run archive` gives it. The name shows even when that stage hasn't run.

An ad from a job page without a JobPosting block says that its text was read. What `run reread` changed or added is there too.

The id of a merged ad leads to the ad it went into. The id of a dropped ad says why it was dropped.

A new search index is used without a restart. The server only answers to 127.0.0.1 and localhost. The terminal shows errors but no requests.

### Tests

```powershell
uv run pytest
uv run pytest -m stores
uv run pytest -m ocr
uv run pytest -m whisper
uv run pytest -m search
```

The first runs the unit tests on hand-built data and the samples. The second runs the tests against MongoDB, MySQL and the archive. It needs Compose running. The third reads the sample scans with Tesseract. It needs Tesseract and the packs. The fourth transcribes the four MP3s and the four films. It needs the model and the media. It took about 20 minutes. The fifth loads the search model. No test calls Adzuna or Working Nomads.

## Credits and license

- The job ads, the counts and the pay come from [The Adzuna API](https://www.adzuna.co.uk/).
- No Adzuna data is in this repo.
- Everyone collects with their own key.
- Job pages come from [Working Nomads](https://www.workingnomads.com/).
- Working Nomads' robots.txt allows the crawl.
- No page or ad from Working Nomads is in this repo.
- The sample scans use Noto Sans by the Noto Project Authors.
- Noto Sans is under the SIL Open Font License 1.1 ([samples/fonts/OFL.txt](samples/fonts/OFL.txt)).
- The language packs come from [tesseract-ocr/tessdata_best](https://github.com/tesseract-ocr/tessdata_best) under Apache-2.0.
- Git ignores the language packs.
- The archive runs [VersityGW](https://github.com/versity/versitygw). It's under Apache-2.0.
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
- The search model is intfloat's [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small). It's under MIT.
- The search vectors sit in [Chroma](https://github.com/chroma-core/chroma). It's under Apache-2.0.
- ONNX Runtime runs the search model. It's under MIT.
- [FastAPI](https://github.com/fastapi/fastapi) serves the page and the API. It's under MIT.
- FastAPI is built on Starlette. uvicorn runs it. Both are under BSD-3-Clause.
- [Jinja2](https://github.com/pallets/jinja) fills the pages. It's under the BSD license.
- The pages use [Overpass](https://github.com/RedHatOfficial/Overpass) by the Overpass Project Authors.
- Overpass is under the SIL Open Font License 1.1 ([Overpass-OFL.txt](src/datapipeline/web/static/Overpass-OFL.txt)).
- The code sets `ORT_DISABLE_TELEMETRY` before ONNX Runtime loads. Its privacy page says that this turns its telemetry off.
- PyAV's wheel bundles FFmpeg with the GPL codecs libx264 and libx265.
- FFmpeg can load an NVIDIA driver's files when they're already installed. No NVIDIA file comes with the packages.
- No photo, soundtrack, film or model is in this repo.
- The license is MIT. See [LICENSE](LICENSE).

## Contact

Anad Čuruković · [an3dcu.github.io](https://an3dcu.github.io) · [LinkedIn](https://linkedin.com/in/anadcurukovic) · ancur26@proton.me
