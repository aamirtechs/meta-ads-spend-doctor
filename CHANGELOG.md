# Changelog

## 1.0.0 - 2026-12-27

Initial release.

* Offline audit of one Meta Ads Manager performance CSV
  export, campaign, ad set or ad level, one row per
  object, day or breakdown slice. Full Meta column names
  are understood, including Amount spent (USD), CTR
  (all), CTR (link click-through rate), CPC (all), CPC
  (cost per link click), CPM (cost per 1,000
  impressions), Clicks (all), Link clicks, Cost per
  result, Purchases conversion value and Purchase ROAS,
  plus shorter and snake_case spellings. Only amount
  spent and impressions are required; checks that need
  an absent column are named as skipped in the report.
  Breakdown columns (age, gender, placement, publisher
  platform, platform position, impression device,
  country, region) are treated as extra dimensions for
  duplicate detection and per-value breakdowns. A title
  row above the header and a Total row are detected,
  skipped and counted.
* Errors: zero-result spend at or above `--min-spend`
  (default 50) ranked by waste with a running total,
  spend with zero impressions, spend with zero clicks
  on a campaign buying clicks, clicks without or above
  impressions, link clicks above all clicks, reach
  above impressions, CTR and link CTR over 100 percent,
  mixed currencies across the currency column, the
  amount spent header and spend cell symbols, inverted
  reporting date ranges, negative core metrics,
  unreadable numbers and dates, malformed rows.
* Warnings: cost per result above `--target-cpa` or
  twice the median for the same result type, frequency
  fatigue above `--fatigue-frequency` (default 3) on a
  row still spending, learning limited ad sets still
  spending, paused or completed rows still showing
  spend, campaign, ad set and ad names split across
  case or spacing variants, duplicated slices, CTR,
  link CTR, CPC, link CPC, CPM, frequency, cost per
  result and ROAS arithmetic breaks beyond
  `--tolerance` percent (default 5, with a rounding
  floor), frequency below one, impressions without
  reach, results without clicks, conversion value
  without results, future reporting dates versus
  `--as-of`, gaps in a daily series, one-day spend
  spikes at or above `--spike-multiplier` (default 3)
  times the daily median, blank amount spent, spend
  with no label, duplicate columns.
* Money is Decimal throughout. Percent columns read as
  percent points with or without the percent sign, the
  way Ads Manager writes them. Dates accept ISO,
  month-name and slash forms. Reach is checked row by
  row and never summed into a headline total.
* Report: rows, health score (100 minus (100 times
  errors plus 20 times warnings) divided by rows,
  floored at 0), audit date, currencies, days present,
  skipped preamble and total rows, skipped checks,
  totals and overall rates, zero-result spend and its
  share, top ten wasted rows with running totals, per
  campaign and per breakdown breakdowns, findings by
  code, findings grouped by code. `--waste-out` writes
  the full ranked zero-result list as CSV.
* Flags: `--min-spend`, `--target-cpa`,
  `--fatigue-frequency`, `--tolerance`,
  `--spike-multiplier`, `--waste-out`,
  `--format text|json|csv`, `--json`, `--check`,
  `--strict`, `--fail-on error|warning|never`,
  `--as-of`, `--verbose`, `--max-examples`, `--out`.
  Exit codes 0 clean at the fail level, 1 findings at
  or above it, 2 file or usage error.
* Examples: `examples/clean.csv` (6 rows, health 100,
  exit 0), `examples/warnings-only.csv` (8 rows,
  0 errors, 8 warnings, health 80, exit 0 by default
  and 1 with `--strict`), `examples/sample.csv`
  (25 rows, 14 errors, 16 warnings, health 32,
  exit 1), all run with `--as-of 2026-12-27`.
* Judgment calls: zero-result spend is an error above
  the floor because it is the finding the tool exists
  for; spend with zero clicks is only an error when
  clicks are what the campaign buys, so awareness rows
  are exempt; high cost per result is judged per result
  type against twice the median, never the mean;
  fractional results are real results.
* Browser demo at
  https://aamirtechs.github.io/meta-ads-spend-doctor/
  with the sample preloaded, running fully in the
  browser with a report matching the CLI.
* Zero dependencies, Python 3.9 or newer. 161 tests.
