# DataPipeline

DataPipeline collects job ads from Adzuna in 8 countries into MongoDB. Every ad keeps a trail of where it came from.

This is a work in progress. Version 0.1 collects. Cleaning, search and a page of my own come next.

## Getting started

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) must be running. It runs MongoDB and MySQL.
- [uv](https://docs.astral.sh/uv/) installs Python 3.14 and the pinned packages.
- An Adzuna developer account gives the id and the key. Make one at [developer.adzuna.com](https://developer.adzuna.com/).

### Setup

```powershell
git clone https://github.com/An3DCu/DataPipeline.git
cd DataPipeline
uv sync
Copy-Item .env.example .env
```

On macOS or Linux, the last line is `cp .env.example .env`.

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

### Run

```powershell
docker compose up -d --wait
uv run datapipeline run collect
```

Both databases listen on 127.0.0.1 only. A sweep asks Adzuna for 10 pages of IT jobs and 2 pages of each of 26 other categories in every country. It plans 496 calls. Retries can add more. A sweep that the month's calls can't cover doesn't start. One that stops early is saved as partial. The next `run collect` finishes it.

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

### Tests

```powershell
uv run pytest
uv run pytest -m stores
```

The first runs the unit tests on hand-built Adzuna answers. The second runs the tests against MongoDB. It needs Compose running. No test calls Adzuna.

## Credits and license

- The job ads come from the [Adzuna API](https://developer.adzuna.com/).
- No Adzuna data is in this repo.
- Everyone collects with their own key.
- The license is MIT. See [LICENSE](LICENSE).

## Contact

Anad Čuruković · [an3dcu.github.io](https://an3dcu.github.io) · [LinkedIn](https://linkedin.com/in/anadcurukovic) · ancur26@proton.me
