#!/usr/bin/env python3
"""Offline auditor for a Meta Ads Manager CSV export.

Zero dependencies, Python 3.9 or newer, standard library only.
Reads a campaign, ad set or ad level performance export (one
row per campaign, ad set, ad, day or breakdown slice) and
reports where the money went with nothing back and where the
export contradicts itself: spend with zero results ranked by
wasted spend, cost per result far above the account median or
a target, CTR, CPC, CPM, frequency and ROAS arithmetic that
does not match the raw columns, clicks or reach above
impressions, link clicks above all clicks, frequency fatigue
on rows still spending, learning limited ad sets, paused rows
still showing spend, duplicate campaign, ad set or ad names
that differ only by case or spacing, mixed currencies, future
reporting dates, gaps in a daily series and one-day spend
spikes. No ad account access, no API key, no network: client
ad data never leaves the file.

Meta exports name columns in full, for example "Amount spent
(USD)", "CTR (link click-through rate)" and "CPM (cost per
1,000 impressions)". Those spellings, plus shorter and
snake_case variants, are all accepted. Breakdown columns such
as Age, Placement or Publisher platform are treated as extra
dimensions, so the same ad on two placements is two slices,
not a duplicate. Checks that need a column the export does
not carry are named as skipped in the report, so a narrow
export never reads as a clean full audit.
"""
import argparse
import csv
import io
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

VERSION = "1.0.0"

# Canonical field -> accepted header spellings, after header
# normalisation (lowercase, underscores, dots and hyphens
# turned into spaces, commas removed, a trailing currency code
# in parentheses dropped). Parenthetical words that carry
# meaning, such as "(all)" versus "(link click-through
# rate)", are kept, because Meta uses them to tell columns
# apart.
FIELD_HEADERS = {
    "campaign": ["campaign name", "campaign"],
    "ad_set": ["ad set name", "ad set", "adset name", "adset"],
    "ad": ["ad name", "ad"],
    "status": ["delivery", "delivery status", "status",
               "ad delivery", "ad set delivery",
               "campaign delivery", "effective status"],
    "objective": ["objective", "campaign objective"],
    "impressions": ["impressions", "impression", "impr"],
    "reach": ["reach"],
    "frequency": ["frequency"],
    "clicks": ["clicks all", "clicks", "all clicks"],
    "link_clicks": ["link clicks", "outbound clicks",
                    "clicks link"],
    "ctr": ["ctr all", "ctr", "click through rate all",
            "click through rate"],
    "link_ctr": ["ctr link click through rate", "link ctr",
                 "ctr link", "outbound ctr",
                 "link click through rate"],
    "cpc": ["cpc all", "cpc", "cost per click all",
            "cost per click", "average cpc", "avg cpc"],
    "link_cpc": ["cpc cost per link click",
                 "cost per link click", "cpc link",
                 "cost per outbound click"],
    "cpm": ["cpm cost per 1000 impressions", "cpm",
            "cost per 1000 impressions",
            "cost per thousand impressions"],
    "spend": ["amount spent", "spend", "cost",
              "total spend", "amount spend"],
    "results": ["results", "result", "conversions",
                "purchases", "website purchases"],
    "result_type": ["result type", "results type",
                    "conversion type"],
    "cost_per_result": ["cost per result",
                        "cost per results",
                        "cost per conversion",
                        "cost per purchase"],
    "conversion_value": ["purchases conversion value",
                         "website purchases conversion value",
                         "conversion value", "purchase value",
                         "total conversion value",
                         "conversions value", "revenue"],
    "roas": ["purchase roas return on ad spend",
             "purchase roas", "roas",
             "return on ad spend",
             "website purchase roas"],
    "currency": ["currency", "account currency",
                 "currency code"],
    "date": ["day", "date"],
    "reporting_start": ["reporting starts",
                        "reporting start", "start date",
                        "date start"],
    "reporting_end": ["reporting ends", "reporting end",
                      "end date", "date end"],
}
REQUIRED_FIELDS = ["spend", "impressions"]

# Breakdown columns Meta adds when an export is broken down by
# age, placement and the like. They are dimensions: the same
# ad under two values is two slices of one ad.
BREAKDOWN_HEADERS = {
    "age": ["age"],
    "gender": ["gender"],
    "placement": ["placement"],
    "publisher_platform": ["publisher platform"],
    "platform_position": ["platform position"],
    "impression_device": ["impression device",
                          "device platform", "device"],
    "country": ["country"],
    "region": ["region"],
    "dma_region": ["dma region"],
    "audience_network": ["audience network"],
}

NUMERIC_FIELDS = ["impressions", "reach", "frequency",
                  "clicks", "link_clicks", "cpc", "link_cpc",
                  "cpm", "spend", "results",
                  "cost_per_result", "conversion_value"]
PERCENT_FIELDS = ["ctr", "link_ctr"]
CORE_FIELDS = ["impressions", "reach", "clicks",
               "link_clicks", "spend", "results",
               "conversion_value"]

INACTIVE_STATUSES = {
    "paused", "inactive", "completed", "not delivering",
    "rejected", "campaign paused", "ad set paused",
    "ad paused", "off", "ended", "archived", "deleted",
    "disapproved",
}
TOTAL_RE = re.compile(r"^(total|account total)\b",
                      re.IGNORECASE)
CURRENCY_CODES = {
    "USD", "EUR", "GBP", "PKR", "INR", "AUD", "CAD", "AED",
    "SAR", "JPY", "CHF", "NZD", "SGD", "HKD", "ZAR", "BRL",
    "MXN", "PLN", "SEK", "NOK", "DKK", "TRY", "KRW", "IDR",
    "MYR", "PHP", "THB", "VND", "BDT", "LKR", "NGN", "KES",
    "EGP", "QAR", "KWD", "BHD", "OMR", "JOD", "ILS", "UAH",
    "CZK", "HUF", "RON", "BGN", "HRK", "ISK", "CLP", "COP",
    "PEN", "ARS", "UYU", "TWD", "CNY", "RUB",
}
CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP",
                    "¥": "JPY", "₹": "INR", "₨": "PKR"}


class UsageError(Exception):
    pass


def normalize_header(cell):
    """Fold a header cell to its lookup spelling.

    Returns (spelling, currency_code_or_None). A currency code
    in parentheses, as in "Amount spent (USD)", is dropped
    from the spelling and returned separately. Other
    parenthetical words stay, because "(all)" and "(link
    click-through rate)" name different columns.
    """
    text = (cell or "").strip().lower()
    currency = None
    match = re.search(r"\(([a-z]{3})\)\s*$", text)
    if match and match.group(1).upper() in CURRENCY_CODES:
        currency = match.group(1).upper()
        text = text[:match.start()].strip()
    text = text.replace("(", " ").replace(")", " ")
    text = text.replace("_", " ").replace(".", " ")
    text = text.replace("-", " ").replace(",", "")
    text = text.replace("/", " ")
    return re.sub(r"\s+", " ", text).strip(), currency


def parse_number(raw):
    """Return (Decimal or None, is_error, currency_or_None).

    Accepts currency symbols and codes, thousands separators,
    spaces and accounting parentheses for negatives. Blank,
    "-" and "--" mean no data and return None with no error,
    which is how Meta writes a metric that does not apply.
    """
    text = (raw or "").strip()
    if text in ("", "-", "--"):
        return None, False, None
    currency = None
    for symbol, code in CURRENCY_SYMBOLS.items():
        if symbol in text:
            currency = code
            text = text.replace(symbol, "")
    code_match = re.match(r"^([A-Z]{3})\s+", text)
    if code_match and code_match.group(1) in CURRENCY_CODES:
        currency = code_match.group(1)
        text = text[code_match.end():]
    code_match = re.search(r"\s+([A-Z]{3})$", text)
    if code_match and code_match.group(1) in CURRENCY_CODES:
        currency = code_match.group(1)
        text = text[:code_match.start()]
    text = text.strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1].strip()
    text = text.replace(",", "").replace(" ", "")
    if text.endswith("%"):
        text = text[:-1]
    try:
        return Decimal(text), False, currency
    except InvalidOperation:
        return None, True, currency


def parse_percent(raw):
    """Return a rate in percent points, or (None, is_error).

    "5.00%", "5" and "0.50" all mean percent points, which
    is how Ads Manager writes CTR: a link CTR under one
    percent is exported as 0.50, not as the fraction 0.005.
    A bare value is therefore never scaled up.
    """
    text = (raw or "").strip()
    if text in ("", "-", "--"):
        return None, False
    value, err, _ = parse_number(text)
    if err or value is None:
        return None, err
    return value, False


def parse_roas(raw):
    """Return ROAS as a ratio, or (None, is_error).

    Ads Manager writes ROAS as a ratio such as 3.50. A value
    with a percent sign, such as 350%, is read as the ratio
    3.5. A bare value is always the ratio itself.
    """
    text = (raw or "").strip()
    if text in ("", "-", "--"):
        return None, False
    has_percent = text.endswith("%")
    value, err, _ = parse_number(text)
    if err or value is None:
        return None, err
    if has_percent:
        value = value / 100
    return value, False


DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y",
                "%d %B %Y", "%b %d %Y", "%B %d %Y")


def parse_date(raw):
    """Return (date or None, is_error).

    Accepts ISO dates, "Dec 20, 2026" style dates with or
    without the comma, datetimes (the date part is used) and
    slash dates. A slash date is read month first, the Meta
    US default, unless the first part cannot be a month, in
    which case it is read day first.
    """
    text = (raw or "").strip()
    if text in ("", "-", "--"):
        return None, False
    text = text.replace(",", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if "T" in text:
        text = text.split("T")[0]
    elif " " in text and re.match(r"^\d{4}-\d{2}-\d{2} ",
                                  text):
        text = text.split(" ")[0]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date(), False
        except ValueError:
            continue
    match = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", text)
    if match:
        first, second, year = (int(match.group(1)),
                               int(match.group(2)),
                               int(match.group(3)))
        if first > 12 and second <= 12:
            day, month = first, second
        else:
            month, day = first, second
        try:
            return date(year, month, day), False
        except ValueError:
            return None, True
    return None, True


def fmt_money(value):
    if value is None:
        return ""
    return format(Decimal(value).quantize(Decimal("0.01")),
                  "f")


def fmt_num(value, places="0.01"):
    if value is None:
        return ""
    return format(Decimal(value).quantize(Decimal(places)),
                  "f")


def fmt_count(value):
    if value is None:
        return ""
    value = Decimal(value)
    if value == value.to_integral_value():
        return format(value.quantize(Decimal("1")), "f")
    return format(value.normalize(), "f")


def median(values):
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


class Finding:
    def __init__(self, severity, code, row, label, message,
                 fix):
        self.severity = severity
        self.code = code
        self.row = row
        self.label = label
        self.message = message
        self.fix = fix

    def as_dict(self):
        return {"severity": self.severity, "code": self.code,
                "row": self.row, "label": self.label,
                "message": self.message, "fix": self.fix}


def row_label(row):
    for field in ("ad", "ad_set", "campaign"):
        value = (row.get(field) or "").strip()
        if value:
            return value
    return "(row %d)" % row["_row"]


def normalize_name(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def row_key(row):
    """Identity of a slice: names, day and breakdown values."""
    parts = [normalize_name(row.get(f))
             for f in ("campaign", "ad_set", "ad")]
    day = row.get("_date")
    parts.append(day.isoformat() if day else "")
    dims = row.get("_dimensions") or {}
    for name in sorted(dims):
        parts.append("%s=%s" % (name,
                                normalize_name(dims[name])))
    return tuple(parts)


def prepare(rows):
    """Parse every numeric and date field once per row."""
    for r in rows:
        for field in NUMERIC_FIELDS:
            value, err, currency = parse_number(r.get(field))
            r["_" + field] = value
            r["_" + field + "_err"] = err
            if field == "spend":
                r["_spend_currency"] = currency
        for field in PERCENT_FIELDS:
            value, err = parse_percent(r.get(field))
            r["_" + field] = value
            r["_" + field + "_err"] = err
        roas, roas_err = parse_roas(r.get("roas"))
        r["_roas"] = roas
        r["_roas_err"] = roas_err
        for field in ("date", "reporting_start",
                      "reporting_end"):
            value, err = parse_date(r.get(field))
            r["_" + field] = value
            r["_" + field + "_err"] = err
        # Blank or "--" core metrics count as zero for sums
        # and checks; the raw None is kept so a blank spend
        # can still be told apart from a real zero.
        for field in CORE_FIELDS:
            value = r["_" + field]
            r["_" + field + "_z"] = (Decimal(0)
                                     if value is None
                                     else value)


def skipped_checks(opts):
    """Name the checks this export cannot support."""
    skipped = []
    checks = [
        ("results", "zero-result waste and cost per result"),
        ("reach", "reach and frequency arithmetic"),
        ("frequency", "frequency fatigue"),
        ("clicks", "clicks against impressions"),
        ("link_clicks", "link clicks against all clicks"),
        ("ctr", "CTR arithmetic"),
        ("link_ctr", "link CTR arithmetic"),
        ("cpc", "CPC arithmetic"),
        ("link_cpc", "link CPC arithmetic"),
        ("cpm", "CPM arithmetic"),
        ("cost_per_result", "cost per result arithmetic"),
        ("conversion_value", "conversion value checks"),
        ("roas", "ROAS arithmetic"),
        ("status", "paused and learning limited checks"),
        ("campaign", "duplicate campaign name variants"),
        ("ad_set", "duplicate ad set name variants"),
        ("ad", "duplicate ad name variants"),
    ]
    for field, label in checks:
        if not opts.get("has_" + field + "_column", True):
            skipped.append("%s (no %s column)"
                           % (label, field.replace("_", " ")))
    if not (opts.get("has_date_column", True)
            or opts.get("has_reporting_start_column", True)):
        skipped.append("date checks (no day or reporting "
                       "starts column)")
    return skipped


def audit(rows, opts=None):
    """rows: list of dicts keyed by canonical field, with _row.

    Returns findings. Also prepares rows in place so
    summarize() can reuse the parsed values.
    """
    opts = dict(opts or {})
    opts.setdefault("min_spend", Decimal("50"))
    opts.setdefault("target_cpa", None)
    opts.setdefault("fatigue_frequency", Decimal("3"))
    opts.setdefault("tolerance", Decimal("5"))
    opts.setdefault("spike_multiplier", Decimal("3"))
    opts.setdefault("as_of", date.today())
    for field in FIELD_HEADERS:
        opts.setdefault("has_" + field + "_column", True)
    min_spend = opts["min_spend"]
    tolerance = opts["tolerance"]
    findings = []

    def add(sev, code, row, label, msg, fix):
        findings.append(Finding(sev, code, row, label, msg,
                                fix))

    prepare(rows)
    total_spend = sum((r["_spend_z"] for r in rows),
                      Decimal(0))

    def rate_differs(exported, computed, floor):
        """True when an exported rate breaks its arithmetic.

        The allowance is the larger of a rounding floor and
        --tolerance percent of the computed value, so a CPC
        exported to two decimals is not judged like a CPM in
        the hundreds.
        """
        allowed = max(floor,
                      abs(computed) * tolerance / 100)
        return abs(exported - computed) > allowed

    # Cost per result yardsticks, one per result type: a
    # purchase and a link click never share a median.
    cpas_by_type = defaultdict(list)
    for r in rows:
        if r["_results_z"] > 0 and r["_spend_z"] > 0:
            key = normalize_name(r.get("result_type"))
            cpas_by_type[key].append(
                r["_spend_z"] / r["_results_z"])
    median_by_type = {k: median(v)
                      for k, v in cpas_by_type.items()}

    currencies = set()
    if opts.get("header_currency"):
        currencies.add(opts["header_currency"])
    for r in rows:
        raw = (r.get("currency") or "").strip().upper()
        if raw:
            currencies.add(raw)
        if r.get("_spend_currency"):
            currencies.add(r["_spend_currency"])

    for r in rows:
        row = r["_row"]
        label = row_label(r)
        impr = r["_impressions"]
        reach = r["_reach"]
        clicks = r["_clicks"]
        link = r["_link_clicks"]
        spend = r["_spend_z"]
        results = r["_results_z"]
        value = r["_conversion_value_z"]
        status = normalize_name(r.get("status"))
        objective = normalize_name(r.get("objective"))
        result_type = normalize_name(r.get("result_type"))

        if r.get("_extra_cells"):
            add("error", "bad_row", row, label,
                "Row has %d more cell(s) than the header; an "
                "unquoted comma has shifted the columns"
                % r["_extra_cells"],
                "Quote fields that contain commas, for "
                "example a campaign name, and re-export.")

        for field in NUMERIC_FIELDS + PERCENT_FIELDS + ["roas"]:
            if r.get("_" + field + "_err"):
                add("error", "invalid_number", row, label,
                    "%s value %r is not a number this tool "
                    "can read"
                    % (field.replace("_", " "),
                       (r.get(field) or "").strip()),
                    "Export plain numbers. Currency symbols "
                    "and thousands separators are fine, text "
                    "is not.")
        for field in ("date", "reporting_start",
                      "reporting_end"):
            if r.get("_" + field + "_err"):
                add("error", "invalid_date", row, label,
                    "%s value %r is not a date this tool can "
                    "read"
                    % (field.replace("_", " "),
                       (r.get(field) or "").strip()),
                    "Export ISO dates (YYYY-MM-DD) so the "
                    "reporting period can be checked.")

        if r["_spend"] is None and not r["_spend_err"]:
            add("warning", "missing_spend", row, label,
                "Amount spent is blank, so this row is "
                "counted as zero spend",
                "Write 0 for a genuinely free row; a blank "
                "spend hides whether money was spent.")

        for field in CORE_FIELDS:
            cell = r["_" + field]
            if cell is not None and cell < 0:
                add("error", "negative_value", row, label,
                    "%s is negative (%s), which an Ads "
                    "Manager export should never contain"
                    % (field.replace("_", " "),
                       fmt_num(cell)),
                    "Check for a sign flip or a refund row "
                    "merged into the export.")

        if spend > 0 and not any(
                (r.get(f) or "").strip() for f in
                ("campaign", "ad_set", "ad")):
            add("warning", "missing_label", row, label,
                "Row spent %s but has no campaign, ad set "
                "or ad name" % fmt_money(spend),
                "Without a label the spend cannot be traced "
                "back to anything in the account.")

        # Export integrity: counts that cannot coexist.
        if spend > 0 and impr == 0:
            add("error", "spend_without_impressions", row,
                label,
                "Spent %s with zero impressions"
                % fmt_money(spend),
                "Meta charges for delivery. Spend with no "
                "impressions means a shifted column, a "
                "filtered impressions column, or billing "
                "from another account mixed in.")
        if clicks is not None and impr is not None:
            if clicks > 0 and impr == 0:
                add("error", "clicks_without_impressions",
                    row, label,
                    "%s clicks with zero impressions"
                    % fmt_count(clicks),
                    "Clicks cannot happen without "
                    "impressions. The columns are not "
                    "describing the same traffic.")
            elif clicks > impr > 0:
                add("error", "clicks_exceed_impressions",
                    row, label,
                    "%s clicks on %s impressions is a CTR "
                    "over 100 percent"
                    % (fmt_count(clicks), fmt_count(impr)),
                    "Check the date range and breakdown "
                    "settings; the columns come from "
                    "different slices.")
        if link is not None and clicks is not None \
                and link > clicks:
            add("error", "link_clicks_exceed_clicks", row,
                label,
                "%s link clicks but only %s clicks (all); "
                "link clicks are a subset of all clicks"
                % (fmt_count(link), fmt_count(clicks)),
                "One of the two click columns came from a "
                "different date range or breakdown.")
        if reach is not None and impr is not None:
            if reach > impr:
                add("error", "reach_exceeds_impressions",
                    row, label,
                    "Reach %s is above impressions %s; "
                    "nobody can be reached without an "
                    "impression"
                    % (fmt_count(reach), fmt_count(impr)),
                    "Reach and impressions came from "
                    "different date ranges or breakdowns. "
                    "Re-export both together.")
            elif impr > 0 and reach == 0:
                add("warning", "impressions_without_reach",
                    row, label,
                    "%s impressions with zero reach"
                    % fmt_count(impr),
                    "Impressions with nobody reached means "
                    "the reach column was filtered or "
                    "zeroed in a spreadsheet.")

        # Rate arithmetic: exported rate against raw columns.
        for field, numerator, code, display in (
                ("ctr", clicks, "ctr_mismatch", "CTR (all)"),
                ("link_ctr", link, "link_ctr_mismatch",
                 "CTR (link click-through rate)")):
            exported = r["_" + field]
            if exported is None:
                continue
            if exported > 100:
                add("error", field + "_over_100", row, label,
                    "%s is %s percent, which is impossible"
                    % (display, fmt_num(exported)),
                    "The rate column is corrupt or was "
                    "pasted from another report. Re-export "
                    "before trusting any rate in this file.")
            elif numerator is not None and impr:
                computed = numerator * 100 / impr
                if rate_differs(exported, computed,
                                Decimal("0.5")):
                    add("warning", code, row, label,
                        "%s says %s percent but %s clicks on "
                        "%s impressions is %s percent"
                        % (display, fmt_num(exported),
                           fmt_count(numerator),
                           fmt_count(impr),
                           fmt_num(computed)),
                        "One of the three columns came from "
                        "a different date range or "
                        "breakdown.")
        for field, denominator, code, display, unit in (
                ("cpc", clicks, "cpc_mismatch", "CPC (all)",
                 "clicks"),
                ("link_cpc", link, "link_cpc_mismatch",
                 "CPC (cost per link click)", "link clicks")):
            exported = r["_" + field]
            if exported is not None and denominator \
                    and spend > 0:
                computed = spend / denominator
                if rate_differs(exported, computed,
                                Decimal("0.02")):
                    add("warning", code, row, label,
                        "%s says %s but spend %s over %s %s "
                        "is %s"
                        % (display, fmt_money(exported),
                           fmt_money(spend),
                           fmt_count(denominator), unit,
                           fmt_money(computed)),
                        "One of the columns came from a "
                        "different date range or breakdown.")
        if r["_cpm"] is not None and impr and spend > 0:
            computed = spend * 1000 / impr
            if rate_differs(r["_cpm"], computed,
                            Decimal("0.02")):
                add("warning", "cpm_mismatch", row, label,
                    "CPM says %s but spend %s over %s "
                    "impressions is %s per 1,000"
                    % (fmt_money(r["_cpm"]),
                       fmt_money(spend), fmt_count(impr),
                       fmt_money(computed)),
                    "One of the columns came from a "
                    "different date range or breakdown.")
        frequency = r["_frequency"]
        if frequency is not None and impr and reach:
            computed = impr / reach
            if rate_differs(frequency, computed,
                            Decimal("0.05")):
                add("warning", "frequency_mismatch", row,
                    label,
                    "Frequency says %s but %s impressions "
                    "over reach %s is %s"
                    % (fmt_num(frequency), fmt_count(impr),
                       fmt_count(reach), fmt_num(computed)),
                    "Frequency, impressions and reach came "
                    "from different slices. Reach does not "
                    "add up across days or breakdowns, so "
                    "check for a summed reach column.")
        if frequency is not None and 0 < frequency < 1 \
                and impr:
            add("warning", "frequency_below_one", row, label,
                "Frequency is %s on %s impressions; anyone "
                "reached saw the ad at least once"
                % (fmt_num(frequency), fmt_count(impr)),
                "The frequency column was averaged or "
                "scaled in a spreadsheet, or reach was "
                "summed across slices.")

        # Fatigue: the same people seeing the ad again and
        # again while it still spends.
        if frequency is not None \
                and frequency > opts["fatigue_frequency"] \
                and spend > 0:
            add("warning", "frequency_fatigue", row, label,
                "Frequency %s is above %s and the row still "
                "spent %s"
                % (fmt_num(frequency),
                   fmt_num(opts["fatigue_frequency"]),
                   fmt_money(spend)),
                "Refresh the creative, widen the audience, "
                "or cap frequency before the same people "
                "see it again. Tune with "
                "--fatigue-frequency.")

        # Spend with no clicks only proves waste when clicks
        # are what the campaign buys. Awareness rows are
        # exempt: they buy impressions on purpose.
        buys_clicks = any(word in objective or
                          word in result_type for word in
                          ("traffic", "link click",
                           "landing page"))
        if spend > 0 and clicks == 0 and buys_clicks:
            add("error", "spend_without_clicks", row, label,
                "Spent %s with zero clicks on a campaign "
                "buying clicks (%s)"
                % (fmt_money(spend),
                   (r.get("objective")
                    or r.get("result_type") or "").strip()),
                "Check the destination URL, the placement "
                "mix and click tracking before spending "
                "more.")

        # The headline waste check. Fractional results from
        # modelled attribution are real results and never
        # count as zero here.
        if opts["has_results_column"] and results == 0 \
                and spend >= min_spend and impr:
            share = (spend * 100 / total_spend
                     if total_spend > 0 else Decimal(0))
            add("error", "zero_result_spend", row, label,
                "Spent %s with zero results (%s percent of "
                "spend in this file)"
                % (fmt_money(spend), fmt_num(share)),
                "Pause it, cut the budget, or fix the "
                "audience and creative. Check result "
                "tracking first: a broken pixel makes good "
                "ads look like waste. Tune the floor with "
                "--min-spend.")

        if opts["has_results_column"] and results > 0 \
                and clicks == 0 and opts["has_clicks_column"]:
            add("warning", "results_without_clicks", row,
                label,
                "%s results with zero clicks"
                % fmt_count(results),
                "View-through attribution can do this "
                "legitimately. If the account is set to "
                "click attribution, tracking is double "
                "firing or results are imported against "
                "the wrong row.")

        if r["_cost_per_result"] is not None and results > 0 \
                and spend > 0:
            computed = spend / results
            if rate_differs(r["_cost_per_result"], computed,
                            Decimal("0.02")):
                add("warning", "cost_per_result_mismatch",
                    row, label,
                    "Cost per result says %s but spend %s "
                    "over %s results is %s"
                    % (fmt_money(r["_cost_per_result"]),
                       fmt_money(spend), fmt_count(results),
                       fmt_money(computed)),
                    "One of the columns came from a "
                    "different date range or breakdown.")

        if results > 0 and spend > 0:
            cpa = spend / results
            if opts["target_cpa"] is not None:
                threshold = opts["target_cpa"]
                basis = ("the --target-cpa of %s"
                         % fmt_money(threshold))
            else:
                group = cpas_by_type.get(result_type, [])
                group_median = median_by_type.get(result_type)
                if group_median is not None \
                        and len(group) >= 3:
                    threshold = group_median * 2
                    basis = ("twice the median cost per "
                             "result of %s for this result "
                             "type" % fmt_money(group_median))
                else:
                    threshold = None
                    basis = ""
            if threshold is not None and cpa > threshold:
                add("warning", "high_cost_per_result", row,
                    label,
                    "Cost per result %s is above %s "
                    "(threshold %s)"
                    % (fmt_money(cpa), basis,
                       fmt_money(threshold)),
                    "Tighten the audience, refresh the "
                    "creative, or move budget to the ad "
                    "sets buying results at the median. If "
                    "the value justifies it, set "
                    "--target-cpa so the check uses your "
                    "number.")

        if value > 0 and results == 0 \
                and opts["has_conversion_value_column"] \
                and opts["has_results_column"]:
            add("warning", "value_without_results", row,
                label,
                "Conversion value %s with zero results"
                % fmt_money(value),
                "Value with no result count means the two "
                "columns use different attribution "
                "settings, or value is sent without the "
                "result event.")
        if r["_roas"] is not None and spend > 0 \
                and opts["has_conversion_value_column"]:
            computed = value / spend
            if rate_differs(r["_roas"], computed,
                            Decimal("0.05")):
                add("warning", "roas_mismatch", row, label,
                    "ROAS says %s but conversion value %s "
                    "over spend %s is %s"
                    % (fmt_num(r["_roas"]), fmt_money(value),
                       fmt_money(spend), fmt_num(computed)),
                    "One of the columns came from a "
                    "different date range, breakdown or "
                    "attribution window.")

        if opts["has_status_column"] and status:
            if status in INACTIVE_STATUSES and spend > 0:
                add("warning", "paused_with_spend", row,
                    label,
                    "Delivery is %s but the row still shows "
                    "%s of spend in this period"
                    % (status, fmt_money(spend)),
                    "Either it was paused part way through "
                    "the period, or a child ad is still "
                    "spending under a paused parent. Check "
                    "the change history.")
            if "learning limited" in status and spend > 0:
                add("warning", "learning_limited", row,
                    label,
                    "Delivery is learning limited and the "
                    "row spent %s; the ad set is not "
                    "getting enough results to leave "
                    "learning" % fmt_money(spend),
                    "Consolidate ad sets, widen the "
                    "audience, raise the budget, or optimise "
                    "for a more frequent result so delivery "
                    "can stabilise.")

        # Dates against the audit date and each other.
        day = r["_date"] or r["_reporting_start"]
        if day is not None and day > opts["as_of"]:
            add("warning", "future_date", row, label,
                "Reporting date %s is after the audit date "
                "%s" % (day.isoformat(),
                        opts["as_of"].isoformat()),
                "Either the export covers a period that "
                "has not happened, or the audit date is "
                "pinned too early. Check --as-of.")
        if r["_reporting_start"] and r["_reporting_end"] \
                and r["_reporting_end"] \
                < r["_reporting_start"]:
            add("error", "date_range_inverted", row, label,
                "Reporting ends %s before it starts %s"
                % (r["_reporting_end"].isoformat(),
                   r["_reporting_start"].isoformat()),
                "The start and end columns are swapped or "
                "come from different exports.")

    # Duplicate names that differ only by case or spacing:
    # Ads Manager treats them as different objects, so
    # reporting silently splits across spellings.
    for field in ("campaign", "ad_set", "ad"):
        if not opts["has_" + field + "_column"]:
            continue
        variants = defaultdict(set)
        first_row = {}
        for r in rows:
            raw = (r.get(field) or "")
            if not raw.strip():
                continue
            key = normalize_name(raw)
            variants[key].add(raw.strip())
            first_row.setdefault(key, r)
        for key in sorted(variants):
            spellings = sorted(variants[key])
            if len(spellings) > 1:
                first = first_row[key]
                add("warning", "duplicate_name_variant",
                    first["_row"], row_label(first),
                    "%s name %r appears as %d spellings: %s. "
                    "Reporting splits across them"
                    % (field.replace("_", " "), key,
                       len(spellings),
                       ", ".join(repr(s) for s in spellings)),
                    "Rename to one spelling everywhere, or "
                    "fold case and spacing before grouping "
                    "in a spreadsheet.")

    # The same slice twice: same names, day and breakdown
    # values on two rows, which double counts in any sum.
    seen = {}
    for r in rows:
        if not any((r.get(f) or "").strip() for f in
                   ("campaign", "ad_set", "ad")):
            continue
        key = row_key(r)
        if key in seen:
            add("warning", "duplicate_row_key", r["_row"],
                row_label(r),
                "Same campaign, ad set, ad, day and "
                "breakdown as row %d; summing this file "
                "double counts the slice" % seen[key],
                "Two exports were probably pasted together, "
                "or a breakdown was applied to part of the "
                "file. Keep one copy.")
        else:
            seen[key] = r["_row"]

    if len(currencies) > 1:
        add("error", "mixed_currencies", 0, "(file)",
            "Export mixes currencies: %s. Spend totals "
            "across them are meaningless"
            % ", ".join(sorted(currencies)),
            "Export one ad account currency at a time, or "
            "convert before summing. This tool never "
            "converts money for you.")

    for field in opts.get("duplicate_columns", []):
        add("warning", "duplicate_column", 0, "(file)",
            "Two columns map to %s; only the first is read"
            % field.replace("_", " "),
            "Drop the repeated column from the export so "
            "the file says one thing once.")

    # Daily series checks, per slice: gaps and spikes. Only
    # rows with a Day value take part; an aggregated export
    # has no series to judge.
    series = defaultdict(list)
    for r in rows:
        if r["_date"] is not None:
            dims = tuple(sorted(
                (k, normalize_name(v)) for k, v in
                (r.get("_dimensions") or {}).items()))
            key = (normalize_name(r.get("campaign")),
                   normalize_name(r.get("ad_set")),
                   normalize_name(r.get("ad")), dims)
            series[key].append(r)
    for key in sorted(series, key=lambda k: str(k)):
        members = sorted(series[key],
                         key=lambda r: r["_date"])
        days = sorted({r["_date"] for r in members})
        if len(days) >= 3:
            missing = []
            cursor = days[0]
            while cursor <= days[-1]:
                if cursor not in days:
                    missing.append(cursor)
                cursor += timedelta(days=1)
            if missing:
                first = members[0]
                add("warning", "reporting_gap", first["_row"],
                    row_label(first),
                    "Daily series from %s to %s is missing "
                    "%d day(s), first %s"
                    % (days[0].isoformat(),
                       days[-1].isoformat(), len(missing),
                       missing[0].isoformat()),
                    "A paused day legitimately has no row. "
                    "If the ad ran, the export dropped days "
                    "and period totals understate spend.")
        if len(members) >= 5:
            daily = [r["_spend_z"] for r in members]
            med = median(daily)
            if med and med > 0:
                for r in members:
                    if r["_spend_z"] >= min_spend and \
                            r["_spend_z"] >= \
                            med * opts["spike_multiplier"]:
                        add("warning", "spend_spike",
                            r["_row"], row_label(r),
                            "Spend %s on %s is %s times the "
                            "daily median of %s for this "
                            "slice"
                            % (fmt_money(r["_spend_z"]),
                               r["_date"].isoformat(),
                               fmt_num(r["_spend_z"] / med),
                               fmt_money(med)),
                            "Check for a budget change, a "
                            "duplicated export day, or a "
                            "runaway ad set before trusting "
                            "the period total. Tune with "
                            "--spike-multiplier.")

    return findings


def zero_result_rows(rows):
    return sorted(
        [r for r in rows if r["_results_z"] == 0
         and r["_spend_z"] > 0],
        key=lambda r: (-r["_spend_z"],
                       row_label(r).lower()))


def summarize(rows, findings, opts=None):
    opts = dict(opts or {})
    opts.setdefault("min_spend", Decimal("50"))
    opts.setdefault("as_of", date.today())
    for field in FIELD_HEADERS:
        opts.setdefault("has_" + field + "_column", True)
    errors = [f for f in findings if f.severity == "error"]
    warnings = [f for f in findings
                if f.severity == "warning"]
    denom = max(len(rows), 1)
    health = max(0, 100 - (100 * len(errors)
                           + 20 * len(warnings)) // denom)

    def total(field):
        return sum((r["_" + field + "_z"] for r in rows),
                   Decimal(0))

    total_spend = total("spend")
    total_impr = total("impressions")
    total_clicks = total("clicks")
    total_link = total("link_clicks")
    total_results = total("results")
    total_value = total("conversion_value")
    wasted_rows = zero_result_rows(rows) \
        if opts["has_results_column"] else []
    wasted = sum((r["_spend_z"] for r in wasted_rows),
                 Decimal(0))
    cpas = [r["_spend_z"] / r["_results_z"] for r in rows
            if r["_results_z"] > 0 and r["_spend_z"] > 0]
    median_cpa = median(cpas)

    top_wasted = []
    running = Decimal(0)
    for r in wasted_rows[:10]:
        running += r["_spend_z"]
        top_wasted.append({
            "label": row_label(r),
            "campaign": (r.get("campaign") or "").strip(),
            "ad_set": (r.get("ad_set") or "").strip(),
            "ad": (r.get("ad") or "").strip(),
            "spend": fmt_money(r["_spend_z"]),
            "impressions": fmt_count(r["_impressions_z"]),
            "clicks": fmt_count(r["_clicks_z"]),
            "running_total": fmt_money(running),
            "share_of_spend_percent": fmt_num(
                r["_spend_z"] * 100 / total_spend)
            if total_spend > 0 else "0.00",
            "running_share_percent": fmt_num(
                running * 100 / total_spend)
            if total_spend > 0 else "0.00",
        })

    per_campaign = []
    if opts["has_campaign_column"]:
        by_campaign = defaultdict(list)
        for r in rows:
            name = (r.get("campaign") or "").strip()
            if name:
                by_campaign[name].append(r)
        for name in sorted(by_campaign):
            members = by_campaign[name]
            c_spend = sum((m["_spend_z"] for m in members),
                          Decimal(0))
            c_waste = sum(
                (m["_spend_z"] for m in members
                 if m["_results_z"] == 0
                 and m["_spend_z"] > 0), Decimal(0))
            c_results = sum((m["_results_z"]
                             for m in members), Decimal(0))
            per_campaign.append({
                "campaign": name, "rows": len(members),
                "spend": fmt_money(c_spend),
                "results": fmt_count(c_results),
                "zero_result_spend": fmt_money(c_waste),
                "waste_share_percent": fmt_num(
                    c_waste * 100 / c_spend)
                if c_spend > 0 else "0.00",
            })

    segments = {}
    dimension_names = sorted({
        name for r in rows
        for name in (r.get("_dimensions") or {})})
    for name in dimension_names:
        by_value = defaultdict(list)
        for r in rows:
            value = (r.get("_dimensions") or {}).get(name, "")
            if value.strip():
                by_value[value.strip()].append(r)
        if not by_value:
            continue
        segments[name] = []
        for value in sorted(by_value):
            members = by_value[value]
            s_spend = sum((m["_spend_z"] for m in members),
                          Decimal(0))
            s_results = sum((m["_results_z"]
                             for m in members), Decimal(0))
            segments[name].append({
                "value": value, "rows": len(members),
                "spend": fmt_money(s_spend),
                "results": fmt_count(s_results),
            })

    currencies = set()
    if opts.get("header_currency"):
        currencies.add(opts["header_currency"])
    for r in rows:
        raw = (r.get("currency") or "").strip().upper()
        if raw:
            currencies.add(raw)
        if r.get("_spend_currency"):
            currencies.add(r["_spend_currency"])
    days = [r["_date"] for r in rows if r.get("_date")]
    by_code = Counter(f.code for f in findings)
    return {
        "rows": len(rows),
        "errors": len(errors), "warnings": len(warnings),
        "health_score": health,
        "as_of": opts["as_of"].isoformat(),
        "preamble_rows_skipped": opts.get("preamble_rows", 0),
        "total_rows_skipped": opts.get("total_rows", 0),
        "currencies": sorted(currencies),
        "date_from": min(days).isoformat() if days else None,
        "date_to": max(days).isoformat() if days else None,
        "total_spend": fmt_money(total_spend),
        "impressions": fmt_count(total_impr),
        "clicks": fmt_count(total_clicks),
        "link_clicks": fmt_count(total_link),
        "results": fmt_count(total_results),
        "conversion_value": fmt_money(total_value),
        "ctr_percent": fmt_num(total_clicks * 100
                               / total_impr)
        if total_impr > 0 and opts["has_clicks_column"]
        else None,
        "link_ctr_percent": fmt_num(total_link * 100
                                    / total_impr)
        if total_impr > 0 and opts["has_link_clicks_column"]
        else None,
        "cpc": fmt_money(total_spend / total_clicks)
        if total_clicks > 0 else None,
        "cpm": fmt_money(total_spend * 1000 / total_impr)
        if total_impr > 0 else None,
        "cost_per_result": fmt_money(
            total_spend / total_results)
        if total_results > 0 else None,
        "median_row_cost_per_result": fmt_money(median_cpa)
        if median_cpa is not None else None,
        "roas": fmt_num(total_value / total_spend)
        if total_spend > 0
        and opts["has_conversion_value_column"] else None,
        "zero_result_rows": len(wasted_rows),
        "zero_result_spend": fmt_money(wasted),
        "waste_share_percent": fmt_num(
            wasted * 100 / total_spend)
        if total_spend > 0 else "0.00",
        "top_wasted_rows": top_wasted,
        "per_campaign": per_campaign,
        "segments": segments,
        "skipped_checks": skipped_checks(opts),
        "findings_by_code": dict(by_code.most_common()),
    }


def render_text(summary, findings, opts):
    lines = []
    lines.append("meta-ads-spend-doctor %s" % VERSION)
    lines.append("Rows: %d" % summary["rows"])
    lines.append("Health score: %d/100"
                 % summary["health_score"])
    lines.append("Errors: %d  Warnings: %d"
                 % (summary["errors"], summary["warnings"]))
    lines.append("Audit date: %s" % summary["as_of"])
    if summary["currencies"]:
        lines.append("Currencies: %s"
                     % ", ".join(summary["currencies"]))
    if summary["date_from"]:
        lines.append("Days in file: %s to %s"
                     % (summary["date_from"],
                        summary["date_to"]))
    if summary["preamble_rows_skipped"] or \
            summary["total_rows_skipped"]:
        lines.append("Skipped: %d preamble row(s) above the "
                     "header, %d total row(s)"
                     % (summary["preamble_rows_skipped"],
                        summary["total_rows_skipped"]))
    if summary["skipped_checks"]:
        lines.append("Skipped checks (column not in this "
                     "export):")
        for item in summary["skipped_checks"]:
            lines.append("  %s" % item)
    lines.append("")
    lines.append("Spend: %s  Impressions: %s  Clicks: %s  "
                 "Link clicks: %s  Results: %s  "
                 "Conversion value: %s"
                 % (summary["total_spend"],
                    summary["impressions"],
                    summary["clicks"],
                    summary["link_clicks"],
                    summary["results"],
                    summary["conversion_value"]))
    rates = []
    if summary["ctr_percent"] is not None:
        rates.append("CTR %s percent"
                     % summary["ctr_percent"])
    if summary["link_ctr_percent"] is not None:
        rates.append("Link CTR %s percent"
                     % summary["link_ctr_percent"])
    if summary["cpc"] is not None:
        rates.append("CPC %s" % summary["cpc"])
    if summary["cpm"] is not None:
        rates.append("CPM %s" % summary["cpm"])
    if summary["cost_per_result"] is not None:
        rates.append("Cost per result %s"
                     % summary["cost_per_result"])
    if summary["median_row_cost_per_result"] is not None:
        rates.append("Median row cost per result %s"
                     % summary["median_row_cost_per_result"])
    if summary["roas"] is not None:
        rates.append("ROAS %s" % summary["roas"])
    if rates:
        lines.append("  ".join(rates))
    lines.append("Zero-result spend: %s across %d row(s), "
                 "%s percent of spend"
                 % (summary["zero_result_spend"],
                    summary["zero_result_rows"],
                    summary["waste_share_percent"]))
    if summary["top_wasted_rows"]:
        lines.append("")
        lines.append("Top zero-result rows by wasted spend:")
        for w in summary["top_wasted_rows"]:
            lines.append(
                "  %s spend %s impressions %s clicks %s "
                "running %s (%s percent of spend)"
                % (w["label"], w["spend"], w["impressions"],
                   w["clicks"], w["running_total"],
                   w["running_share_percent"]))
    if summary["per_campaign"]:
        lines.append("")
        lines.append("Per campaign:")
        for c in summary["per_campaign"]:
            lines.append(
                "  %s rows %d spend %s results %s "
                "zero-result %s (%s percent)"
                % (c["campaign"], c["rows"], c["spend"],
                   c["results"], c["zero_result_spend"],
                   c["waste_share_percent"]))
    for field, entries in summary["segments"].items():
        lines.append("")
        lines.append("Per %s:" % field.replace("_", " "))
        for s in entries:
            lines.append("  %s rows %d spend %s results %s"
                         % (s["value"], s["rows"],
                            s["spend"], s["results"]))
    if findings:
        lines.append("")
        lines.append("Top fixes:")
        for code, count in list(
                summary["findings_by_code"].items())[:5]:
            lines.append("  %s x%d" % (code, count))
        lines.append("")
        lines.append("Findings:")
        grouped = defaultdict(list)
        for f in findings:
            grouped[(f.severity, f.code)].append(f)
        for (sev, code), group in sorted(
                grouped.items(),
                key=lambda kv: (0 if kv[0][0] == "error"
                                else 1, -len(kv[1]),
                                kv[0][1])):
            lines.append("[%s] %s x%d" % (sev.upper(), code,
                                           len(group)))
            shown = group if opts["verbose"] \
                else group[:opts["max_examples"]]
            for f in shown:
                where = "row %d" % f.row if f.row else "file"
                lines.append("  %s %s: %s"
                             % (where, f.label, f.message))
                lines.append("    fix: %s" % f.fix)
            if len(group) > len(shown):
                lines.append("  ... and %d more (use "
                             "--verbose)"
                             % (len(group) - len(shown)))
    else:
        lines.append("")
        lines.append("No findings. This export is spending "
                     "clean.")
    return "\n".join(lines) + "\n"


def render_csv(findings):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["severity", "code", "row", "label",
                     "message", "fix"])
    for f in findings:
        writer.writerow([f.severity, f.code, f.row, f.label,
                         f.message, f.fix])
    return buf.getvalue()


def render_waste_csv(rows):
    """Ranked zero-result spend list for a fixing sheet."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["rank", "campaign", "ad_set", "ad",
                     "spend", "impressions", "clicks",
                     "running_total"])
    running = Decimal(0)
    for rank, r in enumerate(zero_result_rows(rows), start=1):
        running += r["_spend_z"]
        writer.writerow([
            rank, (r.get("campaign") or "").strip(),
            (r.get("ad_set") or "").strip(),
            (r.get("ad") or "").strip(),
            fmt_money(r["_spend_z"]),
            fmt_count(r["_impressions_z"]),
            fmt_count(r["_clicks_z"]),
            fmt_money(running)])
    return buf.getvalue()


def load_rows(path):
    if path == "-":
        raw_text = sys.stdin.read()
    else:
        try:
            with open(path, newline="",
                      encoding="utf-8-sig") as fh:
                raw_text = fh.read()
        except OSError as exc:
            raise UsageError("cannot read %s: %s"
                             % (path, exc.strerror or exc))
        except UnicodeDecodeError as exc:
            raise UsageError("cannot decode %s as UTF-8: %s"
                             % (path, exc))
    all_rows = list(csv.reader(io.StringIO(raw_text)))
    if not any(any(c.strip() for c in cells)
               for cells in all_rows):
        raise UsageError("file is empty")

    # Find the real header: a title row pasted above the
    # export must not be read as data. The header is the
    # first row carrying the required metric columns.
    header_idx = None
    col_for = {}
    dim_for = {}
    header_currency = None
    duplicate_columns = []
    for idx, cells in enumerate(all_rows[:25]):
        candidate = {}
        dims = {}
        currency = None
        duplicates = []
        for col, cell in enumerate(cells):
            spelling, cell_currency = normalize_header(cell)
            if cell_currency:
                currency = cell_currency
            matched = None
            for field, spellings in FIELD_HEADERS.items():
                if spelling in spellings:
                    matched = field
                    break
            if matched is not None:
                if matched in candidate:
                    duplicates.append(matched)
                else:
                    candidate[matched] = col
                continue
            for name, spellings in BREAKDOWN_HEADERS.items():
                if spelling in spellings:
                    if name not in dims:
                        dims[name] = col
                    break
        if all(f in candidate for f in REQUIRED_FIELDS):
            header_idx = idx
            col_for = candidate
            dim_for = dims
            header_currency = currency
            duplicate_columns = duplicates
            break
    if header_idx is None:
        raise UsageError(
            "missing required column(s): %s. This does not "
            "look like a Meta Ads Manager performance "
            "export." % ", ".join(REQUIRED_FIELDS))
    header = [c.strip() for c in all_rows[header_idx]]
    preamble = sum(1 for cells in all_rows[:header_idx]
                   if any(c.strip() for c in cells))

    rows = []
    total_rows = 0
    for idx, cells in enumerate(
            all_rows[header_idx + 1:], start=header_idx + 2):
        if not any(c.strip() for c in cells):
            continue
        record = {"_row": idx,
                  "_extra_cells": max(0,
                                      len(cells)
                                      - len(header)),
                  "_dimensions": {}}
        for field, col in col_for.items():
            record[field] = (cells[col]
                             if col < len(cells) else "")
        for name, col in dim_for.items():
            record["_dimensions"][name] = (
                cells[col] if col < len(cells) else "")
        label_values = [record.get(f, "") for f in
                        ("campaign", "ad_set", "ad")]
        if any(TOTAL_RE.match((v or "").strip())
               for v in label_values):
            total_rows += 1
            continue
        rows.append(record)
    meta = {"preamble_rows": preamble,
            "total_rows": total_rows,
            "header_currency": header_currency,
            "duplicate_columns": duplicate_columns}
    return rows, header, col_for, meta


def parse_as_of(text):
    value, err = parse_date(text)
    if err or value is None:
        raise argparse.ArgumentTypeError(
            "not a date: %r (use YYYY-MM-DD)" % text)
    return value


def build_parser():
    p = argparse.ArgumentParser(
        prog="meta-ads-spend-doctor",
        description="Audit a Meta Ads Manager campaign, ad "
                    "set or ad CSV export offline: "
                    "zero-result spend ranked by waste, "
                    "cost per result outliers, CTR, CPC, "
                    "CPM, frequency and ROAS arithmetic "
                    "breaks, frequency fatigue, learning "
                    "limited and paused rows still spending, "
                    "duplicate name spellings, mixed "
                    "currencies, date gaps and spend spikes.")
    p.add_argument("csv_file",
                   help="Meta Ads Manager CSV export path, "
                        "or - for stdin")
    p.add_argument("--format", choices=["text", "json",
                                         "csv"],
                   default="text")
    p.add_argument("--json", action="store_true",
                   help="shortcut for --format json")
    p.add_argument("--check", action="store_true",
                   help="CI gate: exit 1 when any error is "
                        "found")
    p.add_argument("--strict", action="store_true",
                   help="exit 1 on warnings as well as "
                        "errors")
    p.add_argument("--fail-on", choices=["error", "warning",
                                         "never"],
                   default="error")
    p.add_argument("--as-of", type=parse_as_of,
                   default=date.today(), metavar="YYYY-MM-DD",
                   help="judge future reporting dates as of "
                        "this date (default today)")
    p.add_argument("--min-spend", type=Decimal,
                   default=Decimal("50"), metavar="SPEND",
                   help="spend floor for the zero-result "
                        "error and the spend spike check "
                        "(default 50)")
    p.add_argument("--target-cpa", type=Decimal,
                   default=None, metavar="COST",
                   help="flag rows whose cost per result is "
                        "above this. Default: twice the "
                        "median row cost per result for the "
                        "same result type")
    p.add_argument("--fatigue-frequency", type=Decimal,
                   default=Decimal("3"), metavar="FREQ",
                   help="warn when frequency is above this "
                        "and the row still spends "
                        "(default 3)")
    p.add_argument("--tolerance", type=Decimal,
                   default=Decimal("5"), metavar="PERCENT",
                   help="percent allowance when checking "
                        "exported CTR, CPC, CPM, frequency, "
                        "cost per result and ROAS against "
                        "the raw columns (default 5)")
    p.add_argument("--spike-multiplier", type=Decimal,
                   default=Decimal("3"), metavar="MULTIPLE",
                   help="warn when one day spends at least "
                        "this many times the daily median "
                        "for the same slice (default 3)")
    p.add_argument("--waste-out", metavar="FILE",
                   help="write the ranked zero-result spend "
                        "list to this CSV file")
    p.add_argument("--verbose", action="store_true",
                   help="show every finding, not just "
                        "examples")
    p.add_argument("--max-examples", type=int, default=3)
    p.add_argument("--out", help="write the report to "
                                 "this file")
    p.add_argument("--version", action="version",
                   version="meta-ads-spend-doctor " + VERSION)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    fmt = "json" if args.json else args.format
    try:
        rows, header, col_for, meta = load_rows(args.csv_file)
    except UsageError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    opts = {
        "verbose": args.verbose,
        "max_examples": max(args.max_examples, 0),
        "min_spend": args.min_spend,
        "target_cpa": args.target_cpa,
        "fatigue_frequency": args.fatigue_frequency,
        "tolerance": args.tolerance,
        "spike_multiplier": args.spike_multiplier,
        "as_of": args.as_of,
        "preamble_rows": meta["preamble_rows"],
        "total_rows": meta["total_rows"],
        "header_currency": meta["header_currency"],
        "duplicate_columns": meta["duplicate_columns"],
    }
    for field in FIELD_HEADERS:
        opts["has_" + field + "_column"] = field in col_for
    findings = audit(rows, opts)
    summary = summarize(rows, findings, opts)
    if args.waste_out:
        try:
            with open(args.waste_out, "w", newline="",
                      encoding="utf-8") as fh:
                fh.write(render_waste_csv(rows))
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.waste_out, exc.strerror or exc),
                  file=sys.stderr)
            return 2
    if fmt == "json":
        report = json.dumps(
            {"tool": "meta-ads-spend-doctor",
             "version": VERSION, "summary": summary,
             "findings": [f.as_dict() for f in findings]},
            indent=2) + "\n"
    elif fmt == "csv":
        report = render_csv(findings)
    else:
        report = render_text(summary, findings, opts)
    if args.out:
        try:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(report)
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.out, exc.strerror or exc),
                  file=sys.stderr)
            return 2
    else:
        sys.stdout.write(report)
    fail_on = args.fail_on
    if args.strict:
        fail_on = "warning"
    elif args.check:
        fail_on = "error"
    if fail_on == "never":
        return 0
    if summary["errors"]:
        return 1
    if fail_on == "warning" and summary["warnings"]:
        return 1
    return 0


def main_entry():
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
