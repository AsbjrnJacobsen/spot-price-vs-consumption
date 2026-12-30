# Spot price vs. consumption

Matches hourly electricity consumption with Danish day-ahead prices and estimates what the power cost, when it was expensive, and what it is worth to move a flexible load (for example an electric car) to the cheapest night hours.

**This is a rebuilt demo with invented data.** The original analysis was a smaller script that I used on my own consumption. My consumption, my contract and the results are not in this repository. The rebuild adds daylight saving handling, a config file and tests, which the script did not have.

It only looks backwards at known prices. There is no forecasting and no model of any kind.

## Problem

With an hourly price, two households with the same yearly consumption can pay different amounts. A yearly average price does not show that, and a few details make it easy to calculate wrong:

- Prices come per quarter-hour, but the consumption export is hourly.
- In October the hour 02:00 occurs twice, and in March it does not exist.
- Missing readings or prices quietly make the total too low.

## Solution

```mermaid
flowchart LR
    A[Consumption CSV<br>Danish local time] --> B[Convert to UTC hours]
    C[Energi Data Service<br>or saved JSON] --> D[Average 4 quarter-hours<br>to 1 hour]
    B --> E[Match on UTC hour]
    D --> E
    E --> F[Report of gaps]
    E --> G[Cost, averages,<br>contracts, load shifting]
    H[config.toml<br>tariffs and contracts] --> G
    G --> I[Text report and chart]
```

- Everything is matched in UTC. The end time in the export tells the two October hours apart (02:00-02:00 and 02:00-03:00).
- An hour only gets a price if all four quarter-hours have one. Hours without a price or reading are counted, not filled in. The report shows the first three of each kind.
- Input that would need a guess (duplicate hours, decimal points, rows that are not whole clock hours or have too many fields) stops the program with a line number.

![Chart from the demo, invented data](docs/demo.png)

## How to run

Needs Python 3.11 or newer. The demo needs no key, no account and no network after installation.

```
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
python -m spotcost demo
```

The demo generates a year of invented consumption and prices from a fixed seed. It uses the year 2030, so the files cannot be mistaken for real data, and it has a few planted gaps. Part of the output:

```
Period: 2030-01-01 to 2030-12-31, 8756 hours with a price
Hours missing in the consumption file: 3 (2030-02-11 16:00+0100, 2030-02-11 17:00+0100, 2030-02-11 18:00+0100)
Consumption hours left out because a price is missing: 1 (2030-07-28 09:00+0200)

Spot price, DKK/kWh excl. VAT
  simple average                  0.660
  weighted by consumption         0.734  (+0.074)

Moving a 9 kWh daily load, 364 days (0 skipped, price missing), DKK incl. VAT
  starts at 17:00                            9257  (saves 0)
  timer, first hours of 22-06                6360  (saves 2897)
  cheapest hours of 22-06                    5506  (saves 3750)
```

These amounts follow from the invented prices and tariffs. They say nothing about what anyone can save in reality. A saving is calculated before rounding, so it can be 1 away from the difference between the amounts shown.

### With your own data

1. Put your export in `data/private/` (create the folder). It must be a UTF-8 file with the columns `Fradato;Tildato;Forbrug i kWh`. Everything in `data/`, `config.toml`, `output/`, all JSON files and all CSV files except the test fixture are ignored by git.
2. Copy `spotcost/config.example.toml` to `config.toml` and replace every price. The example values are invented.
3. Run:

```
python -m spotcost analyse --consumption data/private/consumption.csv --config config.toml --area DK1 --from 2025-10-01
```

Prices are fetched and cached in `data/cache/`. Use `--prices data/private/prices.json` to read a saved API response instead, and keep such files in that folder.

## Data source

Prices come from the dataset [DayAheadPrices](https://www.energidataservice.dk/tso-electricity/DayAheadPrices) at Energi Data Service. Source: Energinet (www.energidataservice.dk). The API is open and needs no key.

Read their [terms and conditions](https://www.energidataservice.dk/terms-and-conditions) before you share any data. Most of the portal is CC BY 4.0, but Day-Ahead Prices is on the list of exceptions (checked 29 December 2026). That is why this repository contains no real prices and the cache is ignored by git. Energinet also stores the IP address of each API call for three months.

## How it is tested

```
python -m pytest
```

Result: 90 passed (Python 3.12 on Windows, 3.11 and 3.13 on Linux). GitHub Actions runs the tests and the demo on both systems for every change. The tests do not use the network. Expected values are worked out by hand in the comments and cover the quarter-hour average, both clock changes, missing and duplicate hours, contract cost over a 745-hour October, load shifting, caching, rate limit errors and broken input files.

It has also been run once on a real export file with prices from the live API. That worked, but the result is private and not included.

## Known limitations

- Every cost is an estimate. The hourly average price assumes that power is used evenly within each hour. If prices are settled per quarter-hour, using it all in the most expensive quarter costs more than shown here.
- The dataset starts on 1 October 2025. Earlier consumption is counted as "price is missing". If none of the hours has a price, the program stops with an error instead of a report.
- The API answered "429 Too Many Requests" to a second call within about a minute. The program therefore fetches all missing months in one request. If it is still rejected, it stops and shows the waiting time, if the API gives one.
- Tariffs are one set of bands with a summer and a winter price. Tariffs that change during the year, and reduced electricity tax, are not supported.
- Contracts are spot price plus markup and monthly fee. Fixed-price contracts are not supported. The fee follows the period in the consumption file, also for hours without a price, while the energy cost only covers the hours that have one.
- The flexible load is a separate, made-up load that is priced on its own against past prices. It is not subtracted from the consumption file, and charging losses and battery limits are ignored. Nights that are too short for the load are counted and left out.
- "Cheapest hours" uses the actual day-ahead prices. They are published in the early afternoon for the following day, so they are known before the night starts.
- Clock times for the load follow the wall clock. When clocks change, 02:00 means 03:00 in March, where it does not exist, and the first of the two 02:00 hours in October.
- Only one export format is supported, and only hourly rows.

## How it was made

AI coding agents wrote most of the code. I set the requirements, chose between solutions, tested and approved.

MIT, see [LICENSE](LICENSE).
