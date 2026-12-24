"""The /interop dashboard: shaping and rendering, no DB.

The page embeds its rows as JSON and filters in the browser, so the only
server-side logic worth pinning is what a row becomes on the way in: the
combination label, the client fallback, and the fact that an older row without
the new fields still appears (unlabelled) instead of vanishing.
"""

import datetime
import os
import sys
import unittest

_DBDIR = os.path.join(os.path.dirname(__file__), "..", "system_test_db")
sys.path.insert(0, _DBDIR)

import net_perf_report as npr  # noqa: E402

TS = datetime.datetime(2026, 12, 4, 8, 31, 5)


def _row(**kw):
    base = {
        "run_id": "INTEROP/RUNNER-315",
        "transport": "tls",
        "interop_combo": "globalprotect",
        "interop_title": "trial",
        "vendors": "globalprotect",
        "sense": "",
        "client": "144.0.1.2870 (64-bit)",
        "client_config": "GRS-CC2-VDI-A",
        "release": "release-144",
        "recorded_at": TS,
        "bulk": 655.93,
        "bulk_min": 640.0,
        "bulk_max": 670.0,
        "bulk_n": 3,
        "steered": 176.8,
        "newconn": 4.28,
    }
    base.update(kw)
    return base


class TestShape(unittest.TestCase):
    def test_transport_is_upper_cased(self):
        self.assertEqual(npr.shape([_row()])[0]["transport"], "TLS")

    def test_platform_comes_from_the_job_path(self):
        # The record carries no platform field; the lane is what its job is.
        self.assertEqual(npr._platform_of("PROD/GRS-INTEROP"), "WIN")
        self.assertEqual(npr._platform_of("PROD/GRS-INTEROP-MAC"), "MAC")
        self.assertEqual(npr._platform_of("DEV/GRS-INTEROP-MAC-DEV"), "MAC")
        self.assertEqual(npr._platform_of("DEV/GRS-INTEROP-LINUX-DEV"), "LINUX")
        self.assertEqual(npr._platform_of("INTEROP/RUNNER"), "WIN")
        self.assertEqual(npr._platform_of(None), "UNKNOWN")

    def test_platform_is_carried_on_the_row(self):
        self.assertEqual(npr.shape([_row(jenkins_job="PROD/GRS-INTEROP-MAC")])[0]["platform"], "MAC")
        self.assertEqual(npr.shape([_row(jenkins_job="PROD/GRS-INTEROP")])[0]["platform"], "WIN")
        # A row from before the job path was stored is UNKNOWN, not dropped.
        self.assertEqual(npr.shape([_row()])[0]["platform"], "UNKNOWN")

    def test_combo_falls_back_to_the_title(self):
        # A record from a harness that had a title but no combo still needs a label.
        self.assertEqual(npr.shape([_row(interop_combo=None)])[0]["combo"], "trial")

    def test_a_row_with_neither_is_dropped(self):
        # It predates the combination field, so it cannot say which product
        # pair it belongs to. The row stays in the DB; the page does not show it.
        self.assertEqual(npr.shape([_row(interop_combo=None, interop_title=None)]), [])

    def test_detected_vendors_are_carried(self):
        self.assertEqual(npr.shape([_row()])[0]["vendors"], "globalprotect")
        self.assertEqual(npr.shape([_row(vendors=None)])[0]["vendors"], "")

    def test_title_is_carried(self):
        # The page shows the lane's readable title instead of the internal combo
        # id, and keeps the id as the fallback for older rows.
        self.assertEqual(npr.shape([_row(interop_title="Interop U+S+FW / Symantec")])[0]["title"],
                         "Interop U+S+FW / Symantec")
        self.assertEqual(npr.shape([_row(interop_title=None)])[0]["title"], "")

    def test_readable_name_is_carried(self):
        row = npr.shape([_row(interop_title="Interop U+S+FW / Symantec", vendors="symantec")])[0]
        self.assertEqual(row["name"], "Umbrella + Squid + Firewall · Symantec")
        self.assertEqual(row["av"], "Symantec")

    def test_a_declared_av_the_probe_did_not_find_is_not_in_the_name(self):
        # Build 1451 declared SentinelOne and the probe found nothing: the
        # number was taken without it, so the name is the stack alone. The
        # lane's intent is not part of the result.
        row = npr.shape([_row(interop_title="Interop U+S / SentinelOne", vendors="none")])[0]
        self.assertEqual(row["name"], "Umbrella + Squid")
        self.assertEqual(row["av"], "")

    def test_a_detected_av_stays_in_the_name(self):
        row = npr.shape([_row(interop_title="Interop U+S / SentinelOne", vendors="sentinelone")])[0]
        self.assertEqual(row["name"], "Umbrella + Squid · SentinelOne")

    def test_a_blind_spot_or_a_record_without_vendors_keeps_the_declared_av(self):
        # Defender ships with Windows and has nothing to find; an older record
        # has no VENDORS field. Neither absence is evidence, so neither drops
        # the AV from the name.
        defender = npr.shape([_row(interop_title="Interop U+S / Windows Defender", vendors="none")])[0]
        self.assertEqual(defender["name"], "Umbrella + Squid · MDAV")
        old = npr.shape([_row(interop_title="Interop U+S / SentinelOne", vendors="")])[0]
        self.assertEqual(old["name"], "Umbrella + Squid · SentinelOne")

    def test_no_av_is_carried(self):
        row = npr.shape([_row(interop_title="Interop U+GSA / (no AV)")])[0]
        self.assertEqual(row["av"], "no AV")

    def test_the_build_is_carried_for_baseline_pairing(self):
        # The page pairs the product row with the same build's stack-only
        # control; the baseline has its own run_id, so the build is the join.
        self.assertEqual(npr.shape([_row(build=1426)])[0]["build"], 1426)

    def test_the_baseline_is_named_readably(self):
        row = npr.shape([_row(interop_combo="baseline",
                              interop_title="Interop baseline / stack only")])[0]
        self.assertEqual(row["name"], "Baseline (stack only)")

    def test_every_metric_carries_its_range(self):
        # The ranking bar draws a min-max whisker per metric, not just bulk.
        row = npr.shape([_row(steered_min=170.0, steered_max=180.0,
                              newconn_min=4.0, newconn_max=4.5)])[0]
        self.assertEqual((row["steered_min"], row["steered_max"]), (170.0, 180.0))
        self.assertEqual((row["newconn_min"], row["newconn_max"]), (4.0, 4.5))

    def test_missing_client_is_named_not_blank(self):
        self.assertEqual(npr.shape([_row(client=None)])[0]["client"], "unknown")

    def test_time_label_and_iso(self):
        row = npr.shape([_row()])[0]
        self.assertEqual(row["label"], "12-04 08:31")
        self.assertEqual(row["ts"], TS.isoformat())

    def test_missing_time_does_not_crash(self):
        row = npr.shape([_row(recorded_at=None)])[0]
        self.assertIsNone(row["ts"])
        self.assertEqual(row["label"], "")


class TestDisplayName(unittest.TestCase):
    def test_stack_letters_are_spelled_out(self):
        self.assertEqual(npr.display_name("Interop U+S+FW / Symantec", ""),
                         "Umbrella + Squid + Firewall · Symantec")

    def test_the_aws_slot_is_an_environment_not_an_interop(self):
        self.assertEqual(npr.display_name("Interop AWS / Citrix+FW + CrowdStrike", ""),
                         "Citrix + Firewall · CrowdStrike")

    def test_the_av_separator_can_be_plus_or_slash(self):
        self.assertEqual(npr.display_name("Interop F+U+FW + CrowdStrike", ""),
                         "FortiClient + Umbrella + Firewall · CrowdStrike")

    def test_no_av_is_readable(self):
        self.assertEqual(npr.display_name("Interop U+GSA / (no AV)", ""),
                         "Umbrella + Global Secure Access · no AV")

    def test_a_trial_title_falls_back_to_the_combo(self):
        self.assertEqual(npr.display_name("trial_globalprotect_w11kenmin", "globalprotect"),
                         "GlobalProtect")

    def test_no_title_falls_back_to_the_combo(self):
        self.assertEqual(npr.display_name(None, "combo_x"), "combo_x")


class TestRender(unittest.TestCase):
    def test_empty_page_still_renders(self):
        html = npr.render([])
        self.assertIn("Interop Test Lab", html)
        self.assertIn("No measurements match", html)
        self.assertIn("const ROWS = [];", html)

    def test_the_path_anomaly_guard_is_rendered(self):
        # Build 1446's product pass ran at 928 MiB/s against 542 on its own
        # baseline, so its vs stack-only was a path effect. The guard has to
        # reach the browser (threshold substituted, not left as a placeholder).
        self.assertEqual(npr.PATH_ANOMALY_PCT, 10)
        html = npr.render(npr.shape([_row()]))
        self.assertIn("const PATH_ANOMALY_PCT = 10;", html)
        self.assertIn("pathAnomaly", html)
        self.assertIn("path anomaly", html)
        self.assertNotIn("__PATH_ANOMALY_PCT__", html)

    def test_the_plain_names_replace_the_jargon(self):
        # The page is read by people who do not know bulk / steered / baseline;
        # name each state after what it is.
        html = npr.render(npr.shape([_row()]))
        for name in ("LAN direct", "Through client", "Throughput retained",
                     "New-connection cost", "Client only", "Overview"):
            self.assertIn(name, html)
        # The two share-based metrics left the selector; the CSV keeps them.
        self.assertNotIn('data-v="share"', html)
        self.assertNotIn('data-v="vsbase"', html)

    def test_the_default_view_is_the_overview_over_thirty_days(self):
        # The page exists to answer "which combination costs throughput"; that
        # is the steered retention against the same build's client-only
        # control, and the Overview table puts it beside the two throughputs.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("days: '30', transport: ALL, metric: 'vssteer'", html)
        self.assertIn('<button data-v="30" class="on">30d</button>', html)
        self.assertIn('<button data-v="vssteer" class="on">Retained</button>', html)
        self.assertIn("Overview", html)
        self.assertIn("overviewRows", html)
        self.assertIn("id=\"overviewBody\"", html)
        # One row per product, three numbers side by side.
        for col in ("LAN direct (MiB/s)", "Through client (MiB/s)", "Retained", "New conn (ms)"):
            self.assertIn(col, html)

    def test_the_fast_path_marker_is_rendered(self):
        # 900-1270 MiB/s on the bypassed path is a path state, not a product
        # result; the page has to say so where the number appears.
        self.assertEqual(npr.FAST_PATH_MIBS, 800)
        html = npr.render(npr.shape([_row()]))
        self.assertIn("const FAST_PATH_MIBS = 800;", html)
        self.assertIn("fastPathHtml", html)
        self.assertIn("fast path", html)
        self.assertNotIn("__FAST_PATH_MIBS__", html)

    def test_the_ranking_is_a_median_over_the_last_three_runs(self):
        # Each combination is measured about once a week, so "newest run"
        # compared different days; the bar is a rolling median instead.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("const RANK_RUNS = 3;", html)
        self.assertIn("rankBars", html)

    def test_rows_are_embedded_and_charts_exist(self):
        html = npr.render(npr.shape([_row()]))
        self.assertIn("globalprotect", html)
        for canvas in ("cRank", "cTrendTLS", "cTrendDTLS"):
            self.assertIn(f'id="{canvas}"', html)
        self.assertIn("chart.umd.min.js", html)
        # The table is the result: the combination, the three numbers, the
        # delta and the time. Run / client / sample count live on the row's
        # hover. The "declared AV not found" note is gone on purpose: the name
        # is the stack plus what the probe found, so there is nothing to warn
        # about on a page that only reports measurements.
        self.assertNotIn("missingNoteHtml", html)
        # One row is one answer: the retained percentage and the verdict.
        # The evidence (both medians, their spreads, the bypass check, the run
        # id) sits behind the row, not beside it in the table.
        self.assertIn("<th>Product</th>", html)
        self.assertIn("Steered (MiB/s)</th>", html)
        self.assertIn(">vs client only</th>", html)
        self.assertIn("ip-evidence", html)
        # The state is a column on every row, not a table of its own: a state
        # is not a path, and it belongs to the run, not to a product.
        self.assertIn(">State</th>", html)
        self.assertIn("client + interop", html)
        self.assertIn('id="ddState"', html)
        for dropped in ("Detected on VM", "Release", "Run", "Client", "n", "Interop"):
            self.assertNotIn(f"<th>{dropped}</th>", html)

    def test_one_metric_drives_both_panels(self):
        # The page shows one unit at a time; the selector is what keeps three
        # interleaved charts from becoming one unreadable one.
        html = npr.render(npr.shape([_row()]))
        self.assertIn('id="segMetric"', html)
        for metric in ("LAN direct", "Through client", "Retained", "New conn"):
            self.assertIn(f">{metric}</button>", html)
        # The per-combination ranking is the micro view: collapsed by default.
        self.assertIn("Per-combination ranking", html)
        self.assertIn('id="rankBox"', html)
        self.assertIn('id="trendEmpty"', html)

    def test_the_overview_separates_the_av_from_the_stack(self):
        # Retained is against the client-only baseline, so it carries the
        # stack's cost; the AV effect is against a same-day, same-stack no-AV
        # run, which is the AV's own cost.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("AV effect</th>", html)
        self.assertIn("avEffect", html)
        self.assertIn("stackOf", html)

    def test_the_filter_is_by_product_not_by_combination(self):
        # "CP + Firewall · CrowdStrike" is three products. Picking CP has to
        # show every run CP appears in, or the only way to look at CP is to
        # know which of its combinations were run.
        row = npr.shape([_row(interop_title="Interop AWS / CP+FW + CrowdStrike", vendors="crowdstrike")])[0]
        self.assertEqual(row["products"], ["Checkpoint", "Firewall", "CrowdStrike"])
        cp_only = npr.shape([_row(interop_title="Interop AWS / CP only")])[0]
        self.assertEqual(cp_only["products"], ["Checkpoint"])
        mde = npr.shape([_row(interop_title="Interop AV-only / MDE", sense="Running")])[0]
        self.assertEqual(mde["products"], ["MDE"])

    def test_a_single_product_scope_hides_the_composites(self):
        # A composite's number cannot be attributed to one of its members:
        # "Checkpoint + Firewall · CrowdStrike" at 38% says nothing about
        # CrowdStrike alone, which measures 80%. The scope toggle keeps the
        # runs that installed exactly one product, plus the client-only
        # controls those runs are measured against.
        html = npr.render(npr.shape([_row()]))
        self.assertIn('id="segScope"', html)
        self.assertIn('data-v="single"', html)
        self.assertIn("state.scope === 'all'", html)
        self.assertIn("(r.products || []).length === 1", html)
        self.assertIn("Single product</button>", html)

    def test_the_platform_prefix_is_not_a_product(self):
        # Three AWS slots write "Interop Windows / <product>", putting the
        # platform where the stack goes. "Windows" then became a product no run
        # could be compared on, and the product itself was spelled out
        # ("Cisco Umbrella", "Squid Proxy") instead of matching the lab slots'
        # "Umbrella" / "Squid".
        win = npr.shape([_row(interop_title="Interop Windows / SentinelOne", vendors="sentinelone")])[0]
        self.assertEqual(win["name"], "SentinelOne")
        self.assertEqual(win["products"], ["SentinelOne"])
        umb = npr.shape([_row(interop_title="Interop Windows / Cisco Umbrella", vendors="none")])[0]
        self.assertEqual(umb["name"], "Umbrella")
        self.assertEqual(umb["products"], ["Umbrella"])
        squid = npr.shape([_row(interop_title="Interop Windows / Squid Proxy", vendors="none")])[0]
        self.assertEqual(squid["name"], "Squid")
        self.assertEqual(squid["products"], ["Squid"])

    def test_upload_is_its_own_number(self):
        # A product can leave the download untouched and still halve a PUT, so
        # upload gets its own absolute, its own retained ratio and its own
        # switch on the Every-run chart. A lane with no PUT target has NULL,
        # never zero -- and the download must not read the upload's row.
        self.assertIn("m.probe='upload'", npr._QUERY)
        self.assertIn("m.probe='bulk'", npr._QUERY)
        row = npr.shape([_row(upload=55.0, upload_min=50.0, upload_max=60.0)])[0]
        self.assertEqual(row["upload"], 55.0)
        self.assertIsNone(npr.shape([_row()])[0]["upload"])
        html = npr.render(npr.shape([_row(upload=55.0)]))
        self.assertIn('id="segY"', html)
        self.assertIn("vsupload", html)
        self.assertIn("Upload retained", html)
        self.assertIn('id="stUp"', html)
        self.assertIn("upload_mibs", html)

    def test_the_legend_lists_the_products_the_chart_contains(self):
        # The legend is built from the dots in view, not hard-coded. It used to
        # key a stack-only run on "no AV", so Citrix / Squid / Umbrella never
        # appeared while their dots sat in the chart under one "no AV" colour.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("const key = (r.av && r.av.toLowerCase() !== 'no av')", html)
        self.assertIn("colour = the AV, else the first stack product", html)
        self.assertIn("const products = [...new Set(charted.map(p => p.product))].sort();", html)

    def test_the_slot_abbreviations_are_the_same_product(self):
        # The slots write "GP" and "S1" in the stack part and spell the product
        # out in the AV part; the filter listed both spellings as two products.
        gp = npr.shape([_row(interop_title="Interop AWS / GP+FW + CrowdStrike", vendors="crowdstrike")])[0]
        self.assertEqual(gp["products"], ["GlobalProtect", "Firewall", "CrowdStrike"])
        s1 = npr.shape([_row(interop_title="Interop AWS / S1+FW+GSA", vendors="none")])[0]
        self.assertEqual(s1["products"], ["SentinelOne", "Firewall", "Global Secure Access"])

    def test_every_run_is_a_dot(self):
        # Time on the X axis said nothing about network performance. Every run
        # is a dot instead: speed against the product's cost, with the
        # quadrant lines at the median speed and at the noise edge.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("type: 'scatter'", html)
        self.assertIn("quadrants", html)
        self.assertIn("85", html)

    def test_the_transports_get_one_chart_each(self):
        # TLS is TCP and DTLS is UDP: their throughputs are not comparable, so
        # one plot with circle vs triangle only invited the comparison. Each
        # transport now has its own chart and its own median line.
        html = npr.render(npr.shape([_row()]))
        self.assertIn('id="cellTrendTLS"', html)
        self.assertIn('id="cellTrendDTLS"', html)
        self.assertIn("TLS · TCP", html)
        self.assertIn("DTLS · UDP", html)
        self.assertIn("drawScatterOne", html)
        # The shape no longer encodes the transport; the panel does.
        self.assertNotIn("'triangle'", html)
        # A run with no recorded transport is in neither chart, so the page has
        # to say that instead of letting the dot vanish.
        self.assertIn('id="trendNoTransport"', html)
        self.assertIn("did not record its transport", html)

    def test_the_scatter_colours_by_product(self):
        # One colour per product, so a run made of three products still says
        # which one it is about.
        html = npr.render(npr.shape([_row(interop_title="Interop AWS / CP only")]))
        self.assertIn("byProduct", html)
        self.assertIn("colorOf", html)

    def test_an_unlabelled_release_is_a_filter_value(self):
        # A run with no release label used to vanish as soon as a release was
        # selected; the manual RSC A/B disappeared that way.
        html = npr.render(npr.shape([_row(release="")]))
        self.assertIn("RELEASE_LABEL", html)
        self.assertIn("(no release)", html)

    def test_the_rsc_state_is_carried_and_shown(self):
        # The MDE escalation turns on RSC: a run measured with it off is a
        # different experiment from one with it on, and the page has to say
        # which. RSC_APPLIED wins (the probe forced it); otherwise the NIC's
        # operational state is the answer; neither means unknown, not "on".
        off = npr.shape([_row(rsc_applied="off", rsc_operational="False")])[0]
        self.assertEqual(off["rsc"], "off")
        on = npr.shape([_row(rsc_applied=None, rsc_operational="True")])[0]
        self.assertEqual(on["rsc"], "on")
        unknown = npr.shape([_row(rsc_applied=None, rsc_operational=None)])[0]
        self.assertEqual(unknown["rsc"], "")
        html = npr.render(npr.shape([_row(rsc_applied="off")]))
        self.assertIn(">RSC</th>", html)
        self.assertIn("RSC_STATES", html)

    def test_an_av_only_run_whose_av_is_missing_is_still_reachable(self):
        # The probe could not see the declared AV, so the row is named after the
        # stack alone -- and with no products the product filter could never
        # reach it (combo_av_only+cylance / +carbonblack sat invisible).
        row = npr.shape([_row(interop_title="Interop AV-only / Cylance", vendors="none")])[0]
        self.assertEqual(row["products"], ["no AV"])

    def test_the_baseline_has_no_products(self):
        row = npr.shape([_row(interop_combo="baseline", interop_title="")])[0]
        self.assertEqual(row["products"], [])

    def test_each_filter_option_can_be_soloed(self):
        # Isolating one product used to mean unticking every other box, and
        # with 40+ combinations that is the wrong amount of work for the most
        # common question ("show me MDE").
        html = npr.render(npr.shape([_row()]))
        self.assertIn('class="only"', html)
        self.assertIn("set.clear();", html)

    def test_defender_av_and_mde_are_named_apart(self):
        # Defender Antivirus ships with Windows; MDE is the Sense sensor plus a
        # tenant policy. SENSE says which was onboarded while the number was
        # taken (build 1487: Stopped, build 1488: Running), so the name follows
        # the machine, not only the lane title.
        av_only = npr.shape([_row(interop_title="Interop FW / Windows Defender", sense="Stopped")])[0]
        self.assertEqual(av_only["av"], "MDAV")
        with_mde = npr.shape([_row(interop_title="Interop FW / Windows Defender", sense="Running")])[0]
        self.assertEqual(with_mde["av"], "MDAV + MDE")
        mde = npr.shape([_row(interop_title="Interop AV-only / MDE", sense="Running")])[0]
        self.assertEqual(mde["av"], "MDE")
        self.assertTrue(mde["mde"])
        not_onboarded = npr.shape([_row(interop_title="Interop AV-only / MDE", sense="Stopped")])[0]
        self.assertEqual(not_onboarded["av"], "MDE (sensor not running)")

    def test_an_unknown_sense_leaves_the_declared_name(self):
        row = npr.shape([_row(interop_title="Interop FW / Windows Defender", sense="")])[0]
        self.assertEqual(row["av"], "MDAV")
        self.assertIsNone(row["mde"])

    def test_a_parenthetical_suffix_does_not_hide_the_av(self):
        # Build 1520 was titled "Interop AV-only / MDE (A1: RSC on)"; the whole
        # string became the product and the run never appeared under MDE.
        row = npr.shape([_row(interop_title="Interop AV-only / MDE (A1: RSC on)", sense="Running")])[0]
        self.assertEqual(row["av"], "MDE")
        self.assertEqual(row["products"], ["MDE"])

    def test_mde_is_a_product_not_no_av(self):
        # "Interop AV-only / MDE" used to fall through the AV split, so the
        # MDE run was counted in the "no AV" bucket and disappeared from the
        # Overview and the trend.
        row = npr.shape([_row(interop_title="Interop AV-only / MDE", vendors="mde")])[0]
        self.assertEqual(row["av"], "MDE")
        self.assertEqual(row["name"], "AV-only · MDE")

    def test_mde_survives_a_fingerprint_that_cannot_see_it(self):
        # The probe's VENDORS list is services and install paths; MDE is the
        # built-in Defender sensor, so a machine with MDE onboarded reports
        # "none" (build 1488). Treating that as "the product was not there"
        # renamed the run to "no AV" and made it look like a control.
        row = npr.shape([_row(interop_title="Interop AV-only / MDE", vendors="none")])[0]
        self.assertEqual(row["av"], "MDE")
        self.assertEqual(row["name"], "AV-only · MDE")

    def test_the_macro_view_keeps_its_sparkline(self):
        # The Overview row keeps a sparkline so the direction sits next to the
        # numbers; the big chart below is the quadrant scatter.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("sparkline", html)
        self.assertIn("<th>Trend</th>", html)
        self.assertIn('id="trendLegend"', html)
        self.assertIn('id="trendCharts"', html)
        # A per-run line is noise at one run per combination per week.
        self.assertIn("weeklyBuckets", html)
        self.assertIn("weekly median", html)

    def test_rows_split_by_release_when_the_view_has_more_than_one(self):
        # "Did release N regress" needs the two releases side by side; with a
        # single release in view the suffix would be noise, so it is hidden.
        html = npr.render(npr.shape([_row()]))
        self.assertIn("split by release", html)
        self.assertIn("rels.size > 1", html)

    def test_a_closing_script_in_a_value_cannot_end_the_block(self):
        html = npr.render(npr.shape([_row(interop_combo="</script><script>alert(1)</script>")]))
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertIn("<\\/script>", html)


if __name__ == "__main__":
    unittest.main()


class TestVmType(unittest.TestCase):
    """Which kind of target took the measurement has to survive shaping.

    An EC2 instance and the lab W11-INTEROP box are both "a Windows VM", and
    the reason to run the harness on one rather than the other is the
    comparison this field makes possible, so a row that loses it (or that
    turns an old record into a missing row) would quietly defeat the point.
    """

    def test_a_vm_type_reaches_the_row(self):
        rows = npr.shape([_row(vm_type="ec2")])
        self.assertEqual(rows[0]["vm_type"], "ec2")

    def test_the_vm_type_is_normalised(self):
        rows = npr.shape([_row(vm_type="EC2")])
        self.assertEqual(rows[0]["vm_type"], "ec2")

    def test_a_record_without_a_vm_type_is_kept_as_unknown(self):
        # Records written before the probe emitted VM_TYPE must still appear;
        # dropping them would erase the history the comparison is read on.
        rows = npr.shape([_row()])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["vm_type"], "unknown")
