import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from decimal import Decimal
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import meta_ads_spend_doctor as doctor

AS_OF = date(2026, 12, 27)


def make_row(**overrides):
    row = {
        "_row": 2, "_extra_cells": 0, "_dimensions": {},
        "campaign": "Shoes Sale", "ad_set": "Broad",
        "ad": "Video A", "status": "Active",
        "objective": "Sales", "date": "2026-12-20",
        "reporting_start": "", "reporting_end": "",
        "impressions": "10000", "reach": "5000",
        "frequency": "2.00", "clicks": "500",
        "link_clicks": "400", "ctr": "5.00",
        "link_ctr": "4.00", "cpc": "2.00",
        "link_cpc": "2.50", "cpm": "100.00",
        "spend": "1000.00", "result_type": "Purchases",
        "results": "50", "cost_per_result": "20.00",
        "conversion_value": "4000.00", "roas": "4.00",
        "currency": "USD",
    }
    row.update(overrides)
    return row


def make_rows(*specs):
    rows = []
    for index, spec in enumerate(specs):
        spec = dict(spec)
        spec.setdefault("ad", "Ad %d" % index)
        spec.setdefault("_row", index + 2)
        rows.append(make_row(**spec))
    return rows


def audit(rows, **opts):
    opts.setdefault("as_of", AS_OF)
    return doctor.audit(rows, opts)


def codes(rows, **opts):
    return [f.code for f in audit(rows, **opts)]


def summary(rows, **opts):
    opts.setdefault("as_of", AS_OF)
    findings = doctor.audit(rows, opts)
    return doctor.summarize(rows, findings, opts), findings


class TestParseNumber(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(doctor.parse_number("1234.50"),
                         (Decimal("1234.50"), False, None))

    def test_thousands_separator(self):
        self.assertEqual(doctor.parse_number("1,234.50")[0],
                         Decimal("1234.50"))

    def test_dollar_symbol(self):
        value, err, currency = doctor.parse_number("$1,234.50")
        self.assertEqual((value, err, currency),
                         (Decimal("1234.50"), False, "USD"))

    def test_euro_symbol(self):
        self.assertEqual(doctor.parse_number("€50")[2], "EUR")

    def test_pound_symbol(self):
        self.assertEqual(doctor.parse_number("£50")[2], "GBP")

    def test_currency_code_prefix(self):
        value, err, currency = doctor.parse_number("PKR 5000")
        self.assertEqual((value, currency),
                         (Decimal("5000"), "PKR"))

    def test_currency_code_suffix(self):
        self.assertEqual(doctor.parse_number("5000 AED")[2],
                         "AED")

    def test_blank_is_none(self):
        self.assertEqual(doctor.parse_number(""),
                         (None, False, None))

    def test_dash_is_none(self):
        self.assertEqual(doctor.parse_number("-")[0], None)

    def test_double_dash_is_none(self):
        self.assertEqual(doctor.parse_number("--")[0], None)

    def test_accounting_negative(self):
        self.assertEqual(doctor.parse_number("(50.00)")[0],
                         Decimal("-50.00"))

    def test_text_is_error(self):
        self.assertEqual(doctor.parse_number("many"),
                         (None, True, None))

    def test_percent_sign_stripped(self):
        self.assertEqual(doctor.parse_number("5.00%")[0],
                         Decimal("5.00"))

    def test_zero(self):
        self.assertEqual(doctor.parse_number("0")[0],
                         Decimal("0"))

    def test_fractional_results(self):
        self.assertEqual(doctor.parse_number("12.5")[0],
                         Decimal("12.5"))


class TestParsePercentAndRoas(unittest.TestCase):
    def test_percent_with_sign(self):
        self.assertEqual(doctor.parse_percent("5.00%"),
                         (Decimal("5.00"), False))

    def test_percent_bare(self):
        self.assertEqual(doctor.parse_percent("5"),
                         (Decimal("5"), False))

    def test_percent_below_one_not_scaled(self):
        # Ads Manager writes a 0.5 percent link CTR as 0.50.
        self.assertEqual(doctor.parse_percent("0.50"),
                         (Decimal("0.50"), False))

    def test_percent_blank(self):
        self.assertEqual(doctor.parse_percent(""),
                         (None, False))

    def test_percent_text_error(self):
        self.assertEqual(doctor.parse_percent("high"),
                         (None, True))

    def test_roas_ratio(self):
        self.assertEqual(doctor.parse_roas("3.50"),
                         (Decimal("3.50"), False))

    def test_roas_percent_sign(self):
        self.assertEqual(doctor.parse_roas("350%"),
                         (Decimal("3.50"), False))

    def test_roas_blank(self):
        self.assertEqual(doctor.parse_roas("--"), (None, False))


class TestParseDate(unittest.TestCase):
    def test_iso(self):
        self.assertEqual(doctor.parse_date("2026-12-20"),
                         (date(2026, 12, 20), False))

    def test_iso_datetime(self):
        self.assertEqual(
            doctor.parse_date("2026-12-20T10:30:00")[0],
            date(2026, 12, 20))

    def test_iso_space_datetime(self):
        self.assertEqual(
            doctor.parse_date("2026-12-20 10:30")[0],
            date(2026, 12, 20))

    def test_month_name(self):
        self.assertEqual(doctor.parse_date("Dec 20, 2026")[0],
                         date(2026, 12, 20))

    def test_day_month_name(self):
        self.assertEqual(doctor.parse_date("20 Dec 2026")[0],
                         date(2026, 12, 20))

    def test_slash_month_first(self):
        self.assertEqual(doctor.parse_date("12/20/2026")[0],
                         date(2026, 12, 20))

    def test_slash_day_first_when_forced(self):
        self.assertEqual(doctor.parse_date("20/12/2026")[0],
                         date(2026, 12, 20))

    def test_blank(self):
        self.assertEqual(doctor.parse_date(""), (None, False))

    def test_garbage_error(self):
        self.assertEqual(doctor.parse_date("soon"),
                         (None, True))

    def test_impossible_date_error(self):
        self.assertEqual(doctor.parse_date("2026-02-30"),
                         (None, True))


class TestNormalizeHeader(unittest.TestCase):
    def test_amount_spent_currency(self):
        self.assertEqual(
            doctor.normalize_header("Amount spent (USD)"),
            ("amount spent", "USD"))

    def test_ctr_all_kept(self):
        self.assertEqual(doctor.normalize_header("CTR (all)"),
                         ("ctr all", None))

    def test_link_ctr_kept(self):
        self.assertEqual(
            doctor.normalize_header(
                "CTR (link click-through rate)")[0],
            "ctr link click through rate")

    def test_cpm_full(self):
        self.assertEqual(
            doctor.normalize_header(
                "CPM (cost per 1,000 impressions)")[0],
            "cpm cost per 1000 impressions")

    def test_snake_case(self):
        self.assertEqual(
            doctor.normalize_header("ad_set_name")[0],
            "ad set name")

    def test_case_folded(self):
        self.assertEqual(
            doctor.normalize_header("Campaign Name")[0],
            "campaign name")

    def test_non_currency_parenthetical_kept(self):
        spelling, currency = doctor.normalize_header(
            "Results (estimated)")
        self.assertEqual(spelling, "results estimated")
        self.assertIsNone(currency)

    def test_blank_header(self):
        self.assertEqual(doctor.normalize_header(""),
                         ("", None))


class TestCleanRow(unittest.TestCase):
    def test_default_row_is_clean(self):
        self.assertEqual(codes([make_row()]), [])

    def test_health_100(self):
        result, findings = summary([make_row()])
        self.assertEqual(result["health_score"], 100)
        self.assertEqual(findings, [])

    def test_fractional_results_not_zero(self):
        row = make_row(results="0.5", spend="10.00",
                       cost_per_result="20.00",
                       conversion_value="40.00", roas="4.00",
                       cpc="0.02", link_cpc="0.03", cpm="1.00")
        self.assertNotIn("zero_result_spend", codes([row]))


class TestIntegrityChecks(unittest.TestCase):
    def test_bad_row_extra_cells(self):
        self.assertIn("bad_row",
                      codes([make_row(_extra_cells=2)]))

    def test_invalid_number(self):
        self.assertIn("invalid_number",
                      codes([make_row(impressions="many",
                                      ctr="", link_ctr="",
                                      cpm="", frequency="")]))

    def test_invalid_date(self):
        self.assertIn("invalid_date",
                      codes([make_row(date="soon")]))

    def test_missing_spend_warning(self):
        row = make_row(spend="", cpc="", link_cpc="",
                       cpm="", cost_per_result="", roas="")
        self.assertIn("missing_spend", codes([row]))

    def test_negative_spend(self):
        row = make_row(spend="-50.00", cpc="-0.10",
                       link_cpc="-0.13", cpm="-5.00",
                       cost_per_result="-1.00", roas="-80.00")
        self.assertIn("negative_value", codes([row]))

    def test_negative_impressions(self):
        self.assertIn("negative_value",
                      codes([make_row(impressions="-5")]))

    def test_missing_label(self):
        row = make_row(campaign="", ad_set="", ad="")
        self.assertIn("missing_label", codes([row]))

    def test_spend_without_impressions(self):
        row = make_row(impressions="0", reach="0",
                       frequency="", clicks="0",
                       link_clicks="0", ctr="", link_ctr="",
                       cpc="", link_cpc="", cpm="",
                       spend="75.00", results="0",
                       cost_per_result="",
                       conversion_value="0", roas="0")
        self.assertIn("spend_without_impressions",
                      codes([row]))

    def test_clicks_without_impressions(self):
        row = make_row(impressions="0", reach="0",
                       frequency="", ctr="", link_ctr="",
                       cpm="")
        self.assertIn("clicks_without_impressions",
                      codes([row]))

    def test_clicks_exceed_impressions(self):
        row = make_row(impressions="100", reach="80",
                       frequency="1.25", clicks="150",
                       link_clicks="100", ctr="150",
                       link_ctr="100", cpc="6.67",
                       link_cpc="10.00", cpm="10000.00")
        self.assertIn("clicks_exceed_impressions",
                      codes([row]))

    def test_link_clicks_exceed_clicks(self):
        row = make_row(link_clicks="600", link_ctr="6.00",
                       link_cpc="1.67")
        self.assertIn("link_clicks_exceed_clicks",
                      codes([row]))

    def test_reach_exceeds_impressions(self):
        row = make_row(impressions="1000", reach="2000",
                       frequency="0.50", clicks="50",
                       link_clicks="40", cpc="20.00",
                       link_cpc="25.00", cpm="1000.00")
        self.assertIn("reach_exceeds_impressions",
                      codes([row]))

    def test_impressions_without_reach(self):
        row = make_row(reach="0", frequency="")
        self.assertIn("impressions_without_reach",
                      codes([row]))

    def test_ctr_over_100(self):
        self.assertIn("ctr_over_100",
                      codes([make_row(ctr="150")]))

    def test_link_ctr_over_100(self):
        self.assertIn("link_ctr_over_100",
                      codes([make_row(link_ctr="150")]))

    def test_ctr_mismatch(self):
        self.assertIn("ctr_mismatch",
                      codes([make_row(ctr="9.00")]))

    def test_ctr_within_rounding_ok(self):
        self.assertNotIn("ctr_mismatch",
                         codes([make_row(ctr="5.04")]))

    def test_link_ctr_mismatch(self):
        self.assertIn("link_ctr_mismatch",
                      codes([make_row(link_ctr="9.00")]))

    def test_cpc_mismatch(self):
        self.assertIn("cpc_mismatch",
                      codes([make_row(cpc="5.00")]))

    def test_link_cpc_mismatch(self):
        self.assertIn("link_cpc_mismatch",
                      codes([make_row(link_cpc="9.00")]))

    def test_cpm_mismatch(self):
        self.assertIn("cpm_mismatch",
                      codes([make_row(cpm="999.00")]))

    def test_frequency_mismatch(self):
        self.assertIn("frequency_mismatch",
                      codes([make_row(frequency="2.90")]))

    def test_frequency_below_one(self):
        row = make_row(impressions="1000", reach="2000",
                       frequency="0.50", clicks="50",
                       link_clicks="40", cpc="20.00",
                       link_cpc="25.00", cpm="1000.00")
        self.assertIn("frequency_below_one", codes([row]))

    def test_tolerance_flag_widens_allowance(self):
        row = make_row(cpc="2.20")
        self.assertIn("cpc_mismatch", codes([row]))
        self.assertNotIn(
            "cpc_mismatch",
            codes([make_row(cpc="2.20")],
                  tolerance=Decimal("20")))

    def test_cost_per_result_mismatch(self):
        self.assertIn("cost_per_result_mismatch",
                      codes([make_row(cost_per_result="99")]))

    def test_roas_mismatch(self):
        self.assertIn("roas_mismatch",
                      codes([make_row(roas="9.00")]))

    def test_value_without_results(self):
        row = make_row(results="0", cost_per_result="",
                       spend="40.00", cpc="0.08",
                       link_cpc="0.10", cpm="4.00",
                       conversion_value="800.00",
                       roas="20.00")
        self.assertIn("value_without_results", codes([row]))

    def test_results_without_clicks_warning(self):
        row = make_row(clicks="0", link_clicks="0",
                       ctr="0", link_ctr="0", cpc="",
                       link_cpc="")
        self.assertIn("results_without_clicks", codes([row]))


class TestWasteAndCpa(unittest.TestCase):
    def zero_row(self, **overrides):
        base = dict(results="0", cost_per_result="",
                    conversion_value="0", roas="0")
        base.update(overrides)
        return make_row(**base)

    def test_zero_result_spend_error(self):
        self.assertIn("zero_result_spend",
                      codes([self.zero_row()]))

    def test_zero_result_below_min_spend_ok(self):
        row = self.zero_row(spend="40.00", cpc="0.08",
                            link_cpc="0.10", cpm="4.00")
        self.assertNotIn("zero_result_spend", codes([row]))

    def test_min_spend_flag(self):
        row = self.zero_row(spend="40.00", cpc="0.08",
                            link_cpc="0.10", cpm="4.00")
        self.assertIn("zero_result_spend",
                      codes([row], min_spend=Decimal("10")))

    def test_zero_result_needs_impressions(self):
        row = self.zero_row(impressions="0", reach="0",
                            frequency="", clicks="0",
                            link_clicks="0", ctr="",
                            link_ctr="", cpc="", link_cpc="",
                            cpm="", spend="75.00")
        found = codes([row])
        self.assertIn("spend_without_impressions", found)
        self.assertNotIn("zero_result_spend", found)

    def test_high_cpa_vs_median(self):
        rows = make_rows(
            {}, {}, {},
            dict(spend="3000.00", cpc="6.00",
                 link_cpc="7.50", cpm="300.00",
                 cost_per_result="60.00",
                 conversion_value="6000.00", roas="2.00"))
        self.assertIn("high_cost_per_result", codes(rows))

    def test_high_cpa_needs_three_rows(self):
        rows = make_rows(
            dict(spend="3000.00", cpc="6.00",
                 link_cpc="7.50", cpm="300.00",
                 cost_per_result="60.00",
                 conversion_value="6000.00", roas="2.00"))
        self.assertNotIn("high_cost_per_result", codes(rows))

    def test_target_cpa_flag(self):
        self.assertIn("high_cost_per_result",
                      codes([make_row()],
                            target_cpa=Decimal("10")))

    def test_target_cpa_not_exceeded(self):
        self.assertNotIn("high_cost_per_result",
                         codes([make_row()],
                               target_cpa=Decimal("25")))

    def test_cpa_median_split_by_result_type(self):
        cheap = dict(result_type="Link clicks",
                     results="500", cost_per_result="2.00",
                     conversion_value="", roas="")
        rows = make_rows(cheap, dict(cheap), dict(cheap),
                         {}, {}, {})
        self.assertNotIn("high_cost_per_result", codes(rows))

    def test_waste_ranked_with_running_total(self):
        rows = make_rows(
            dict(results="0", cost_per_result="",
                 conversion_value="0", roas="0",
                 spend="300.00", cpc="0.60",
                 link_cpc="0.75", cpm="30.00"),
            dict(results="0", cost_per_result="",
                 conversion_value="0", roas="0",
                 spend="900.00", cpc="1.80",
                 link_cpc="2.25", cpm="90.00"),
            {})
        result, _ = summary(rows)
        top = result["top_wasted_rows"]
        self.assertEqual([w["spend"] for w in top],
                         ["900.00", "300.00"])
        self.assertEqual(top[1]["running_total"], "1200.00")
        self.assertEqual(result["zero_result_spend"],
                         "1200.00")

    def test_spend_without_clicks_traffic(self):
        row = make_row(objective="Traffic", clicks="0",
                       link_clicks="0", ctr="0",
                       link_ctr="0", cpc="", link_cpc="",
                       results="0", cost_per_result="",
                       conversion_value="0", roas="0")
        self.assertIn("spend_without_clicks", codes([row]))

    def test_spend_without_clicks_awareness_ok(self):
        row = make_row(objective="Awareness", clicks="0",
                       link_clicks="0", ctr="0",
                       link_ctr="0", cpc="", link_cpc="",
                       result_type="Video views",
                       results="8000",
                       cost_per_result="0.13",
                       conversion_value="", roas="")
        self.assertNotIn("spend_without_clicks", codes([row]))


class TestStatusNamesCurrencyDates(unittest.TestCase):
    def test_frequency_fatigue(self):
        row = make_row(impressions="18000", reach="3000",
                       frequency="6.00", clicks="540",
                       link_clicks="360", ctr="3.00",
                       link_ctr="2.00", cpc="1.85",
                       link_cpc="2.78", cpm="55.56",
                       spend="1000.00")
        self.assertIn("frequency_fatigue", codes([row]))

    def test_fatigue_threshold_flag(self):
        row = make_row(frequency="2.90", reach="3448")
        self.assertNotIn("frequency_fatigue", codes([row]))
        row = make_row(frequency="2.90", reach="3448")
        self.assertIn("frequency_fatigue",
                      codes([row],
                            fatigue_frequency=Decimal("2")))

    def test_fatigue_needs_spend(self):
        row = make_row(impressions="18000", reach="3000",
                       frequency="6.00", clicks="0",
                       link_clicks="0", ctr="0",
                       link_ctr="0", cpc="", link_cpc="",
                       cpm="0", spend="0", results="0",
                       cost_per_result="",
                       conversion_value="0", roas="")
        self.assertNotIn("frequency_fatigue", codes([row]))

    def test_paused_with_spend(self):
        self.assertIn("paused_with_spend",
                      codes([make_row(status="Paused")]))

    def test_completed_with_spend(self):
        self.assertIn("paused_with_spend",
                      codes([make_row(status="Completed")]))

    def test_active_no_paused_warning(self):
        self.assertNotIn("paused_with_spend",
                         codes([make_row(status="Active")]))

    def test_learning_limited(self):
        self.assertIn(
            "learning_limited",
            codes([make_row(status="Learning limited")]))

    def test_learning_not_limited_ok(self):
        self.assertNotIn("learning_limited",
                         codes([make_row(status="Learning")]))

    def test_duplicate_campaign_variant(self):
        rows = make_rows({}, dict(campaign="shoes  sale"))
        self.assertIn("duplicate_name_variant", codes(rows))

    def test_duplicate_ad_set_variant(self):
        rows = make_rows({}, dict(ad_set="BROAD"))
        self.assertIn("duplicate_name_variant", codes(rows))

    def test_duplicate_ad_variant(self):
        rows = make_rows(dict(ad="Video A"),
                         dict(ad="video a"))
        self.assertIn("duplicate_name_variant", codes(rows))

    def test_same_spelling_no_variant(self):
        rows = make_rows({}, {})
        self.assertNotIn("duplicate_name_variant",
                         codes(rows))

    def test_duplicate_row_key(self):
        rows = make_rows(dict(ad="Video A"),
                         dict(ad="Video A"))
        self.assertIn("duplicate_row_key", codes(rows))

    def test_breakdown_slice_not_duplicate(self):
        rows = make_rows(dict(ad="Video A"),
                         dict(ad="Video A"))
        rows[0]["_dimensions"] = {"placement": "Feed"}
        rows[1]["_dimensions"] = {"placement": "Stories"}
        self.assertNotIn("duplicate_row_key", codes(rows))

    def test_mixed_currencies_column(self):
        rows = make_rows({}, dict(currency="EUR"))
        self.assertIn("mixed_currencies", codes(rows))

    def test_mixed_currencies_symbol(self):
        rows = make_rows({}, dict(currency="",
                                  spend="€1000.00"))
        self.assertIn("mixed_currencies", codes(rows))

    def test_single_currency_ok(self):
        self.assertNotIn("mixed_currencies",
                         codes(make_rows({}, {})))

    def test_future_date(self):
        self.assertIn("future_date",
                      codes([make_row(date="2027-01-10")]))

    def test_date_on_as_of_ok(self):
        self.assertNotIn("future_date",
                         codes([make_row(date="2026-12-27")]))

    def test_reporting_start_future(self):
        row = make_row(date="",
                       reporting_start="2027-01-10",
                       reporting_end="2027-01-16")
        self.assertIn("future_date", codes([row]))

    def test_date_range_inverted(self):
        row = make_row(reporting_start="2026-12-20",
                       reporting_end="2026-12-13")
        self.assertIn("date_range_inverted", codes([row]))

    def test_reporting_gap(self):
        rows = make_rows(
            dict(ad="Daily", date="2026-12-20"),
            dict(ad="Daily", date="2026-12-21"),
            dict(ad="Daily", date="2026-12-23"))
        self.assertIn("reporting_gap", codes(rows))

    def test_no_gap_consecutive(self):
        rows = make_rows(
            dict(ad="Daily", date="2026-12-20"),
            dict(ad="Daily", date="2026-12-21"),
            dict(ad="Daily", date="2026-12-22"))
        self.assertNotIn("reporting_gap", codes(rows))

    def test_spend_spike(self):
        specs = [dict(ad="Daily", date="2026-12-%02d" % d,
                      spend="100.00", cpc="0.20",
                      link_cpc="0.25", cpm="10.00",
                      results="5", cost_per_result="20.00",
                      conversion_value="400.00")
                 for d in range(20, 25)]
        specs.append(dict(ad="Daily", date="2026-12-25",
                          spend="600.00", cpc="1.20",
                          link_cpc="1.50", cpm="60.00",
                          results="30",
                          cost_per_result="20.00",
                          conversion_value="2400.00"))
        self.assertIn("spend_spike",
                      codes(make_rows(*specs)))

    def test_spike_multiplier_flag(self):
        specs = [dict(ad="Daily", date="2026-12-%02d" % d,
                      spend="100.00", cpc="0.20",
                      link_cpc="0.25", cpm="10.00",
                      results="5", cost_per_result="20.00",
                      conversion_value="400.00")
                 for d in range(20, 25)]
        specs.append(dict(ad="Daily", date="2026-12-25",
                          spend="600.00", cpc="1.20",
                          link_cpc="1.50", cpm="60.00",
                          results="30",
                          cost_per_result="20.00",
                          conversion_value="2400.00"))
        self.assertNotIn(
            "spend_spike",
            codes(make_rows(*specs),
                  spike_multiplier=Decimal("10")))

    def test_duplicate_column_warning(self):
        found = codes([make_row()],
                      duplicate_columns=["ctr"])
        self.assertIn("duplicate_column", found)


HEADER = ("Campaign name,Ad set name,Ad name,Delivery,"
          "Impressions,Reach,Frequency,Clicks (all),"
          "Link clicks,CTR (all),"
          "CTR (link click-through rate),CPC (all),"
          "CPC (cost per link click),"
          '"CPM (cost per 1,000 impressions)",'
          "Amount spent (USD),Results,Cost per result,"
          "Purchases conversion value,Purchase ROAS,"
          "Currency,Placement")
GOOD_ROW = ("Shoes Sale,Broad,Video A,Active,10000,5000,"
            "2.00,500,400,5.00,4.00,2.00,2.50,100.00,"
            "1000.00,50,20.00,4000.00,4.00,USD,Feed")


def write_temp(text):
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".csv", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return handle.name


class TestLoadRows(unittest.TestCase):
    def load(self, text):
        path = write_temp(text)
        self.addCleanup(os.unlink, path)
        return doctor.load_rows(path)

    def test_meta_headers_mapped(self):
        rows, header, col_for, meta = self.load(
            HEADER + "\n" + GOOD_ROW + "\n")
        self.assertEqual(len(rows), 1)
        for field in ("campaign", "ad_set", "ad", "status",
                      "impressions", "reach", "frequency",
                      "clicks", "link_clicks", "ctr",
                      "link_ctr", "cpc", "link_cpc", "cpm",
                      "spend", "results", "cost_per_result",
                      "conversion_value", "roas", "currency"):
            self.assertIn(field, col_for)

    def test_header_currency_captured(self):
        rows, header, col_for, meta = self.load(
            HEADER + "\n" + GOOD_ROW + "\n")
        self.assertEqual(meta["header_currency"], "USD")

    def test_breakdown_dimension_captured(self):
        rows, header, col_for, meta = self.load(
            HEADER + "\n" + GOOD_ROW + "\n")
        self.assertEqual(rows[0]["_dimensions"],
                         {"placement": "Feed"})

    def test_snake_case_headers(self):
        text = ("campaign_name,ad_set_name,ad_name,"
                "impressions,clicks,amount_spent,results\n"
                "Shoes,Broad,Video,10000,500,1000,50\n")
        rows, header, col_for, meta = self.load(text)
        self.assertEqual(rows[0]["campaign"], "Shoes")
        self.assertEqual(rows[0]["spend"], "1000")

    def test_short_headers(self):
        text = ("Campaign,Ad set,Ad,Impressions,Clicks,"
                "Spend,Results\n"
                "Shoes,Broad,Video,10000,500,1000,50\n")
        rows, header, col_for, meta = self.load(text)
        self.assertEqual(len(rows), 1)

    def test_preamble_skipped(self):
        text = ("Ads Manager export\n"
                "Dec 20, 2026 - Dec 26, 2026\n"
                + HEADER + "\n" + GOOD_ROW + "\n")
        rows, header, col_for, meta = self.load(text)
        self.assertEqual(len(rows), 1)
        self.assertEqual(meta["preamble_rows"], 2)
        self.assertEqual(rows[0]["_row"], 4)

    def test_total_row_skipped(self):
        total = ("Total,,,,10000,,,,,,,,,1000.00,50,,,,,")
        rows, header, col_for, meta = self.load(
            HEADER + "\n" + GOOD_ROW + "\n" + total + "\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(meta["total_rows"], 1)

    def test_blank_lines_skipped(self):
        rows, header, col_for, meta = self.load(
            HEADER + "\n\n" + GOOD_ROW + "\n\n")
        self.assertEqual(len(rows), 1)

    def test_extra_cells_counted(self):
        rows, header, col_for, meta = self.load(
            HEADER + "\n" + GOOD_ROW + ",oops\n")
        self.assertEqual(rows[0]["_extra_cells"], 1)

    def test_missing_required_columns(self):
        with self.assertRaises(doctor.UsageError):
            self.load("Campaign name,Clicks\nShoes,5\n")

    def test_empty_file(self):
        with self.assertRaises(doctor.UsageError):
            self.load("")

    def test_missing_file(self):
        with self.assertRaises(doctor.UsageError):
            doctor.load_rows("/nonexistent/nope.csv")

    def test_duplicate_column_recorded(self):
        text = ("Campaign name,Impressions,Amount spent,"
                "CTR (all),CTR (all)\n"
                "Shoes,10000,1000,5.00,5.00\n")
        rows, header, col_for, meta = self.load(text)
        self.assertEqual(meta["duplicate_columns"], ["ctr"])

    def test_quoted_commas_in_names(self):
        text = (HEADER + "\n"
                '"Shoes, Sale",Broad,Video A,Active,10000,'
                "5000,2.00,500,400,5.00,4.00,2.00,2.50,"
                "100.00,1000.00,50,20.00,4000.00,4.00,"
                "USD,Feed\n")
        rows, header, col_for, meta = self.load(text)
        self.assertEqual(rows[0]["campaign"], "Shoes, Sale")
        self.assertEqual(rows[0]["_extra_cells"], 0)


class TestSkippedChecks(unittest.TestCase):
    def test_nothing_skipped_full_export(self):
        self.assertEqual(doctor.skipped_checks({}), [])

    def test_missing_results_named(self):
        skipped = doctor.skipped_checks(
            {"has_results_column": False})
        self.assertTrue(any("zero-result" in s
                            for s in skipped))

    def test_missing_dates_named(self):
        skipped = doctor.skipped_checks(
            {"has_date_column": False,
             "has_reporting_start_column": False})
        self.assertTrue(any("date checks" in s
                            for s in skipped))

    def test_summary_carries_skipped(self):
        result, _ = summary([make_row()],
                            has_reach_column=False)
        self.assertTrue(any("reach" in s for s in
                            result["skipped_checks"]))


class TestSummaryAndRender(unittest.TestCase):
    def test_totals(self):
        result, _ = summary(make_rows({}, {}))
        self.assertEqual(result["total_spend"], "2000.00")
        self.assertEqual(result["impressions"], "20000")
        self.assertEqual(result["results"], "100")
        self.assertEqual(result["ctr_percent"], "5.00")
        self.assertEqual(result["cpm"], "100.00")
        self.assertEqual(result["roas"], "4.00")

    def test_health_formula(self):
        rows = make_rows(dict(status="Paused"), {}, {}, {})
        result, findings = summary(rows)
        self.assertEqual(result["warnings"], 1)
        self.assertEqual(result["health_score"], 95)

    def test_health_floored_at_zero(self):
        rows = [make_row(impressions="many", ctr="",
                         link_ctr="", cpm="", frequency="",
                         ad="Ad %d" % i, _row=i + 2)
                for i in range(5)]
        result, _ = summary(rows)
        self.assertEqual(result["health_score"], 0)

    def test_per_campaign(self):
        rows = make_rows({}, dict(campaign="Other"))
        result, _ = summary(rows)
        names = [c["campaign"]
                 for c in result["per_campaign"]]
        self.assertEqual(names, ["Other", "Shoes Sale"])

    def test_segments_from_dimensions(self):
        rows = make_rows({}, {})
        rows[0]["_dimensions"] = {"placement": "Feed"}
        rows[1]["_dimensions"] = {"placement": "Stories"}
        result, _ = summary(rows)
        values = [s["value"]
                  for s in result["segments"]["placement"]]
        self.assertEqual(values, ["Feed", "Stories"])

    def test_findings_by_code(self):
        result, _ = summary([make_row(status="Paused")])
        self.assertEqual(
            result["findings_by_code"],
            {"paused_with_spend": 1})

    def test_render_text_clean(self):
        rows = [make_row()]
        result, findings = summary(rows)
        text = doctor.render_text(
            result, findings,
            {"verbose": False, "max_examples": 3})
        self.assertIn("Health score: 100/100", text)
        self.assertIn("No findings", text)

    def test_render_text_grouped_findings(self):
        rows = [make_row(status="Paused")]
        result, findings = summary(rows)
        text = doctor.render_text(
            result, findings,
            {"verbose": False, "max_examples": 3})
        self.assertIn("[WARNING] paused_with_spend x1", text)
        self.assertIn("fix:", text)

    def test_render_text_max_examples(self):
        rows = make_rows(*[dict(status="Paused")
                           for _ in range(5)])
        result, findings = summary(rows)
        text = doctor.render_text(
            result, findings,
            {"verbose": False, "max_examples": 2})
        self.assertIn("and 3 more", text)

    def test_render_csv(self):
        findings = audit([make_row(status="Paused")])
        text = doctor.render_csv(findings)
        lines = text.strip().splitlines()
        self.assertEqual(lines[0],
                         "severity,code,row,label,message,fix")
        self.assertIn("paused_with_spend", lines[1])

    def test_render_waste_csv(self):
        rows = make_rows(
            dict(results="0", cost_per_result="",
                 conversion_value="0", roas="0"))
        audit(rows)
        text = doctor.render_waste_csv(rows)
        self.assertIn("rank,campaign,ad_set,ad,spend", text)
        self.assertIn("1000.00", text)

    def test_finding_as_dict(self):
        finding = audit([make_row(status="Paused")])[0]
        data = finding.as_dict()
        self.assertEqual(data["code"], "paused_with_spend")
        self.assertEqual(data["severity"], "warning")


class TestMain(unittest.TestCase):
    def run_main(self, text, *extra):
        path = write_temp(text)
        self.addCleanup(os.unlink, path)
        out = io.StringIO()
        with redirect_stdout(out):
            code = doctor.main([path, "--as-of",
                                "2026-12-27"] + list(extra))
        return code, out.getvalue()

    def test_clean_exit_zero(self):
        code, out = self.run_main(HEADER + "\n" + GOOD_ROW)
        self.assertEqual(code, 0)
        self.assertIn("Health score: 100/100", out)

    def test_error_exit_one(self):
        bad = GOOD_ROW.replace(",50,20.00,", ",0,,")
        bad = bad.replace("4000.00,4.00", "0,0")
        code, out = self.run_main(HEADER + "\n" + bad)
        self.assertEqual(code, 1)
        self.assertIn("zero_result_spend", out)

    def test_warning_exit_zero_default(self):
        warn = GOOD_ROW.replace("Active", "Paused")
        code, out = self.run_main(HEADER + "\n" + warn)
        self.assertEqual(code, 0)

    def test_warning_strict_exit_one(self):
        warn = GOOD_ROW.replace("Active", "Paused")
        code, out = self.run_main(HEADER + "\n" + warn,
                                  "--strict")
        self.assertEqual(code, 1)

    def test_warning_check_exit_zero(self):
        warn = GOOD_ROW.replace("Active", "Paused")
        code, out = self.run_main(HEADER + "\n" + warn,
                                  "--check")
        self.assertEqual(code, 0)

    def test_fail_on_never(self):
        bad = GOOD_ROW.replace(",50,20.00,", ",0,,")
        bad = bad.replace("4000.00,4.00", "0,0")
        code, out = self.run_main(HEADER + "\n" + bad,
                                  "--fail-on", "never")
        self.assertEqual(code, 0)

    def test_fail_on_warning(self):
        warn = GOOD_ROW.replace("Active", "Paused")
        code, out = self.run_main(HEADER + "\n" + warn,
                                  "--fail-on", "warning")
        self.assertEqual(code, 1)

    def test_json_output(self):
        code, out = self.run_main(HEADER + "\n" + GOOD_ROW,
                                  "--json")
        data = json.loads(out)
        self.assertEqual(data["tool"],
                         "meta-ads-spend-doctor")
        self.assertEqual(data["summary"]["health_score"],
                         100)
        self.assertEqual(data["findings"], [])

    def test_format_csv(self):
        warn = GOOD_ROW.replace("Active", "Paused")
        code, out = self.run_main(HEADER + "\n" + warn,
                                  "--format", "csv")
        self.assertIn("paused_with_spend", out)

    def test_missing_file_exit_two(self):
        err = io.StringIO()
        with redirect_stderr(err):
            code = doctor.main(["/nonexistent/nope.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err.getvalue())

    def test_bad_as_of_exit_two(self):
        with redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                doctor.main(["x.csv", "--as-of", "soon"])
        self.assertEqual(ctx.exception.code, 2)

    def test_out_file(self):
        path = write_temp(HEADER + "\n" + GOOD_ROW)
        self.addCleanup(os.unlink, path)
        out_path = path + ".report"
        self.addCleanup(
            lambda: os.path.exists(out_path)
            and os.unlink(out_path))
        code = doctor.main([path, "--as-of", "2026-12-27",
                            "--out", out_path])
        self.assertEqual(code, 0)
        with open(out_path) as fh:
            self.assertIn("Health score: 100/100", fh.read())

    def test_waste_out_file(self):
        bad = GOOD_ROW.replace(",50,20.00,", ",0,,")
        bad = bad.replace("4000.00,4.00", "0,0")
        path = write_temp(HEADER + "\n" + bad)
        self.addCleanup(os.unlink, path)
        waste_path = path + ".waste"
        self.addCleanup(
            lambda: os.path.exists(waste_path)
            and os.unlink(waste_path))
        with redirect_stdout(io.StringIO()):
            code = doctor.main([path, "--as-of",
                                "2026-12-27",
                                "--waste-out", waste_path])
        self.assertEqual(code, 1)
        with open(waste_path) as fh:
            self.assertIn("Video A", fh.read())

    def test_stdin(self):
        out = io.StringIO()
        with mock.patch.object(
                sys, "stdin",
                io.StringIO(HEADER + "\n" + GOOD_ROW)):
            with redirect_stdout(out):
                code = doctor.main(["-", "--as-of",
                                    "2026-12-27"])
        self.assertEqual(code, 0)
        self.assertIn("Rows: 1", out.getvalue())

    def test_target_cpa_flag_via_cli(self):
        code, out = self.run_main(HEADER + "\n" + GOOD_ROW,
                                  "--target-cpa", "10")
        self.assertIn("high_cost_per_result", out)

    def test_min_spend_flag_via_cli(self):
        bad = GOOD_ROW.replace(",50,20.00,", ",0,,")
        bad = bad.replace("4000.00,4.00", "0,0")
        code, out = self.run_main(HEADER + "\n" + bad,
                                  "--min-spend", "5000")
        self.assertNotIn("zero_result_spend", out)
        self.assertEqual(code, 0)

    def test_version(self):
        out = io.StringIO()
        with redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                doctor.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("meta-ads-spend-doctor 1.0.0",
                      out.getvalue())


class TestBundledExamples(unittest.TestCase):
    def example(self, name, *extra):
        path = os.path.join(os.path.dirname(__file__), "..",
                            "examples", name)
        out = io.StringIO()
        with redirect_stdout(out):
            code = doctor.main([path, "--as-of",
                                "2026-12-27", "--json"]
                               + list(extra))
        return code, json.loads(out.getvalue())

    def test_clean_example(self):
        code, data = self.example("clean.csv")
        self.assertEqual(code, 0)
        self.assertEqual(data["summary"]["rows"], 6)
        self.assertEqual(data["summary"]["health_score"],
                         100)
        self.assertEqual(data["findings"], [])

    def test_warnings_only_example(self):
        code, data = self.example("warnings-only.csv")
        self.assertEqual(code, 0)
        self.assertEqual(data["summary"]["errors"], 0)
        self.assertEqual(data["summary"]["warnings"], 8)
        self.assertEqual(data["summary"]["health_score"], 80)

    def test_warnings_only_strict(self):
        code, data = self.example("warnings-only.csv",
                                  "--strict")
        self.assertEqual(code, 1)

    def test_sample_example(self):
        code, data = self.example("sample.csv")
        self.assertEqual(code, 1)
        self.assertEqual(data["summary"]["rows"], 25)
        self.assertEqual(data["summary"]["errors"], 14)
        self.assertEqual(data["summary"]["warnings"], 16)
        self.assertEqual(data["summary"]["health_score"], 32)


if __name__ == "__main__":
    unittest.main()
