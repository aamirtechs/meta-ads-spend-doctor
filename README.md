# meta-ads-spend-doctor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/aamirtechs/meta-ads-spend-doctor/blob/main/LICENSE) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/aamirtechs/meta-ads-spend-doctor/issues)

A zero-dependency Python CLI that audits a Meta Ads
Manager performance CSV export offline. Ads Manager will
happily show an ad set that spent 1500 with zero results,
a frequency of 6 on the same tired audience, a learning
limited ad set still burning budget, a paused campaign
with spend in the period, two campaigns whose names
differ only by case so reporting splits across them, a
CTR column that does not match clicks over impressions,
and a ROAS that does not match value over spend, and
nobody notices until the client asks where the money
went. Ads Manager charts the account as recorded. This
tool audits the export itself for the waste and the
contradictions.

It runs on your own machine, in CI, or inside a client
reporting script, with no ad account access, no API key
and no network. No client ad data leaves the machine,
which matters when the file is somebody else's budget.
It is the Meta sibling of
[google-ads-spend-doctor](https://github.com/aamirtechs/google-ads-spend-doctor).

## Try it in your browser

No install needed:
[aamirtechs.github.io/meta-ads-spend-doctor](https://aamirtechs.github.io/meta-ads-spend-doctor/)
runs the same audit 100% in your browser, with the
bundled sample loaded. Nothing is uploaded.

## Install

Requires Python 3.9 or newer. No dependencies beyond
the standard library.

```bash
pip install meta-ads-spend-doctor
```

Or run it straight from the source checkout:

```bash
python3 meta_ads_spend_doctor.py examples/sample.csv --as-of 2026-12-27
```

## Input

One row per campaign, ad set, ad, day or breakdown
slice, as Ads Manager writes it when you export
performance data to CSV. The full Meta column names are
understood, including `Amount spent (USD)`,
`CTR (all)`, `CTR (link click-through rate)`,
`CPC (all)`, `CPC (cost per link click)`,
`CPM (cost per 1,000 impressions)`, `Clicks (all)`,
`Link clicks`, `Cost per result`,
`Purchases conversion value` and `Purchase ROAS`.
Shorter spellings (`Spend`, `Campaign`, `Ad set`) and
snake_case API-style names (`amount_spent`,
`ad_set_name`) work too. Only two columns are required:
amount spent and impressions. Every other column is
optional, and checks that need a column the export does
not carry are named as skipped in the report, so a
narrow export never reads as a clean full audit.

Breakdown columns (Age, Gender, Placement, Publisher
platform, Platform position, Impression device, Country,
Region) are treated as extra dimensions: the same ad on
Feed and Stories is two slices, not a duplicate, and the
report breaks spend and results down per breakdown
value.

Money is read with Decimal arithmetic, never float.
Currency symbols and codes, thousands separators and
accounting parentheses are accepted. Percent columns
read as percent points with or without the percent
sign, the way Ads Manager writes them: a link CTR under
one percent is `0.50`, not the fraction `0.005`. Blank,
`-` and `--` metrics count as zero, which is how Meta
writes a metric that does not apply, but a blank amount
spent still warns. Dates accept ISO dates, `Dec 20,
2026` style dates and slash dates. A title row pasted
above the header and a Total row at the bottom are
detected, skipped and counted in the report.

Future reporting dates are judged as of today by
default. `--as-of YYYY-MM-DD` pins the audit date, which
is how the bundled examples are run below so their
numbers never drift.

## Usage

```bash
# Audit an Ads Manager export (exit 1 if any error is found)
python3 meta_ads_spend_doctor.py ads-export.csv

# CI gate: fail on warnings too
python3 meta_ads_spend_doctor.py ads-export.csv --strict

# Your own cost per result ceiling instead of the median rule
python3 meta_ads_spend_doctor.py ads-export.csv --target-cpa 25

# Smaller account: judge zero-result rows from 10 of spend
python3 meta_ads_spend_doctor.py ads-export.csv --min-spend 10

# Ranked zero-result spend list for a fixing spreadsheet
python3 meta_ads_spend_doctor.py ads-export.csv --waste-out waste.csv

# Machine-readable findings
python3 meta_ads_spend_doctor.py ads-export.csv --format csv --out findings.csv
python3 meta_ads_spend_doctor.py ads-export.csv --json

# Read from stdin
cat ads-export.csv | python3 meta_ads_spend_doctor.py -
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `csv_file` | required | Ads Manager CSV path, or `-` for stdin |
| `--min-spend SPEND` | `50` | Spend floor for the zero-result error and the spend spike check |
| `--target-cpa COST` | twice the median | Flag rows whose cost per result is above this |
| `--fatigue-frequency FREQ` | `3` | Warn when frequency is above this and the row still spends |
| `--tolerance PERCENT` | `5` | Percent allowance when checking exported rates against the raw columns |
| `--spike-multiplier MULTIPLE` | `3` | Warn when one day spends at least this many times the daily median |
| `--waste-out FILE` | off | Write the ranked zero-result spend list to this CSV file |
| `--format text\|json\|csv` | `text` | Report format; csv is one finding per row |
| `--json` | off | Shortcut for `--format json` |
| `--check` | off | CI gate: exit 1 when any error is found |
| `--strict` | off | Exit 1 on warnings as well as errors |
| `--fail-on error\|warning\|never` | `error` | Fail level; `--strict` and `--check` override it |
| `--as-of YYYY-MM-DD` | today | Judge future reporting dates as of this date |
| `--verbose` | off | Show every finding, not just examples |
| `--max-examples N` | `3` | Example findings per check code in text mode |
| `--out FILE` | stdout | Write the report to a file |

Exit codes: 0 clean at the fail level, 1 findings at
or above the fail level, 2 file or usage error
(missing file, empty file, or no header row with the
required columns).

## Example

Real output from the bundled messy sample
(`examples/sample.csv`, 25 rows), first 45 lines:

```text
meta-ads-spend-doctor 1.0.0
Rows: 25
Health score: 32/100
Errors: 14  Warnings: 16
Audit date: 2026-12-27
Currencies: EUR, USD
Days in file: 2026-12-20 to 2027-01-10

Spend: 11755.00  Impressions: 167100  Clicks: 7340  Link clicks: 5860  Results: 366  Conversion value: 29660.00
CTR 4.39 percent  Link CTR 3.51 percent  CPC 1.60  CPM 70.35  Cost per result 32.12  Median row cost per result 20.00  ROAS 2.52
Zero-result spend: 2825.00 across 5 row(s), 24.03 percent of spend

Top zero-result rows by wasted spend:
  Free Shoes B spend 1500.00 impressions 20000 clicks 600 running 1500.00 (12.76 percent of spend)
  Coupon C spend 600.00 impressions 10000 clicks 300 running 2100.00 (17.86 percent of spend)
  Ad L spend 400.00 impressions 4000 clicks 200 running 2500.00 (21.27 percent of spend)
  Ad N spend 250.00 impressions 5000 clicks 0 running 2750.00 (23.39 percent of spend)
  Ad F spend 75.00 impressions 0 clicks 0 running 2825.00 (24.03 percent of spend)

Per campaign:
  Broken rows 5 spend 525.00 results 25 zero-result 75.00 (14.29 percent)
  Daily rows 6 spend 1100.00 results 55 zero-result 0.00 (0.00 percent)
  Euro Test rows 1 spend 500.00 results 25 zero-result 0.00 (0.00 percent)
  Future rows 1 spend 500.00 results 25 zero-result 0.00 (0.00 percent)
  Math rows 2 spend 2000.00 results 100 zero-result 0.00 (0.00 percent)
  Premium rows 1 spend 1500.00 results 10 zero-result 0.00 (0.00 percent)
  Promo rows 1 spend 200.00 results 10 zero-result 0.00 (0.00 percent)
  Retargeting rows 1 spend 1080.00 results 36 zero-result 0.00 (0.00 percent)
  Shoes Sale rows 4 spend 3200.00 results 55 zero-result 2100.00 (65.62 percent)
  Traffic rows 1 spend 250.00 results 0 zero-result 250.00 (100.00 percent)
  Value rows 1 spend 400.00 results 0 zero-result 400.00 (100.00 percent)
  shoes  sale rows 1 spend 500.00 results 25 zero-result 0.00 (0.00 percent)

Per placement:
  Feed rows 25 spend 11755.00 results 366

Top fixes:
  zero_result_spend x4
  frequency_fatigue x1
  learning_limited x1
  paused_with_spend x1
  spend_without_impressions x1

Findings:
[ERROR] zero_result_spend x4
```

Every finding then prints grouped by code, with the row
and what is wrong. The sample exits 1. Its 14 errors
and 16 warnings cover most checks in the tool: four
zero-result rows above the spend floor, spend with zero
impressions, clicks above impressions, link clicks
above all clicks, both CTR columns over 100 percent,
reach above impressions, mixed USD and EUR currencies,
spend with zero clicks on a traffic campaign, an
unreadable impressions cell and a negative spend, plus
warnings for frequency fatigue, a learning limited ad
set, a paused row still spending, CTR, CPC, CPM,
frequency and ROAS arithmetic breaks, a frequency below
one, a cost per result far above the median, conversion
value with zero results, a campaign name split across
two spellings, a duplicated slice, a future reporting
date, a gap in a daily series and a one-day spend
spike. Zero-result spend is 2825.00 across 5 rows,
24.03 percent of all spend in the file, ranked with a
running total so the worst rows are fixed first.

The other bundled examples, all run with
`--as-of 2026-12-27`:

* `examples/clean.csv`: 6 rows, 0 errors, 0 warnings,
  health 100, exit 0.
* `examples/warnings-only.csv`: 8 rows, 0 errors,
  8 warnings, health 80, exit 0 by default and with
  `--check`, exit 1 with `--strict`. The warnings are
  frequency fatigue, a campaign name variant, a paused
  row with spend, a learning limited ad set, a high
  cost per result, a CTR mismatch, a frequency mismatch
  and a future date.

## Checks

Errors:

* `zero_result_spend`: spend at or above `--min-spend`
  with zero results and real impressions, ranked in the
  waste list. Fractional results from modelled
  attribution are real results and never count as zero.
* `spend_without_impressions`: money spent with zero
  impressions.
* `spend_without_clicks`: spend with zero clicks on a
  campaign buying clicks (traffic objective or a link
  click result type). Awareness rows buy impressions on
  purpose and are exempt.
* `clicks_without_impressions` and
  `clicks_exceed_impressions`: clicks that cannot have
  happened on those impressions.
* `link_clicks_exceed_clicks`: link clicks are a subset
  of clicks (all), so they can never be the bigger
  number.
* `reach_exceeds_impressions`: nobody can be reached
  without an impression.
* `ctr_over_100` and `link_ctr_over_100`: a rate column
  above 100 percent.
* `mixed_currencies`: more than one currency across the
  currency column, the amount spent header and spend
  cell symbols. Spend totals across currencies are
  meaningless, and this tool never converts money.
* `date_range_inverted`: reporting ends before it
  starts.
* `negative_value`: negative impressions, reach, clicks,
  link clicks, spend, results or conversion value.
* `invalid_number` and `invalid_date`: a cell that is
  not a number or date. Currency symbols and thousands
  separators are fine.
* `bad_row`: more cells than the header, the sign of an
  unquoted comma shifting the columns.

Warnings:

* `high_cost_per_result`: cost per result above
  `--target-cpa`, or above twice the median row cost
  per result for the same result type when no target is
  set (needs at least 3 rows of that result type, so a
  purchase and a link click never share a median).
* `frequency_fatigue`: frequency above
  `--fatigue-frequency` on a row still spending.
* `learning_limited`: delivery is learning limited and
  the row spent money without enough results to leave
  learning.
* `paused_with_spend`: delivery paused, completed,
  rejected or similar, but the row still shows spend in
  the period.
* `duplicate_name_variant`: a campaign, ad set or ad
  name that appears under two spellings differing only
  by case or spacing, which silently splits reporting.
* `duplicate_row_key`: the same campaign, ad set, ad,
  day and breakdown values twice, which double counts
  in any sum. Different breakdown values are different
  slices and never flagged.
* `ctr_mismatch`, `link_ctr_mismatch`, `cpc_mismatch`,
  `link_cpc_mismatch`, `cpm_mismatch`,
  `frequency_mismatch`, `cost_per_result_mismatch`,
  `roas_mismatch`: the exported rate disagrees with the
  raw columns beyond `--tolerance` percent (with a
  small rounding floor), so one column came from a
  different date range, breakdown or attribution
  window. A summed reach column is the classic cause
  of frequency breaks, because reach does not add up
  across days or breakdowns.
* `frequency_below_one`: anyone reached saw the ad at
  least once.
* `impressions_without_reach`: impressions with nobody
  reached.
* `results_without_clicks`: results with zero clicks.
  View-through attribution can do this legitimately; on
  click attribution it means double fired tracking.
* `value_without_results`: conversion value with no
  result count, an attribution settings mismatch.
* `future_date`: reporting date after `--as-of`.
* `reporting_gap`: a daily series for one slice with
  missing days between its first and last day. A paused
  day legitimately has no row; the warning asks you to
  confirm that is what happened.
* `spend_spike`: one day at or above
  `--spike-multiplier` times the daily median spend
  for the same slice, and at or above `--min-spend`.
* `missing_spend`: blank amount spent counted as zero.
* `missing_label`: spend with no campaign, ad set or ad
  name to trace it to.
* `duplicate_column`: two columns map to the same field;
  only the first is read.

The summary also prints total spend, impressions,
clicks, link clicks, results and conversion value,
overall CTR, link CTR, CPC, CPM, cost per result,
median row cost per result and ROAS, the currencies and
days present, skipped checks, the top ten zero-result
rows by wasted spend with a running total and share of
spend, and per campaign and per breakdown breakdowns.
`--waste-out` writes the full ranked zero-result list
as CSV, ready to work through worst first. Review it
before pausing anything: a row can be zero result in
this window because tracking broke, and pausing a good
ad for a broken pixel is the expensive version of the
same mistake.

## Health score

```text
health = max(0, 100 - (100 * errors + 20 * warnings) // rows)
```

One error per row scores 0. A clean file scores 100.
The score is a triage number for comparing exports over
time, not a grade.

## Judgment calls

* Zero-result spend is an error, not a warning, once it
  passes `--min-spend`: it is the finding the tool
  exists for, and a CI gate should fail on it. Rows
  below the floor, and the spend-without-impressions
  row that already errors for that reason, still appear
  in the ranked waste list; they just do not add a
  second error.
* High cost per result is judged against twice the
  median, not the mean, so one expensive row cannot
  raise the bar for itself, and the median is per
  result type. With fewer than 3 rows of a type the
  check stays off unless `--target-cpa` is set.
* Spend with zero clicks is only an error when clicks
  are what the campaign buys. Meta sells impressions
  too, and flagging an awareness campaign for doing its
  job would teach people to ignore the report.
* Rate arithmetic allows `--tolerance` percent plus a
  rounding floor, because Ads Manager exports rates to
  two decimals. A CPC of 0.01 on tiny spend is rounding,
  not corruption.
* Reach is never summed into a headline total, because
  reach does not add up across rows. It is only checked
  row by row against impressions and frequency.
* Blank and `--` metrics count as zero for sums and
  checks, because that is what they mean in an Ads
  Manager export, but a blank amount spent still warns:
  zero spend should be written as 0.
* Optional columns that are absent switch their checks
  off and are named as skipped, instead of flagging
  every row: no Results column means no waste check,
  and the report says so.
* Preamble and total rows are counted in the report, so
  a skipped row is never a silent surprise. A row is a
  total row when its campaign, ad set or ad name starts
  with the word Total.

## Development

```bash
python3 -m unittest discover -s tests
```

161 tests, zero dependencies. Examples live in
`examples/` and are covered by the test suite, so the
numbers in this README cannot drift silently.

## License

MIT. Copyright (c) 2026 Amir Hussain.
