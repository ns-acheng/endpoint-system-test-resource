"""The Interop Test Lab network-performance page (/interop).

The release report answers "did this release pass"; this page answers "what did
the network do under product X with client Y". That question has two shapes,
and the page gives each its own panel:

  * Comparison — one bar per interop combination x transport, using the newest
    run of each, sorted, with a min-max whisker. This is the question the data
    can answer today: sixteen combinations measured once each are a
    cross-section, not a time series.
  * Trend — a line per series, but ONLY for series measured at least twice, on
    a real time axis with no gap spanning. A single point is not a trend, and
    connecting one run to the next across sixteen other combinations is what
    made the old all-in-one chart unreadable.

A metric selector (bulk / steered / new connection) drives both panels and the
table's delta column, so the page shows one unit at a time instead of three
interleaved charts.

Data comes from net_perf_run / net_perf_measurement (net_perf_ingest.py). One
row per (run, transport); each metric carries its min/max/n, so a bar is never
a bare average.

The page is self-contained: rows are embedded as JSON and every control
filters in the browser. That keeps the server work to one query per cache
period and makes the controls feel like a dashboard rather than a form.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dbconn  # noqa: E402
import report  # noqa: E402

# One row per (run, transport) with its three headline numbers and the spread of
# each. FILTER + max() because a measurement is one row per metric.
_QUERY = """
SELECT npr.id,
       npr.run_id,
       upper(npr.transport)                                            AS transport,
       npr.interop_combo,
       npr.interop_title,
       npr.fingerprint->>'VENDORS'                                     AS vendors,
       -- MDE is not a vendor the probe can see in VENDORS; the Sense
       -- service is what says whether the sensor was actually onboarded.
       npr.fingerprint->>'SENSE'                                       AS sense,
       -- What RSC was while the samples ran: RSC_APPLIED when the probe
       -- forced it, otherwise the operational state. This is the variable the
       -- MDE escalation (CareFIRST case 00671102) turns on.
       npr.fingerprint->>'RSC_APPLIED'                                 AS rsc_applied,
       npr.fingerprint->>'RSC_OPERATIONAL'                             AS rsc_operational,
       npr.fingerprint->>'CLIENT_VERSION'                              AS client,
       npr.fingerprint->>'CLIENT_CONFIG'                               AS client_config,
       -- Which kind of target took the measurement (see the probe's VM_TYPE):
       -- an EC2 instance and the lab W11-INTEROP box are both "a Windows VM"
       -- and the reason to prefer one is exactly the comparison this column
       -- makes possible. Records written before the field existed read as
       -- 'unknown' rather than being dropped.
       npr.fingerprint->>'VM_TYPE'                                     AS vm_type,
       r.label                                                         AS release,
       npr.jenkins_build                                               AS build,
       npr.jenkins_job                                                 AS jenkins_job,
       npr.recorded_at,
       max(m.value)     FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk,
       max(m.min_value) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_min,
       max(m.max_value) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_max,
       max(m.samples_n) FILTER (WHERE m.path='bypassed' AND m.metric='median_mibs') AS bulk_n,
       -- probe='bulk' as well as path: the upload probe stores its number on
       -- path='steered' too, and max() would then pick whichever is larger.
       max(m.value)     FILTER (WHERE m.path='steered' AND m.probe='bulk' AND m.metric='median_mibs') AS steered,
       max(m.min_value) FILTER (WHERE m.path='steered' AND m.probe='bulk' AND m.metric='median_mibs') AS steered_min,
       max(m.max_value) FILTER (WHERE m.path='steered' AND m.probe='bulk' AND m.metric='median_mibs') AS steered_max,
       -- Upload through the tunnel (a PUT). A lane with no PUT target has no
       -- row here: NULL is "not measured", never zero.
       max(m.value)     FILTER (WHERE m.probe='upload' AND m.metric='median_mibs') AS upload,
       max(m.min_value) FILTER (WHERE m.probe='upload' AND m.metric='median_mibs') AS upload_min,
       max(m.max_value) FILTER (WHERE m.probe='upload' AND m.metric='median_mibs') AS upload_max,
       max(m.samples_n) FILTER (WHERE m.probe='upload' AND m.metric='median_mibs') AS upload_n,
       max(m.value)     FILTER (WHERE m.probe='short' AND m.metric='newconn_ms_per_req') AS newconn,
       max(m.min_value) FILTER (WHERE m.probe='short' AND m.metric='newconn_ms_per_req') AS newconn_min,
       max(m.max_value) FILTER (WHERE m.probe='short' AND m.metric='newconn_ms_per_req') AS newconn_max
FROM net_perf_run npr
LEFT JOIN net_perf_measurement m ON m.net_perf_run_id = npr.id
LEFT JOIN release r ON r.id = npr.release_id
WHERE (npr.interop_combo IS NOT NULL AND btrim(npr.interop_combo) <> '')
   OR (npr.interop_title IS NOT NULL AND btrim(npr.interop_title) <> '')
GROUP BY npr.id, r.label, npr.jenkins_build, npr.jenkins_job
ORDER BY npr.recorded_at ASC, npr.run_id ASC, npr.transport ASC
"""


def load_rows():
    """Every measurement, oldest first. Raises when the table is not migrated."""
    conn = dbconn.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('net_perf_run')")
            if not cur.fetchone()[0]:
                return []
            cur.execute(_QUERY)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        conn.close()


# The lane's titles abbreviate the stack ("U+S+FW") because they were written
# for a one-line Jenkins field. The page spells them out: an abbreviation that
# needs a legend is not a label.
_STACK_NAMES = {
    "U": "Umbrella",
    "S": "Squid",
    "F": "FortiClient",
    "FW": "Firewall",
    "GSA": "Global Secure Access",
    "CITRIX": "Citrix",
    "CP": "Checkpoint",
    # The slots abbreviate these two in the stack part and spell them out in
    # the AV part, which made the product filter list "GP" and "GlobalProtect"
    # as different products.
    "GP": "GlobalProtect",
    "S1": "SentinelOne",
    # The AWS slots spell out what the lab slots abbreviate ("Interop Windows /
    # Cisco Umbrella" vs "Interop U / ..."). Both spellings are the same
    # product, and listing them apart gave the filter, the legend and the
    # ranking two of each -- with the spelled-out one never matching the
    # abbreviation when a combination was compared.
    "CISCO UMBRELLA": "Umbrella",
    "SQUID PROXY": "Squid",
}
# Products that can follow the stack. Used to tell the AV part from the stack
# when the lane joined them with " + " instead of " / " (the AWS slots do).
_AV_NAMES = {
    "crowdstrike", "symantec", "trend micro", "trendmicro", "windows defender",
    "defender", "cylance", "sentinelone", "carbon black", "carbonblack",
    "mde", "microsoft defender for endpoint", "defender for endpoint",
    "(no av)", "no av",
}
# A combination with no usable title still needs a readable name.
_COMBO_NAMES = {"globalprotect": "GlobalProtect"}

# What the page calls each product. The lane titles say "Windows Defender"
# (older slots just "Defender"); MDAV is the product's own short name, and it
# keeps the antivirus from reading as MDE -- a different product on the same
# engine (see the SENSE handling in shape()).
_AV_DISPLAY = {
    "windows defender": "MDAV",
    "defender": "MDAV",
    "mde": "MDE",
}

# The declared AV -> the id the probe's VENDORS field uses. Only products the
# probe can actually see are listed: Windows Defender ships with Windows and
# has no service or install path to find, so its absence proves nothing. MDE is
# the same blind spot -- it is the built-in Defender sensor, and the probe's
# VENDORS field came back "none" on a machine with MDE onboarded (build 1488),
# which made the page rename the AV-only MDE run to "no AV". A product the
# probe cannot see must not be treated as a product that is missing.
_AV_VENDOR_IDS = {
    "CrowdStrike": "crowdstrike",
    "Cylance": "cylance",
    "SentinelOne": "sentinelone",
    "Symantec": "symantec",
    "Trend Micro": "trendmicro",
    "Carbon Black": "carbonblack",
}


def _av_present(av, vendors):
    """Whether the probe found the declared AV: True/False, or None if unknown.

    ``vendors`` is the probe's list of the products actually on the VM. When the
    lane declared an AV the probe can see and it is not in that list, the
    measurement was taken without it and the honest name is the stack alone --
    build 1451 declared SentinelOne, found nothing, and the page said
    "Umbrella + Squid · SentinelOne ⚠ not detected", which is a fact about the
    lane's intent, not about the result. A blind spot (Defender) or an older
    record without the field returns None: neither absence is evidence.
    """
    want = _AV_VENDOR_IDS.get(av)
    if not want or not vendors:
        return None
    return want in {v.strip().lower() for v in vendors.split(",")}


def _split_stack_av(text):
    """Split "U+S+FW / Symantec" and "Citrix+FW + CrowdStrike" the same way.

    The lane writes the AV after " / " in most slots and after " + " in the AWS
    ones, and "+" is also the stack separator, so scan separators from the
    right and take the first one whose right-hand side is a known AV product.
    """
    seps = [i for i, ch in enumerate(text) if ch in "/+"]
    for i in reversed(seps):
        right = text[i + 1:].strip()
        if right.lower() in _AV_NAMES:
            return text[:i].strip(), right
    return text.strip(), ""


def _parts(title, combo):
    """(stack, av) display parts for one title; ``av`` is "" when none is named.

    "Interop U+S+FW / Symantec"      -> ("Umbrella + Squid + Firewall", "Symantec")
    "Interop AWS / Citrix+FW + CrowdStrike"
                                     -> ("Citrix + Firewall", "CrowdStrike")
    "Interop U+GSA / (no AV)"        -> ("Umbrella + Global Secure Access", "no AV")
    "trial_globalprotect_w11kenmin"  -> ("GlobalProtect", "")

    "AWS" is the slot's environment, not an interop product, so it is dropped.
    Three AWS slots put the platform there instead ("Interop Windows /
    SentinelOne"); it is dropped the same way, or "Windows" becomes a product
    that no run can be compared on.
    """
    if combo == "baseline":
        # The pre-run's stack-only control, recorded on the same build as the
        # slot's measurement; it has no AV and no lane title.
        return "Baseline (stack only)", ""
    text = (title or "").strip()
    if not text or text.lower().startswith("trial"):
        return _COMBO_NAMES.get(combo, combo), ""
    text = re.sub(r"^Interop\s+", "", text, flags=re.I)
    text = re.sub(r"^AWS\s*/\s*", "", text, flags=re.I)
    text = re.sub(r"^(Windows|Mac|macOS|Linux)\s*/\s*", "", text, flags=re.I)
    # Two suffixes can follow the product and they can follow EACH OTHER:
    # "... MDE (A1: RSC on) on sys3". Strip whichever is last, then look again.
    #   * a parenthetical note -- "(A1: RSC on)". "(no AV)" IS the AV marker,
    #     so it survives.
    #   * the host a hand-triggered run names ("... CP only on sys3"); only
    #     when the token carries a digit, so "on-prem" is left alone.
    for _ in range(3):
        before = text
        text = re.sub(r"\s*\((?!no\s*av\))[^)]*\)\s*$", "", text, flags=re.I).strip()
        text = re.sub(r"\s+on\s+(?=\S*\d)\S+$", "", text, flags=re.I).strip()
        if text == before:
            break
    stack, av = _split_stack_av(text)
    def _name(tok):
        # "CP only" is the CP lane's own spelling; the " only" is not a product.
        base = re.sub(r"\s+only$", "", tok.strip(), flags=re.I)
        return _STACK_NAMES.get(base.upper(), base)

    stack = " + ".join(_name(tok) for tok in stack.split("+") if tok.strip())
    if av.lower() in ("(no av)", "no av"):
        av = "no AV"
    else:
        av = _AV_DISPLAY.get(av.lower(), av)
    return stack, av


# Stack tokens that are lane spellings rather than products.
_NON_PRODUCTS = {"", "only", "av-only", "av only", "stack only", "baseline"}


def products_of(stack, av):
    """The products one combination is made of, for the product filter.

    The filter lists products, not combinations: "CP + Firewall · CrowdStrike"
    is three products, and picking CP has to show every run CP appears in --
    otherwise the only way to look at CP is to know which of its combinations
    were run and tick each one.
    """
    out = []
    for token in stack.split("+"):
        token = re.sub(r"\s+only$", "", token.strip(), flags=re.I)
        if token.lower() in _NON_PRODUCTS or token.lower().startswith("baseline"):
            continue
        out.append(token)
    if av and av.lower() != "no av":
        out.append(av)
    seen, unique = set(), []
    for name in out:
        if name not in seen:
            seen.add(name)
            unique.append(name)
    if not unique:
        # A run whose declared AV the probe could not find is filed as "the
        # stack alone" -- and an AV-only lane then has no product at all, so
        # the product filter could never reach it (combo_av_only+cylance and
        # +carbonblack sat invisible). "no AV" is the product there, the same
        # bucket the Overview already uses.
        return ["no AV"]
    return unique


def display_name(title, combo):
    """The readable name for one combination. Pure, so the tests need no DB."""
    stack, av = _parts(title, combo)
    return stack + (" · " + av if av else "")


def _state_of(combo):
    """Which machine state the run measured: the axis that was confusing.

    Three states, and every run belongs to exactly one:
      none            no client, no interop product (no tunnel exists)
      client only     the client, no interop product (the control)
      client + interop  both
    "client only" is a STATE, not a path: that run still measures both a
    steered and a bypassed number.
    """
    if combo == "baseline":
        return "client only"
    if "noclient" in (combo or ""):
        return "none"
    return "client + interop"


def _rsc_state(applied, operational):
    """'on' / 'off' / '' for one run, from what the probe recorded.

    ``RSC_APPLIED`` is what the probe forced (only present when it forced
    something); otherwise the NIC's operational state is the answer. Empty
    means the record predates the field -- unknown is not "on".
    """
    value = (applied or "").strip().lower()
    if value in ("on", "off"):
        return value
    op = (operational or "").strip().lower()
    if op == "true":
        return "on"
    if op == "false":
        return "off"
    return ""


def _platform_of(job):
    """WIN / MAC / LINUX from the Jenkins job path stored on the run.

    The records carry no platform field: the mac probe's fingerprint differs
    (RSC / Defender read n/a), but a hand run could look the same, and the
    report must not guess from a fingerprint. The job path is what the lane IS
    -- ``PROD/GRS-INTEROP`` is the Windows rotation, ``PROD/GRS-INTEROP-MAC``
    the mac one, and a future Linux lane gets its own path. The ingest already
    stores it (``jenkins_job``) for dedupe, so this needs no schema change.
    """
    j = (job or "").upper()
    if "INTEROP-MAC" in j:
        return "MAC"
    if "INTEROP-LINUX" in j:
        return "LINUX"
    if "INTEROP" in j:
        return "WIN"
    return "UNKNOWN"


def shape(rows):
    """DB rows -> the JSON the page embeds. Pure, so the tests need no DB.

    ``combo`` falls back to the title. A row with neither is DROPPED: it was
    measured before the interop combination field existed, so it cannot say
    which product pair it belongs to, and on this page a number without that
    pair is noise (the release report does not show it either). The row stays
    in the DB.

    ``title`` is the lane's own human-readable label ("Interop U+S+FW /
    Symantec"). The page prefers it over the internal ``combo`` id and keeps
    the id only as the fallback, because ``combo`` is not unique: the same
    ``stack_only+gsa`` value covers two different stacks today, so grouping on
    the id alone would draw one line through two configurations.
    """
    out = []
    for row in rows:
        ts = row.get("recorded_at")
        combo = (row.get("interop_combo") or "").strip() or (row.get("interop_title") or "").strip()
        if not combo:
            continue
        stack, av = _parts(row.get("interop_title"), combo)
        vendors = (row.get("vendors") or "").strip()
        if _av_present(av, vendors) is False:
            # The number was taken without the declared product; name it after
            # the machine that produced it.
            av = ""
        # MDE and Defender Antivirus are different products on the same engine:
        # Defender AV ships with Windows, MDE is the Sense sensor plus a tenant
        # policy. The title says what the lane meant to test; SENSE says what
        # was onboarded while the number was taken (build 1487, Defender AV:
        # SENSE=Stopped; build 1488, MDE: SENSE=Running). When the two
        # disagree, name the row after what it measured -- in both directions,
        # so a Defender AV run that had MDE on is not filed as Defender alone
        # and an MDE run whose sensor never started is not filed as MDE.
        sense = (row.get("sense") or "").strip().lower()
        mde = True if sense == "running" else False if sense == "stopped" else None
        if av == "MDE" and mde is False:
            av = "MDE (sensor not running)"
        elif av == "MDAV" and mde is True:
            av = "MDAV + MDE"
        out.append(
            {
                "run": row.get("run_id") or "",
                "ts": ts.isoformat() if ts else None,
                "label": ts.strftime("%m-%d %H:%M") if ts else "",
                "transport": (row.get("transport") or "").upper(),
                "platform": _platform_of(row.get("jenkins_job")),
                "combo": combo,
                "title": (row.get("interop_title") or "").strip(),
                "name": stack + (" · " + av if av else ""),
                "av": av,
                "state": _state_of(combo),
                "products": [] if combo == "baseline" else products_of(stack, av),
                "rsc": _rsc_state(row.get("rsc_applied"), row.get("rsc_operational")),
                "vendors": vendors,
                "mde": mde,
                "vm_type": (row.get("vm_type") or "unknown").lower(),
                "client": row.get("client") or "unknown",
                "config": row.get("client_config") or "",
                "release": row.get("release") or "",
                "build": row.get("build"),
                "bulk": row.get("bulk"),
                "bulk_min": row.get("bulk_min"),
                "bulk_max": row.get("bulk_max"),
                "n": row.get("bulk_n"),
                "steered": row.get("steered"),
                "steered_min": row.get("steered_min"),
                "steered_max": row.get("steered_max"),
                # Upload through the tunnel. None when the lane has no PUT
                # target: a missing upload is not a zero.
                "upload": row.get("upload"),
                "upload_min": row.get("upload_min"),
                "upload_max": row.get("upload_max"),
                "newconn": row.get("newconn"),
                "newconn_min": row.get("newconn_min"),
                "newconn_max": row.get("newconn_max"),
            }
        )
    return out


def _json(rows):
    """Embed-safe JSON: a ``</script>`` inside a string must not end the block."""
    return json.dumps(rows, separators=(",", ":")).replace("</", "<\\/")


_CSS = """
.ip-hero{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:18px 0 10px}
.ip-hero h1{margin:0;font-size:26px;letter-spacing:-.01em}
.ip-hero .sub{color:var(--muted);font-size:13px;max-width:78ch}
.ip-hero .dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--pass);margin-right:6px;vertical-align:middle}
.ip-bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:var(--card);border:1px solid var(--border);border-radius:10px;padding:10px 12px;margin-bottom:14px}
.ip-seg{display:inline-flex;border:1px solid var(--border);border-radius:7px;overflow:hidden}
.ip-seg button{background:transparent;color:var(--muted);border:0;padding:5px 11px;font:inherit;font-size:12px;cursor:pointer}
.ip-seg button+button{border-left:1px solid var(--border)}
.ip-seg button.on{background:rgba(87,148,242,.18);color:#cfe3ff}
.ip-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.ip-head h2{margin:0}
.ip-head .sub{margin-left:auto}
.ip-answer{font-size:18px;font-weight:700;letter-spacing:-.01em}
.ip-answer.good{color:var(--pass)}.ip-answer.warn{color:var(--warn)}.ip-answer.bad{color:var(--fail)}.ip-answer.unknown{color:var(--muted)}
.ip-verdict{font-size:12px}
.ip-verdict.good{color:var(--pass)}.ip-verdict.warn{color:var(--warn)}.ip-verdict.bad{color:var(--fail)}.ip-verdict.unknown{color:var(--muted)}
.ip-row{cursor:pointer}
.ip-row:hover td{background:rgba(255,255,255,.03)}
.ip-evidence td{padding:10px 14px;background:rgba(255,255,255,.02);font-size:12.5px;line-height:1.9;color:var(--muted)}
.ip-evidence b{color:var(--fg);font-weight:600}
.ip-dd{position:relative}
.ip-dd summary{list-style:none;cursor:pointer;border:1px solid var(--border);border-radius:7px;padding:5px 11px;font-size:12px;color:var(--muted);background:var(--card2)}
.ip-dd summary::-webkit-details-marker{display:none}
.ip-dd summary.warn{color:#f2495c;border-color:rgba(242,73,92,.5)}
.ip-dd .menu{position:absolute;z-index:20;top:calc(100% + 6px);left:0;min-width:260px;max-width:560px;max-height:320px;overflow:auto;background:var(--card2);border:1px solid var(--border);border-radius:8px;padding:8px;box-shadow:0 10px 30px rgba(0,0,0,.5)}
.ip-dd label{display:flex;gap:8px;align-items:center;font-size:12px;color:var(--fg);padding:4px 6px;border-radius:5px;cursor:pointer;white-space:nowrap}
.ip-dd label:hover{background:rgba(255,255,255,.04)}
.ip-dd input{accent-color:#5794f2}
.ip-dd .only{margin-left:auto;border:1px solid var(--border);border-radius:5px;background:transparent;color:var(--muted);font-size:10px;padding:1px 6px;cursor:pointer;opacity:0}
.ip-dd label:hover .only{opacity:1}
.ip-dd .only:hover{color:var(--fg);border-color:#5794f2}
.ip-spacer{flex:1}
.ip-btn{background:transparent;border:1px solid var(--border);border-radius:7px;color:var(--muted);padding:5px 11px;font:inherit;font-size:12px;cursor:pointer}
.ip-btn:hover{color:var(--fg);border-color:rgba(255,255,255,.2)}
.ip-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:14px}
@media(max-width:760px){.ip-stats{grid-template-columns:repeat(2,minmax(0,1fr))}}
.ip-stat{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px}
.ip-stat .k{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.ip-stat .v{font-size:24px;font-weight:650;margin-top:2px;font-variant-numeric:tabular-nums}
.ip-stat .s{font-size:11px;color:var(--muted);margin-top:2px}
.ip-grid{display:grid;grid-template-columns:1fr;gap:14px;margin-bottom:14px}
.ip-panel{background:var(--card);border:1px solid var(--border);border-radius:10px;padding:12px 14px 10px}
.ip-panel h2{font-size:13px;font-weight:600;color:var(--fg);margin:0 0 8px;letter-spacing:.01em}
.ip-panel h2 span{color:var(--muted);font-weight:400;margin-left:8px;font-size:11px}
.ip-chart{position:relative;height:320px}
.ip-chart.rank{height:320px}
.ip-chart canvas{max-width:100%}
.ip-charts2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.ip-charts2.one{grid-template-columns:1fr}
@media(max-width:900px){.ip-charts2{grid-template-columns:1fr}}
.ip-chart-cap{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin:0 0 4px}
.ip-legend{display:flex;gap:16px;align-items:center;font-size:11px;color:var(--muted);margin:-2px 0 8px}
.ip-legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px;vertical-align:-1px}
.ip-legend .dash i{width:16px;height:0;border-top:2px dashed #ff9830;border-radius:0}
.ip-note{color:var(--muted);font-size:12px;padding:10px 2px}
.ip-sub{color:var(--muted);font-size:11px}
.ip-delta{font-variant-numeric:tabular-nums}
.ip-delta.good{color:var(--pass)}
.ip-delta.bad{color:var(--fail)}
.ip-table-wrap{overflow-x:auto}
.ip-table{width:100%;border-collapse:collapse;font-size:12px}
.ip-table th{position:sticky;top:0;background:var(--card);color:var(--muted);text-align:left;font-weight:500;padding:7px 9px;border-bottom:1px solid var(--border);white-space:nowrap}
.ip-table td{padding:6px 9px;border-bottom:1px solid rgba(255,255,255,.04);white-space:nowrap}
.ip-table .ip-name{display:inline-block;max-width:260px;white-space:normal;line-height:1.3}
.ip-missing{display:block;font-size:10px;line-height:1.4;margin-top:1px;color:var(--warn)}
.ip-fast{font-size:9px;letter-spacing:.02em;color:var(--warn);border:1px solid rgba(255,200,0,.35);border-radius:4px;padding:0 3px;margin-left:3px;vertical-align:1px}
.ip-impact td,.ip-impact th{padding:5px 9px}
.ip-mini{display:inline-block;width:90px;height:6px;background:rgba(255,255,255,.08);border-radius:3px;margin-right:8px;vertical-align:middle;overflow:hidden}
.ip-mini i{display:block;height:100%;border-radius:3px;background:#5794f2}
.ip-mini i.warn{background:var(--warn)}
.ip-mini i.bad{background:var(--fail)}
.ip-spark{display:block;margin-top:1px}
.ip-sum{cursor:pointer;color:var(--fg);font-size:14px;font-weight:600;list-style:none}
.ip-sum::-webkit-details-marker{display:none}
.ip-sum::before{content:'▸ ';color:var(--muted)}
details[open] > .ip-sum::before{content:'▾ '}
.ip-table tr:hover td{background:rgba(255,255,255,.03)}
.ip-empty{color:var(--muted);font-size:13px;padding:18px 4px}
.ip-foot{color:var(--muted);font-size:11px;margin:6px 2px 16px}
"""

# A build's client-only control only controls for the products if the LAN path
# ran at the same speed for both passes. Build 1446 measured 928 MiB/s on the
# product pass against 542 on its own control 95 minutes earlier -- the sink's
# access log shows every 2 GiB download taking 2 s instead of 4 s -- so its
# share-basis retention read 48% for no product reason. Past this much the pair
# is a path anomaly: the value is left out rather than shown as a product
# effect. The tunnel-based "Retained" metric does not need this guard.
PATH_ANOMALY_PCT = 10

# The LAN path has two states: normally ~500-600 MiB/s, and on some builds
# 900-1270 for no product reason (14 of 80 builds on 2026-12-14, across every
# AV). A value at or above this is marked "fast LAN" so it reads
# as the path's state, not as a product result. See
# docs/net_perf_harness.md in the GRS repo for the sink-log evidence.
FAST_PATH_MIBS = 800

_JS = r"""
const ROWS = __ROWS__;
const PATH_ANOMALY_PCT = __PATH_ANOMALY_PCT__;
const FAST_PATH_MIBS = __FAST_PATH_MIBS__;
const ALL = 'all';
const COL = {TLS:'#5794f2', DTLS:'#ff9830'};
const METRICS = {
  bulk:    {name:'LAN direct',          short:'LAN direct', unit:'MiB/s', digits:1},
  steered: {name:'Through client tunnel', short:'Through client', unit:'MiB/s', digits:1},
  share:   {name:'Tunnel share',        short:'Tunnel share', unit:'% of LAN direct', digits:1},
  vssteer: {name:'Throughput retained', short:'Retained', unit:'% of client only', digits:1},
  /* Upload is its own probe and its own question: a product can leave the
     download untouched and still halve a PUT (a filter that inspects the
     request body, or TLS-in-TLS), so it gets its own absolute and its own
     retained number. Lanes with no PUT target simply have neither. */
  upload:  {name:'Upload throughput',   short:'Upload', unit:'MiB/s', digits:1},
  vsupload:{name:'Upload retained',     short:'Upload retained', unit:'% of client only', digits:1},
  vsbase:  {name:'Retained (share basis)', short:'Retained (share)', unit:'% of client only', digits:1},
  newconn: {name:'New-connection cost', short:'New conn', unit:'ms',    digits:2},
};

/* The stack-only control: the pre-run records combo "baseline" on the same
   build and transport, before the interop products are installed. Pair on the
   Jenkins build, not the run_id (the baseline has its own run_id so it cannot
   replace the product row). */
/* A run and its control share a record id ("...152119" / "...152119-baseline").
   Keying on the BUILD number looked right while every record came from the
   pipeline -- but a manually ingested record has no build number, so every
   such run was compared against whichever null-build baseline landed last
   (a different VM, a different day). That is why a Citrix run could read
   143% of "client only": it was 143% of somebody else's control. */
const runKey = r => (r.run || '').replace(/-baseline$/, '');
const BASELINES = new Map();
ROWS.forEach(r => {
  if (r.combo === 'baseline') BASELINES.set(runKey(r) + '|' + r.transport, r);
});
/* Until the pre-run has produced one baseline, the metric would only ever be
   empty; keep it out of the selector rather than offer a dead control. */
if (BASELINES.size === 0) {
  document.querySelectorAll('#segMetric [data-v="vssteer"]').forEach(b => { b.hidden = true; });
}

/* The harness measures two paths in the same run: LAN direct (the client
   bypasses the private sink) and through the client tunnel. The control is
   the client-only run: the same machine and transport, measured minutes
   before the interop products were installed.

   Retained compares the tunnel numbers, not the LAN-direct ones. The LAN path
   has two states (500-600 normally, 900-1270 on some builds) and the share
   ratios inherit that noise: p10-p90 of the share ratio is 54-171%, against
   76-111% for the tunnel ratio. The share-basis metric keeps the old guard:
   past PATH_ANOMALY_PCT the pair is a path anomaly, not a result, and the
   value is left out. */
const baselineOf = r => BASELINES.get(runKey(r) + '|' + r.transport);
function pathAnomaly(r) {
  if (r.combo === 'baseline') return false;
  const b = baselineOf(r);
  if (!b || !b.bulk || !r.bulk) return false;
  return Math.abs(r.bulk / b.bulk - 1) * 100 > PATH_ANOMALY_PCT;
}
/* The LAN path has two states: normally ~500-600 MiB/s, and on some builds
   900-1270 for no product reason (14 of 80 builds, across every AV). Mark the
   fast ones so a number twice the usual size reads as the path's state, not as
   a product result. */
function isFastPath(r) {
  return r.bulk !== null && r.bulk !== undefined && r.bulk >= FAST_PATH_MIBS;
}
function fastPathHtml(r) {
  return isFastPath(r) ? ' <span class="ip-fast">fast LAN</span>' : '';
}
function valueOf(r, metric) {
  if (metric === 'share') {
    if (!r.bulk || r.steered === null || r.steered === undefined) return null;
    return r.steered / r.bulk * 100;
  }
  if (metric === 'vssteer') {
    /* The product's cost on the path the client processes: the same build's
       stack-only control measured that path minutes before the products were
       installed. Steered is stable across days and across the bulk fast/slow
       state (p10-p90 of the ratio 76-111%, against 54-171% for the share
       version), so this needs no path-anomaly guard. */
    if (r.combo === 'baseline') return 100;
    const b = baselineOf(r);
    if (!b || !b.steered || r.steered === null || r.steered === undefined) return null;
    return r.steered / b.steered * 100;
  }
  if (metric === 'vsupload') {
    /* Upload against the same build's client-only control, the way the
       download is compared. A product can leave the download alone and still
       halve a PUT, so this is its own ratio, not a re-reading of the
       download's. No upload on either side means no ratio -- never 100%. */
    if (r.combo === 'baseline') return 100;
    const b = baselineOf(r);
    if (!b || !b.upload || r.upload === null || r.upload === undefined) return null;
    return r.upload / b.upload * 100;
  }
  if (metric === 'vsbase') {
    if (r.combo === 'baseline') return 100;
    const b = baselineOf(r);
    if (!b || !b.bulk || !b.steered || !r.bulk || r.steered === null || r.steered === undefined) return null;
    if (pathAnomaly(r)) return null;
    return (r.steered / r.bulk) / (b.steered / b.bulk) * 100;
  }
  return r[metric];
}

/* The server already resolved the readable name ("Umbrella + Squid + Firewall
   · Symantec") from the lane title; the combo id is only the fallback. */
const keyOf = r => r.name || r.combo;
const seriesKey = r => keyOf(r) + '|' + r.transport;

const SERIES = [...new Set(ROWS.map(keyOf))].sort();
/* The filter lists products, not combinations (see products_of). */
const PRODUCTS = [...new Set(ROWS.flatMap(r => r.products || []))].sort();
/* RSC is a condition, not a product: a run measured with RSC off is a
   different experiment from one with it on, and the page has to say which. */
const STATE_VALUES = ['none', 'client only', 'client + interop'];
const STATE_LABEL = {'none': 'none', 'client only': 'client only', 'client + interop': 'client + interop'};
const RSC_STATES = ['on', 'off', ''];
const RSC_LABEL = {'on': 'on', 'off': 'off', '': 'unknown'};
const CLIENTS = [...new Set(ROWS.map(r => r.client))].sort();
/* '' is a real value here: a run with no release label (a manual measurement,
   an old record) was silently hidden the moment any release was selected --
   the manual RSC A/B disappeared from the page for exactly that reason. List
   it as "(no release)" and let it be toggled like any other. */
const RELEASE_LABEL = {'': '(no release)'};
const RELEASES = [...new Set(ROWS.map(r => r.release || ''))].sort().reverse();
/* Which kind of target took each measurement: 'ec2' or 'lab'. Kept as its own
   filter so "does the cloud box measure better than the lab VM" is one click
   rather than a hand-filtered export. */
const VM_TYPES = [...new Set(ROWS.map(r => r.vm_type || 'unknown'))].sort();
/* Defaults: throughput retained through the client over the last 30 days.
   That is the question this page exists to answer -- which combination costs
   throughput -- and the tunnel path is the stable half of the pair (see
   valueOf). */
/* ym is the Every-run panel's Y axis: the download's retained throughput or
   the upload's. Both read as "% of client only" against the same run's
   control, so the quadrant line at 85% means the same thing in both. */
const state = {days: '30', transport: ALL, metric: 'vssteer', platform: ALL, scope: 'all', ym: 'vssteer',
               products: new Set(PRODUCTS), states: new Set(STATE_VALUES), rsc: new Set(RSC_STATES),
               clients: new Set(CLIENTS), releases: new Set(RELEASES),
               vmTypes: new Set(VM_TYPES)};
const charts = {};

/* One stable hue per combination; the transport is carried by colour and, in
   the trend, by dash + point shape. 47 degrees a step keeps 16 combinations
   apart (47 and 360 are coprime). */
function colorFor(r) {
  const i = SERIES.indexOf(keyOf(r));
  return 'hsl(' + ((i * 47 + 205) % 360) + ' 72% 60%)';
}

function withinDays(r) {
  if (state.days === ALL || !r.ts) return true;
  return (Date.now() - new Date(r.ts).getTime()) <= Number(state.days) * 86400000;
}
function filtered() {
  return ROWS.filter(r => withinDays(r)
    && (state.products.size === PRODUCTS.length || (r.products || []).some(p => state.products.has(p)))
    && state.states.has(r.state || '') && state.rsc.has(r.rsc || '') && state.clients.has(r.client)
    && state.vmTypes.has(r.vm_type || 'unknown')
    && (state.releases.size === 0 || state.releases.has(r.release))
    && (state.transport === ALL || r.transport === state.transport)
    && (state.platform === ALL || r.platform === state.platform)
    /* "Single product" answers "what does one product cost" without the rest
       of a combination in the way: a composite's number cannot be attributed
       to one of its members (Checkpoint + Firewall + CrowdStrike at 38% says
       nothing about CrowdStrike alone, which is 80%). The client-only controls
       stay in view: they are what every single-product row is measured
       against, not a combination. */
    && (state.scope === 'all' || r.state === 'client only' || (r.products || []).length === 1));
}

/* ISO strings only sort chronologically when the offsets agree; parse instead,
   so a row recorded in another offset cannot land in the wrong order. */
const tsOf = r => Date.parse(r.ts);

/* seriesKey -> rows of that series, oldest first. */
function groupsOf(rows) {
  const g = new Map();
  rows.forEach(r => {
    if (!r.ts) return;
    const k = seriesKey(r);
    if (!g.has(k)) g.set(k, []);
    g.get(k).push(r);
  });
  g.forEach(a => a.sort((x, y) => tsOf(x) - tsOf(y)));
  return g;
}

function deltaFor(r, groups, metric) {
  const a = groups.get(seriesKey(r));
  if (!a) return null;
  const i = a.indexOf(r);
  if (i <= 0) return null;
  const prev = valueOf(a[i - 1], metric), cur = valueOf(r, metric);
  if (prev === null || prev === undefined || !prev || cur === null || cur === undefined) return null;
  return (cur - prev) / prev * 100;
}

function fmt(v, digits) { return v === null || v === undefined ? '—' : Number(v).toFixed(digits); }
const esc = v => String(v).replace(/[<>&"]/g, s => ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;'}[s]));

/* Whiskers for the ranking bars: the min-max of the samples inside that run,
   drawn behind the bar. No plugin dependency, and only when the metric has a
   range in the row. */
const whiskerPlugin = {
  id: 'whisker',
  afterDatasetsDraw(chart) {
    const ds = chart.data.datasets[0];
    if (!ds || !ds.minMax) return;
    const meta = chart.getDatasetMeta(0);
    const xScale = chart.scales.x;
    const ctx = chart.ctx;
    ctx.save();
    ctx.strokeStyle = 'rgba(240,244,255,.6)';
    ctx.lineWidth = 1.2;
    ds.minMax.forEach((mm, i) => {
      if (!mm || !meta.data[i]) return;
      const y = meta.data[i].y;
      const x1 = xScale.getPixelForValue(mm[0]);
      const x2 = xScale.getPixelForValue(mm[1]);
      ctx.beginPath(); ctx.moveTo(x1, y); ctx.lineTo(x2, y); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(x1, y - 4); ctx.lineTo(x1, y + 4); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(x2, y - 4); ctx.lineTo(x2, y + 4); ctx.stroke();
    });
    ctx.restore();
  },
};

/* Each bar is the median of the combination's last RANK_RUNS runs, not its
   newest single run. The rotation measures each combination about once a
   week, so "newest run" compares different days -- and the footnote itself
   says absolute numbers are not comparable across days. The median also
   survives one fast-path build without moving the bar. */
const RANK_RUNS = 3;
function medianOf(values) {
  const s = [...values].sort((a, b) => a - b);
  const i = Math.floor(s.length / 2);
  return s.length % 2 ? s[i] : (s[i - 1] + s[i]) / 2;
}
function rankBars(rows, metric) {
  const bars = [];
  groupsOf(rows).forEach(a => {
    const vals = a.map(r => valueOf(r, metric)).filter(v => v !== null && v !== undefined);
    if (!vals.length) return;
    const last = vals.slice(-RANK_RUNS);
    bars.push({
      r: a[a.length - 1],
      value: medianOf(last),
      n: last.length,
      lo: Math.min(...last),
      hi: Math.max(...last),
    });
  });
  bars.sort((x, y) => y.value - x.value);
  return bars;
}

function drawRank(rows) {
  const metric = state.metric, m = METRICS[metric];
  const latest = rankBars(rows, metric);

  const canvas = document.getElementById('cRank');
  const empty = document.getElementById('rankEmpty');
  empty.hidden = latest.length > 0;
  canvas.parentElement.style.display = latest.length ? '' : 'none';
  canvas.parentElement.style.height = Math.max(180, latest.length * 26 + 50) + 'px';

  const labels = latest.map(b => keyOf(b.r) + ' · ' + b.r.transport);
  const data = latest.map(b => b.value);
  const colors = latest.map(b => COL[b.r.transport] || '#94a3b8');
  const range = latest.map(b => (b.n > 1 ? [b.lo, b.hi] : null));

  const cfg = {
    type: 'bar',
    data: {labels, datasets: [{
      data, backgroundColor: colors, borderRadius: 3,
      barPercentage: .78, categoryPercentage: .92, minMax: range,
    }]},
    options: {
      indexAxis: 'y', responsive: true, maintainAspectRatio: false,
      layout: {padding: {right: 10}},
      plugins: {
        legend: {display: false},
        tooltip: {callbacks: {
          label(ctx) {
            const b = latest[ctx.dataIndex];
            return fmt(b.value, m.digits) + ' ' + m.unit +
              '  (median of ' + b.n + ' run' + (b.n > 1 ? 's' : '') + ')';
          },
          afterLabel(ctx) {
            const b = latest[ctx.dataIndex];
            const bits = [b.r.run];
            if (b.r.client) bits.push('client ' + b.r.client);
            if (b.r.release) bits.push(b.r.release);
            if (b.n > 1) bits.push('range ' + fmt(b.lo, m.digits) + '–' + fmt(b.hi, m.digits));
            if (metric === 'bulk' && b.value >= FAST_PATH_MIBS) bits.push('fast path');
            return bits.join(' · ');
          },
        }},
      },
      scales: {
        x: {beginAtZero: false, ticks: {color: '#8e9297'}, grid: {color: 'rgba(255,255,255,.06)'},
            title: {display: true, text: m.unit, color: '#8e9297'}},
        y: {reverse: false, ticks: {color: '#cbd5e1', autoSkip: false, font: {size: 11}}, grid: {display: false}},
      },
    },
    plugins: [whiskerPlugin],
  };

  if (charts.cRank) {
    charts.cRank.data = cfg.data;
    charts.cRank.options = cfg.options;
    charts.cRank.update('none');
  } else {
    charts.cRank = new Chart(canvas, cfg);
  }
}

/* One point per ISO week (Monday, UTC) instead of one per run. The rotation
   measures a combination about once a week, so a per-run line is noise; the
   weekly median, with n in the tooltip, is what the data can support. */
function weeklyBuckets(points) {
  const by = new Map();
  points.forEach(p => {
    /* Two callers: the Overview passes {ts, v}, the trend passes {x, y}.
       Reading the wrong pair yields an Invalid Date, one NaN bucket, and a
       trend that silently never draws (the 2026-12-15 page bug). */
    const t = p.ts !== undefined ? p.ts : p.x;
    const v = p.v !== undefined ? p.v : p.y;
    const d = new Date(t);
    const day = (d.getUTCDay() + 6) % 7;   // Monday = 0
    const week = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() - day);
    if (!by.has(week)) by.set(week, []);
    by.get(week).push(v);
  });
  return [...by.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([week, vals]) => ({x: week, y: medianOf(vals), n: vals.length}));
}

/* Quadrant lines + their labels, drawn over the points. Chart.js has no
   annotation plugin here on purpose: one small plugin is enough. Each chart
   passes its own median in options.plugins.quadrants.xMid. */
const quadrants = {
  id: 'quadrants',
  afterDatasetsDraw(chart) {
    const {ctx, chartArea, scales: {x, y}} = chart;
    const xv = chart.options.plugins.quadrants.xMid;
    if (xv === null || xv === undefined) return;
    ctx.save();
    ctx.strokeStyle = 'rgba(255,255,255,.16)';
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.moveTo(x.getPixelForValue(xv), chartArea.top);
    ctx.lineTo(x.getPixelForValue(xv), chartArea.bottom);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(chartArea.left, y.getPixelForValue(85));
    ctx.lineTo(chartArea.right, y.getPixelForValue(85));
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = 'rgba(148,163,184,.6)';
    ctx.font = '11px Inter, sans-serif';
    ctx.textBaseline = 'top';
    ctx.textAlign = 'left';
    ctx.fillText('slower · product costs nothing', chartArea.left + 8, chartArea.top + 6);
    ctx.textAlign = 'right';
    ctx.fillText('faster · product costs nothing', chartArea.right - 8, chartArea.top + 6);
    ctx.textBaseline = 'bottom';
    ctx.textAlign = 'left';
    ctx.fillText('slower · product costs', chartArea.left + 8, chartArea.bottom - 6);
    ctx.textAlign = 'right';
    ctx.fillText('faster · product costs', chartArea.right - 8, chartArea.bottom - 6);
    ctx.restore();
  },
};

const TRANSPORTS = ['TLS', 'DTLS'];

function drawScatter(rows) {
  /* Time on the X axis said nothing about network performance -- a
     combination runs when it runs, and nothing about the date explains a
     number. Two questions do matter, and they are independent: how fast the
     run was, and how much of that the product costs. So every run is a dot:
     X = through-client speed, Y = retained against the same run's
     client-only control. The quadrant lines sit at the median speed and at
     the ±15% noise edge -- the point where "the product costs something"
     starts.

     TLS (TCP) and DTLS (UDP) get one chart each. They are different
     transports with different throughput, and a TLS dot says nothing about a
     DTLS one, so the single plot that told them apart by circle vs triangle
     only invited a comparison the data cannot support. Each chart's median
     line is its own transport's. */
  const note = document.getElementById('trendEmpty');
  const legend = document.getElementById('trendLegend');

  const pts = [];
  const upload = state.ym === 'vsupload';
  rows.forEach(r => {
    if (r.state !== 'client + interop' || !r.ts) return;
    const kept = valueOf(r, state.ym);
    /* X follows Y: in the upload view the speed axis is the upload's own, or
       a run with a fast download and a slow upload would sit in the "faster"
       half of a chart about uploads. */
    const speed = upload ? r.upload : r.steered;
    if (kept === null || kept === undefined || speed === null || speed === undefined) return;
    /* Colour key: the AV when the run installed one, else the stack's first
       product. "no AV" is the absence of a product, not one: keying on it
       filed every stack-only run (Citrix, Squid, Umbrella, ...) under a single
       "no AV" colour, so the legend did not list what the chart contained. */
    const key = (r.av && r.av.toLowerCase() !== 'no av')
      ? r.av : ((r.products || [])[0] || 'no AV');
    pts.push({x: speed, y: kept, meta: r, product: key});
  });

  /* One product palette across both charts, so a colour means the same
     product in the TLS chart and the DTLS one. Only products that reach a
     chart are listed: a legend entry with no dot anywhere is a lie. */
  const charted = pts.filter(p => TRANSPORTS.includes(p.meta.transport));
  const products = [...new Set(charted.map(p => p.product))].sort();
  const colorOf = p => 'hsl(' + ((Math.max(0, products.indexOf(p)) * 47 + 205) % 360) + ' 72% 60%)';

  note.hidden = pts.length > 0;
  legend.hidden = products.length === 0;
  legend.innerHTML = products.map(p => '<span><i style="background:' + colorOf(p) + '"></i>' + esc(p) + '</span>').join('')
    + '<span class="ip-sub">colour = the AV, else the first stack product · hover a dot for the combination</span>';
  /* One chart left on screen (the filter picked a transport): give it the
     full width instead of half a grid. */
  const visible = TRANSPORTS.filter(t => state.transport === ALL || state.transport === t).length;
  document.getElementById('trendCharts').classList.toggle('one', visible === 1);
  TRANSPORTS.forEach(t => drawScatterOne(t, pts.filter(p => p.meta.transport === t), colorOf));

  /* A run whose transport was never recorded belongs to neither chart. Say so
     instead of dropping it without a word -- the 2026-12-20 manual probes
     left TUNNEL_PROTOCOL unset, and a dot that disappears reads as a run that
     never happened. The Measurements table below still lists them. */
  const unknown = pts.filter(p => !TRANSPORTS.includes(p.meta.transport)).length;
  const noTransport = document.getElementById('trendNoTransport');
  noTransport.hidden = unknown === 0;
  if (unknown) {
    noTransport.textContent = unknown + ' run' + (unknown === 1 ? '' : 's')
      + ' in view did not record its transport, so ' + (unknown === 1 ? 'it is' : 'they are')
      + ' in neither chart; the Measurements table below still lists '
      + (unknown === 1 ? 'it' : 'them') + '.';
  }
}

function drawScatterOne(transport, pts, colorOf) {
  const id = 'cTrend' + transport;
  const canvas = document.getElementById(id);
  const cell = document.getElementById('cellTrend' + transport);
  const empty = document.getElementById('trendEmpty' + transport);

  /* The transport filter picks the chart, not the dots: an empty DTLS panel
     while the reader asked for TLS is noise. */
  const excluded = state.transport !== ALL && state.transport !== transport;
  cell.hidden = excluded;
  if (excluded) return;

  if (!pts.length) {
    /* No chart object for an empty panel: one built while its container is
       hidden comes back at zero width. The next refresh with data builds it. */
    if (charts[id]) { charts[id].destroy(); delete charts[id]; }
    empty.textContent = state.ym === 'vsupload'
      ? 'No ' + transport + ' upload measurement in view.'
      : 'No ' + transport + ' run in view.';
    empty.hidden = false;
    canvas.parentElement.style.display = 'none';
    return;
  }
  empty.hidden = true;
  canvas.parentElement.style.display = '';

  const med = a => (a.length ? medianOf(a) : 0);
  const xMid = med(pts.map(p => p.x));

  const byProduct = new Map();
  pts.forEach(p => {
    if (!byProduct.has(p.product)) byProduct.set(p.product, []);
    byProduct.get(p.product).push(p);
  });
  const datasets = [...byProduct.entries()].map(([product, list]) => ({
    label: product,
    data: list,
    backgroundColor: colorOf(product),
    borderColor: colorOf(product),
    pointStyle: 'circle',
    pointRadius: 5, pointHoverRadius: 7, borderWidth: 1,
  }));

  const cfg = {
    type: 'scatter',
    data: {datasets},
    plugins: [quadrants],
    options: {
      responsive: true, maintainAspectRatio: false,
      interaction: {mode: 'nearest', intersect: true},
      plugins: {
        legend: {display: false},
        quadrants: {xMid},
        tooltip: {callbacks: {
          title(items) {
            const m = items[0].raw.meta;
            return m.name + ' · ' + m.transport;
          },
          label(ctx) {
            const m = ctx.raw.meta;
            return [fmt(ctx.parsed.x, 1) + ' MiB/s through the client',
                    ctx.parsed.y.toFixed(0) + '% of client only',
                    'RSC ' + (m.rsc || 'unknown')];
          },
        }},
      },
      scales: {
        x: {title: {display: true, text: state.ym === 'vsupload' ? 'upload (MiB/s)' : 'through client (MiB/s)', color: '#8e9297'},
            ticks: {color: '#8e9297'}, grid: {color: 'rgba(255,255,255,.04)'}},
        y: {title: {display: true, text: '% of client only', color: '#8e9297'},
            ticks: {color: '#8e9297'}, grid: {color: 'rgba(255,255,255,.06)'},
            suggestedMin: 0, suggestedMax: 130},
      },
    },
  };

  if (charts[id]) {
    charts[id].data = cfg.data;
    charts[id].options = cfg.options;
    charts[id].update('none');
  } else {
    charts[id] = new Chart(canvas, cfg);
  }
}

function renderStats(rows, groups) {
  /* Medians across the view, not the newest run: a single run is one
     combination on one day, which is the micro view this page is meant to
     replace. The per-product medians live in the Overview table below. */
  const runs = new Set(rows.map(r => r.run)).size;
  const tile = (valueId, subId, metric, digits) => {
    const vals = rows.map(r => r[metric]).filter(v => v !== null && v !== undefined);
    const v = document.getElementById(valueId), s = document.getElementById(subId);
    if (!vals.length) { v.textContent = '—'; s.textContent = 'no measurements'; return; }
    v.textContent = fmt(medianOf(vals), digits);
    s.textContent = 'median of ' + vals.length + ' measurements in view';
  };
  tile('stBulk', 'stBulkSub', 'bulk', 1);
  tile('stSteer', 'stSteerSub', 'steered', 1);
  tile('stUp', 'stUpSub', 'upload', 1);
  tile('stConn', 'stConnSub', 'newconn', 2);

  document.getElementById('stRuns').textContent = runs;
  document.getElementById('stRunsSub').textContent = rows.length + ' measurements';
}

/* The product's cost, aggregated per AV product: median of (steered with the
   product / steered of the same build's stack-only control). One row per
   product, worst first, so "which combination costs throughput" is the top of
   this table. Steered is the stable half of the pair, which is why the rows do
   not need the bulk path-anomaly guard. */
/* One row per AV product with the three headline numbers side by side, so the
   macro comparison is one screen: medians of LAN direct, through the client,
   and the retention against the same build's client-only control. Sorted by
   retention, worst first -- "which product costs throughput" is the top row. */
/* The stack is the name before the " · ": "Umbrella + Squid · CrowdStrike". */
const stackOf = r => (r.name || '').split(' · ')[0].trim();

function overviewRows(rows) {
  /* Rows split by release when the view carries more than one: the question
     "did release N regress" needs the two releases side by side. With one
     release in view the suffix is noise, so the label is the product alone. */
  const rels = new Set(rows.map(r => r.release).filter(Boolean));
  /* Same-day, same-stack, same-transport no-AV runs: the control the AV's own
     cost is measured against. "Retained" is against the client-only baseline,
     so it carries the stack's cost too; this separates the AV from the stack
     (the 2026-12-15 analysis: every AV was 95-118% of this control). */
  const controls = new Map();
  rows.forEach(r => {
    if (r.combo === 'baseline' || r.combo === 'noclient' || !r.ts) return;
    if ((r.av || 'no AV') !== 'no AV' || r.steered === null || r.steered === undefined) return;
    const key = r.ts.slice(0, 10) + '|' + stackOf(r) + '|' + r.transport;
    if (!controls.has(key)) controls.set(key, []);
    controls.get(key).push(r.steered);
  });
  const by = new Map();
  rows.forEach(r => {
    if (r.combo === 'baseline' || r.combo === 'noclient') return;
    const av = r.av || 'no AV';
    const release = r.release || '';
    const key = av + '|' + release;
    if (!by.has(key)) by.set(key, {av, release, bulk: [], steered: [], upload: [], newconn: [], kept: [],
                                   uploadKept: [], avEffect: [], pts: []});
    const g = by.get(key);
    if (r.bulk !== null && r.bulk !== undefined) g.bulk.push(r.bulk);
    if (r.steered !== null && r.steered !== undefined) g.steered.push(r.steered);
    if (r.newconn !== null && r.newconn !== undefined) g.newconn.push(r.newconn);
    const b = baselineOf(r);
    if (b && b.steered && r.steered !== null && r.steered !== undefined) {
      const v = r.steered / b.steered * 100;
      g.kept.push(v);
      if (r.ts) g.pts.push({ts: Date.parse(r.ts), v});
    }
    if (r.upload !== null && r.upload !== undefined) g.upload.push(r.upload);
    if (b && b.upload && r.upload !== null && r.upload !== undefined) {
      g.uploadKept.push(r.upload / b.upload * 100);
    }
    if (av !== 'no AV' && r.steered !== null && r.steered !== undefined && r.ts) {
      const ctrl = controls.get(r.ts.slice(0, 10) + '|' + stackOf(r) + '|' + r.transport);
      if (ctrl && ctrl.length) g.avEffect.push(r.steered / medianOf(ctrl) * 100);
    }
  });
  const med = a => (a.length ? medianOf(a) : null);
  return [...by.values()].map(g => ({
    av: g.av,
    release: g.release,
    label: g.av + (rels.size > 1 && g.release ? ' · ' + g.release : ''),
    bulk: med(g.bulk),
    steered: med(g.steered),
    upload: med(g.upload),
    newconn: med(g.newconn),
    kept: med(g.kept),
    keptN: g.kept.length,
    uploadKept: med(g.uploadKept),
    uploadN: g.uploadKept.length,
    avEffect: med(g.avEffect),
    avN: g.avEffect.length,
    n: Math.max(g.bulk.length, g.steered.length, g.newconn.length),
    pts: g.pts.sort((a, b) => a.ts - b.ts),
  })).sort((a, b) => (a.kept === null ? 101 : a.kept) - (b.kept === null ? 101 : b.kept));
}

/* The direction of a product's retention in 110×22 px: one point per run. The
   y domain is fixed (60-110%, clipped) rather than per-row: a row whose
   retention moved 2% must look flat, not as dramatic as one that moved 20%. */
const SPARK_MIN = 60, SPARK_MAX = 110;
function sparkline(points) {
  if (!points || points.length < 2) return '<span class="ip-sub">—</span>';
  const w = 110, h = 22, pad = 2;
  const ys = points.map(p => p.v);
  const last = ys[ys.length - 1];
  const tone = last < 80 ? 'var(--fail)' : last < 90 ? 'var(--warn)' : '#5794f2';
  const yOf = v => {
    const clamped = Math.max(SPARK_MIN, Math.min(SPARK_MAX, v));
    return h - pad - (h - 2 * pad) * (clamped - SPARK_MIN) / (SPARK_MAX - SPARK_MIN);
  };
  const xy = points.map((p, i) => {
    const x = pad + (w - 2 * pad) * i / (points.length - 1);
    return x.toFixed(1) + ',' + yOf(p.v).toFixed(1);
  }).join(' ');
  return '<svg class="ip-spark" viewBox="0 0 ' + w + ' ' + h + '" width="' + w + '" height="' + h + '" role="img">'
    + '<polyline points="' + xy + '" fill="none" stroke="' + tone + '" stroke-width="1.5"/></svg>';
}

/* The client's own cost, the step before the products: client only (tunnel) ÷
   no client (direct) on the same build. The no-client record is written by the
   pre-run that runs before the install, so it is transport-independent. */
function clientCost(rows) {
  const direct = new Map();
  rows.forEach(r => {
    if (r.combo === 'noclient' && r.steered) direct.set(r.build, r.steered);
  });
  const vals = [];
  rows.forEach(r => {
    if (r.combo !== 'baseline' || !r.steered) return;
    const d = direct.get(r.build);
    if (d) vals.push(r.steered / d * 100);
  });
  return vals;
}

function renderOverview(rows) {
  const body = document.getElementById('overviewBody');
  const empty = document.getElementById('overviewEmpty');
  const items = overviewRows(rows);
  empty.hidden = items.length > 0;
  body.innerHTML = items.map(it => {
    const bar = (v, digits) => '<span class="ip-mini"><i class="' + (v < 80 ? 'bad' : v < 90 ? 'warn' : '')
      + '" style="width:' + Math.max(0, Math.min(100, v)) + '%"></i></span>' + '<b>' + v.toFixed(digits) + '%</b>';
    const kept = it.kept === null ? '<span class="ip-sub">—</span>' : bar(it.kept, 1);
    const upKept = it.uploadKept === null ? '<span class="ip-sub">—</span>' : bar(it.uploadKept, 1);
    const avEff = it.avEffect === null ? '<span class="ip-sub">—</span>' : bar(it.avEffect, 1);
    return '<tr><td>' + esc(it.label) + '</td>'
      + '<td>' + fmt(it.bulk, 1) + '</td>'
      + '<td>' + fmt(it.steered, 1) + '</td>'
      + '<td>' + kept + '</td>'
      + '<td title="' + (it.upload === null ? 'no upload measurement' : 'upload median ' + fmt(it.upload, 1) + ' MiB/s, n=' + it.uploadN) + '">' + upKept + '</td>'
      + '<td>' + avEff + '</td>'
      + '<td>' + sparkline(it.pts) + '</td>'
      + '<td>' + fmt(it.newconn, 2) + '</td>'
      + '<td class="ip-sub">' + it.n + '</td></tr>';
  }).join('');
  const cost = clientCost(rows).sort((a, b) => a - b);
  const client = document.getElementById('overviewClient');
  client.hidden = cost.length === 0;
  if (cost.length) {
    client.textContent = 'Client tunnel retains ' + medianOf(cost).toFixed(1)
      + '% of the no-client path (n=' + cost.length + ', '
      + cost[Math.floor(cost.length / 4)].toFixed(0) + '–'
      + cost[Math.floor((3 * cost.length) / 4)].toFixed(0) + '%).';
  }
}

function rangeHtml(r, metric) {
  const lo = r[metric + '_min'], hi = r[metric + '_max'];
  if (lo === null || lo === undefined || hi === null || hi === undefined) return '';
  const d = METRICS[metric].digits;
  return ' <span class="ip-sub">(' + fmt(lo, d) + '–' + fmt(hi, d) + ')</span>';
}


function renderTable(rows, groups) {
  /* One row = one answer. The run's own client-only control is the reference,
     so the big number is "how much of the client-only speed is left" and the
     verdict is the same judgement in words. Everything that is evidence --
     the two medians, their spreads, the sample count, the bypass check --
     sits behind the row, because side by side in the table the bypass sink
     and the tunnel invite a comparison that means nothing: they are two
     different servers. */
  const body = document.getElementById('ipBody');
  const empty = document.getElementById('ipEmpty');
  const sorted = rows.filter(r => r.ts).sort((a, b) => tsOf(b) - tsOf(a));
  empty.hidden = sorted.length > 0;

  /* One threshold for the words and the colour. They used to disagree: the
     words said "same" inside ±15% while the colour went orange below 90%, so
     the same sentence appeared in two colours. */
  const diffOf = kept => (kept === null || kept === undefined) ? null : kept - 100;
  const toneOf = diff => diff === null ? 'unknown'
    : Math.abs(diff) <= 15 ? 'good' : diff <= -30 ? 'bad' : diff < 0 ? 'warn' : 'good';
  const wordOf = diff => diff === null ? 'no control'
    : Math.abs(diff) <= 15 ? 'same as client only'
    : diff < 0 ? Math.abs(diff).toFixed(0) + '% slower'
    : diff.toFixed(0) + '% faster';

  body.innerHTML = sorted.map(r => {
    const kept = valueOf(r, 'vssteer');
    const base = baselineOf(r);
    const diff = diffOf(kept);
    const tone = toneOf(diff);
    const answer = wordOf(diff);
    /* "none" has no client, so it has no tunnel: the artifactory URL was
       fetched directly. Printing that number under "Steered" would claim a
       tunnel that does not exist. */
    const steered = (r.state === 'none' || r.steered === null || r.steered === undefined)
      ? '—' : fmt(r.steered, 1);

    const isProduct = r.state === 'client + interop';
    const main = '<tr class="ip-row">' + [
      esc(r.state || '—'),
      isProduct ? '<span class="ip-name">' + esc(keyOf(r)) + '</span>' : '<span class="ip-sub">—</span>',
      esc(r.transport),
      esc(r.vm_type || 'unknown'),
      esc(steered),
      (r.upload === null || r.upload === undefined) ? '—' : fmt(r.upload, 1) + rangeHtml(r, 'upload'),
      '<span class="ip-verdict ' + tone + '">' + (isProduct ? answer : '—') + '</span>',
      esc(r.rsc || '—'),
      esc(r.label),
    ].map(c => '<td>' + c + '</td>').join('') + '</tr>';

    const ev = [
      r.state === 'none'
        ? '<b>No client</b>: there is no tunnel to measure; the steered URL was fetched directly'
        : '<b>Through client</b>: ' + fmt(r.steered, 1) + ' MiB/s' + rangeHtml(r, 'steered')
          + ' — median of ' + (r.n ?? '?') + ' downloads',
      '<b>Client-only control, same run</b>: ' + (base && base.steered !== null && base.steered !== undefined
        ? fmt(base.steered, 1) + ' MiB/s' + rangeHtml(base, 'steered') : 'none recorded for this build'),
      '<b>Upload through the tunnel</b>: ' + (r.upload === null || r.upload === undefined
        ? 'not measured (the lane has no PUT target)'
        : fmt(r.upload, 1) + ' MiB/s' + rangeHtml(r, 'upload')
          + (base && base.upload ? ' — control ' + fmt(base.upload, 1) + ' MiB/s, retained '
             + (r.upload / base.upload * 100).toFixed(0) + '%' : ' — no upload on the control')),
      '<b>LAN direct (bypass check)</b>: ' + fmt(r.bulk, 1) + ' MiB/s' + rangeHtml(r, 'bulk')
        + ' — a different server; it answers "is the client still bypassing?", not "how fast is the tunnel"',
      '<b>New connection</b>: ' + fmt(r.newconn, 2) + ' ms/request' + rangeHtml(r, 'newconn'),
      '<b>Run</b>: ' + esc(r.run) + ' · client ' + esc(r.client) + (r.release ? ' · ' + esc(r.release) : '')
        + (r.rsc ? ' · RSC ' + esc(r.rsc) : ''),
    ].join('<br>');
    const evidence = '<tr class="ip-evidence" hidden><td colspan="9">' + ev + '</td></tr>';
    return main + evidence;
  }).join('');

  body.querySelectorAll('.ip-row').forEach(tr => tr.addEventListener('click', () => {
    const next = tr.nextElementSibling;
    if (next && next.classList.contains('ip-evidence')) next.hidden = !next.hidden;
  }));
}

function refresh() {
  const rows = filtered();
  const groups = groupsOf(rows);
  const m = METRICS[state.metric];

  renderStats(rows, groups);
  renderOverview(rows);
  if (document.getElementById('rankBox').open) drawRank(rows);
  drawScatter(rows);
  renderTable(rows, groups);

  const derived = {
    vssteer: 'with products ÷ client only on the tunnel path; 100% = no cost · the stable comparison',
  };
  const whisker = derived[state.metric] || 'median of the last ' + RANK_RUNS + ' runs · whisker = min–max of those runs';
  document.getElementById('rankSub').textContent = m.name + ' · ' + whisker;
  const upload = state.ym === 'vsupload';
  document.getElementById('trendSub').textContent =
    'one dot per run · TLS and DTLS in separate charts, each with its own median line · '
    + 'X = ' + (upload ? 'upload speed' : 'through-client speed') + ' · Y = % of client only ('
    + (upload ? 'upload' : 'download') + ') · horizontal line at 85% (the noise edge)'
    + (upload ? ' · runs without an upload measurement are not plotted' : '');
  document.querySelectorAll('#rankLegend [data-t]').forEach(el => {
    el.hidden = state.transport !== ALL && state.transport !== el.dataset.t;
  });
  document.getElementById('ipCount').textContent =
    rows.length + ' measurements · ' + new Set(rows.map(r => r.run)).size + ' runs';
}

function seg(container, onPick) {
  container.querySelectorAll('button').forEach(b => b.addEventListener('click', () => {
    container.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    onPick(b.dataset.v);
  }));
}
function menu(id, values, set, onChange, labels) {
  const el = document.getElementById(id);
  const box = el.querySelector('.menu');
  const name = id === 'ddCombo' ? 'Product' : id === 'ddState' ? 'State' : id === 'ddRsc' ? 'RSC' : id === 'ddClient' ? 'Client' : 'Release';
  const labelOf = v => (labels && labels[v] !== undefined) ? labels[v] : v;
  /* "only" per option: isolating one product used to mean unticking every
     other box, and with 40+ combinations that is the wrong amount of work for
     the most common question ("show me MDE"). */
  box.innerHTML = values.map(v =>
    '<label><input type="checkbox" value="' + esc(v) + '" checked> ' + esc(labelOf(v))
    + '<button type="button" class="only" data-v="' + esc(v) + '" title="show only this">only</button></label>'
  ).join('');
  box.querySelectorAll('input').forEach(cb => cb.addEventListener('change', () => {
    cb.checked ? set.add(cb.value) : set.delete(cb.value);
    summary();
    onChange();
  }));
  box.querySelectorAll('.only').forEach(b => b.addEventListener('click', ev => {
    ev.preventDefault();
    ev.stopPropagation();
    set.clear();
    set.add(b.dataset.v);
    box.querySelectorAll('input').forEach(cb => { cb.checked = set.has(cb.value); });
    summary();
    onChange();
  }));
  function summary() {
    const n = set.size, all = n === values.length;
    el.querySelector('summary').textContent = name + ' (' + (all ? n : n + '/' + values.length) + ')';
    el.querySelector('summary').classList.toggle('warn', n === 0);
  }
  summary();
  el._reset = () => { set.clear(); values.forEach(v => set.add(v)); box.querySelectorAll('input').forEach(cb => cb.checked = true); summary(); };
}
function csv() {
  const rows = filtered();
  const head = ['run','interop','combo','transport','vm_type','client','release','fingerprint',
                'bulk_mibs','bulk_min','bulk_max','steered_mibs','steered_min','steered_max',
                'upload_mibs','upload_min','upload_max',
                'steered_share_pct','vs_stack_steered_pct','vs_stack_only_pct','upload_vs_stack_steered_pct',
                'newconn_ms','newconn_min','newconn_max','n','recorded_at',
                'path_anomaly','rsc'];
  const lines = [head.join(',')].concat(rows.map(r => [
    r.run, keyOf(r), r.combo, r.transport, r.vm_type || 'unknown', r.client, r.release, r.vendors,
    r.bulk, r.bulk_min, r.bulk_max, r.steered, r.steered_min, r.steered_max,
    r.upload, r.upload_min, r.upload_max,
    valueOf(r, 'share'), valueOf(r, 'vssteer'), valueOf(r, 'vsbase'), valueOf(r, 'vsupload'),
    r.newconn, r.newconn_min, r.newconn_max, r.n, r.ts,
    pathAnomaly(r) ? 'yes' : '',
    r.rsc || '',
  ].map(v => v === null || v === undefined ? '' : String(v).replace(/,/g, ' ')).join(',')));
  const url = URL.createObjectURL(new Blob([lines.join('\n')], {type: 'text/csv'}));
  const a = document.createElement('a');
  a.href = url; a.download = 'interop_net_perf.csv'; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
seg(document.getElementById('segDays'), v => { state.days = v; refresh(); });
seg(document.getElementById('segTransport'), v => { state.transport = v; refresh(); });
seg(document.getElementById('segPlatform'), v => { state.platform = v; refresh(); });
seg(document.getElementById('segScope'), v => { state.scope = v; refresh(); });
seg(document.getElementById('segY'), v => { state.ym = v; refresh(); });
seg(document.getElementById('segMetric'), v => { state.metric = v; refresh(); });
menu('ddCombo', PRODUCTS, state.products, refresh);
menu('ddState', STATE_VALUES, state.states, refresh, STATE_LABEL);
menu('ddRsc', RSC_STATES, state.rsc, refresh, RSC_LABEL);
menu('ddClient', CLIENTS, state.clients, refresh);
menu('ddRelease', RELEASES, state.releases, refresh, RELEASE_LABEL);
document.getElementById('btnCsv').addEventListener('click', csv);
/* The per-combination ranking is collapsed by default (it is the micro view);
   Chart.js cannot size a canvas inside a closed details, so it is drawn when
   the section is opened. */
document.getElementById('rankBox').addEventListener('toggle', () => {
  if (document.getElementById('rankBox').open) refresh();
});
document.getElementById('btnReset').addEventListener('click', () => {
  state.days = '30'; state.transport = 'all'; state.metric = 'vssteer'; state.platform = 'all';
  state.scope = 'all'; state.ym = 'vssteer';
  document.querySelectorAll('#segScope button').forEach(b => b.classList.toggle('on', b.dataset.v === 'all'));
  document.querySelectorAll('#segY button').forEach(b => b.classList.toggle('on', b.dataset.v === 'vssteer'));
  document.querySelectorAll('#segDays button').forEach(b => b.classList.toggle('on', b.dataset.v === '30'));
  document.querySelectorAll('#segTransport button').forEach(b => b.classList.toggle('on', b.dataset.v === 'all'));
  document.querySelectorAll('#segPlatform button').forEach(b => b.classList.toggle('on', b.dataset.v === 'all'));
  document.querySelectorAll('#segMetric button').forEach(b => b.classList.toggle('on', b.dataset.v === 'vssteer'));
  document.getElementById('ddCombo')._reset();
  document.getElementById('ddClient')._reset();
  document.getElementById('ddRelease')._reset();
  refresh();
});
document.addEventListener('click', e => {
  document.querySelectorAll('.ip-dd[open]').forEach(d => { if (!d.contains(e.target)) d.removeAttribute('open'); });
});
refresh();
"""

_BODY = """
<style>__CSS__</style>
<div class="ip-hero">
  <div>
    <h1>Interop Test Lab — Network Performance</h1>
    <div class="sub"><span class="dot"></span>Two paths are measured on the same machine and sink. <b>LAN direct</b>:
      the client bypasses the private LAN sink (normally 500–600 MiB/s; 900–1270 on some builds for no product reason,
      marked <b>fast LAN</b>). <b>Through client</b>: the same client processes a download over its tunnel. The control
      is <b>client only</b> — the client installed with no interop products. <b>Retained</b> = with products ÷ client
      only on the tunnel path; 100% = the products cost nothing.
      <b>The ranking</b> compares the median of each combination's last three runs (solid bar TLS, outlined DTLS;
      whisker = min–max of those runs). <b>Every run</b> is a dot. TLS is TCP and DTLS is UDP, so they get one
      chart each: a dot is only comparable with another dot in the same chart, never a TLS one with a DTLS one.</div>
  </div>
  <div id="ipCount" class="sub"></div>
</div>

<div class="ip-bar">
  <span class="sub">Time range</span>
  <div class="ip-seg" id="segDays">
    <button data-v="7">7d</button><button data-v="30" class="on">30d</button><button data-v="90">90d</button>
    <button data-v="all">All</button>
  </div>
  <span class="sub">Transport</span>
  <div class="ip-seg" id="segTransport">
    <button data-v="all" class="on">All</button><button data-v="TLS">TLS</button><button data-v="DTLS">DTLS</button>
  </div>
  <span class="sub">Platform</span>
  <div class="ip-seg" id="segPlatform">
    <button data-v="all" class="on">All</button><button data-v="WIN">WIN</button><button data-v="MAC">MAC</button><button data-v="LINUX">LINUX</button>
  </div>
  <span class="sub" title="Single product keeps only runs that installed exactly one interop product, plus the client-only controls they are measured against. A combination's number cannot be attributed to one of its members.">Runs</span>
  <div class="ip-seg" id="segScope">
    <button data-v="all" class="on">All</button><button data-v="single">Single product</button>
  </div>
  <details class="ip-dd" id="ddCombo"><summary>Product</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddState"><summary>State</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddRsc"><summary>RSC</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddClient"><summary>Client</summary><div class="menu"></div></details>
  <details class="ip-dd" id="ddRelease"><summary>Release</summary><div class="menu"></div></details>
  <span class="ip-spacer"></span>
  <button class="ip-btn" id="btnReset">Reset</button>
  <button class="ip-btn" id="btnCsv">CSV</button>
</div>

<div class="ip-stats">
  <div class="ip-stat"><div class="k">LAN direct — median (MiB/s)</div><div class="v" id="stBulk">—</div><div class="s" id="stBulkSub"></div></div>
  <div class="ip-stat"><div class="k">Through client — median (MiB/s)</div><div class="v" id="stSteer">—</div><div class="s" id="stSteerSub"></div></div>
  <div class="ip-stat"><div class="k">Upload — median (MiB/s)</div><div class="v" id="stUp">—</div><div class="s" id="stUpSub"></div></div>
  <div class="ip-stat"><div class="k">New-connection cost — median (ms)</div><div class="v" id="stConn">—</div><div class="s" id="stConnSub"></div></div>
  <div class="ip-stat"><div class="k">Runs</div><div class="v" id="stRuns">—</div><div class="s" id="stRunsSub"></div></div>
</div>

<section class="ip-panel">
  <h2>Overview<span>medians across the runs in view · LAN direct = the client bypasses the private sink · through client = the client's tunnel · retained = with products ÷ client only on the tunnel path (100% = no cost) · AV effect = the AV ÷ a same-day, same-stack no-AV run (100% = the AV costs nothing; "—" when no such control) · worst first · rows split by release when the view has more than one</span></h2>
  <table class="ip-table ip-impact">
    <thead><tr><th>Product</th><th>LAN direct (MiB/s)</th><th>Through client (MiB/s)</th><th title="with products ÷ client only, both on the tunnel path in the same run. 100% = the products cost nothing; 85–115% is the noise band; 35% means the products leave a third of what the client alone gets.">Retained</th><th title="the same ratio for a PUT through the tunnel: upload with products ÷ the same run's client-only upload. '—' when the lane has no PUT target. A product can leave the download alone and still halve this.">Upload retained</th><th title="the AV ÷ a same-day, same-stack no-AV run. 100% = the AV costs nothing on top of the stack.">AV effect</th><th>Trend</th><th>New conn (ms)</th><th>Runs</th></tr></thead>
    <tbody id="overviewBody"></tbody>
  </table>
  <div class="ip-note" id="overviewEmpty">No run in view has a client-only control yet, so no product can be compared with the client alone.</div>
  <div class="ip-note" id="overviewClient" hidden></div>
</section>

<div class="ip-grid">
  <section class="ip-panel">
    <div class="ip-head">
      <h2>Every run<span id="trendSub"></span></h2>
      <span class="sub" title="Which direction the Y axis reads: the download's retained throughput, or the upload's. A product can leave the download alone and still halve a PUT, and only this switch shows it.">Y</span>
      <div class="ip-seg" id="segY">
        <button data-v="vssteer" class="on">Download</button><button data-v="vsupload">Upload</button>
      </div>
    </div>
    <div class="ip-legend" id="trendLegend"></div>
    <div class="ip-charts2" id="trendCharts">
      <div class="ip-chart-cell" id="cellTrendTLS">
        <div class="ip-chart-cap">TLS · TCP</div>
        <div class="ip-chart"><canvas id="cTrendTLS"></canvas></div>
        <div class="ip-note" id="trendEmptyTLS" hidden>No TLS run in view.</div>
      </div>
      <div class="ip-chart-cell" id="cellTrendDTLS">
        <div class="ip-chart-cap">DTLS · UDP</div>
        <div class="ip-chart"><canvas id="cTrendDTLS"></canvas></div>
        <div class="ip-note" id="trendEmptyDTLS" hidden>No DTLS run in view.</div>
      </div>
    </div>
    <div class="ip-note" id="trendEmpty">Nothing has been measured in the window yet.</div>
    <div class="ip-note" id="trendNoTransport" hidden></div>
    <div class="ip-note" id="trendCap" hidden></div>
  </section>

  <details class="ip-panel" id="rankBox">
    <summary class="ip-sum">Per-combination ranking<span class="ip-sub" id="rankSub"></span></summary>
    <div class="ip-head" style="margin:6px 0 8px">
      <span class="sub">Metric</span>
      <div class="ip-seg" id="segMetric">
        <button data-v="bulk">LAN direct</button><button data-v="steered">Through client</button><button data-v="vssteer" class="on">Retained</button><button data-v="upload">Upload</button><button data-v="vsupload">Upload retained</button><button data-v="newconn">New conn</button>
      </div>
    </div>
    <div class="ip-legend" id="rankLegend"><span data-t="TLS"><i style="background:#5794f2"></i>TLS</span><span data-t="DTLS"><i style="background:#ff9830"></i>DTLS</span></div>
    <div class="ip-chart rank"><canvas id="cRank"></canvas></div>
    <div class="ip-note" id="rankEmpty">No measurements match the current filters.</div>
  </details>
</div>

<section class="ip-panel">
<section class="ip-panel">
  <h2>Measurements<span>one row per run · the number is the tunnel's throughput against the same run's client-only control · click a row for the samples behind it</span></h2>
  <div class="ip-table-wrap">
    <table class="ip-table">
      <thead><tr><th title="what was installed on the machine: none / client only / client + interop. client only is the control every product row is compared with.">State</th><th>Product</th><th>Transport</th>
        <th title="which kind of target took the measurement: ec2 = the cloud box, lab = the local W11-INTEROP VM. The two are different paths and their numbers are not interchangeable.">VM</th>
        <th title="through the client's tunnel, in MiB/s">Steered (MiB/s)</th>
        <th title="a PUT through the client's tunnel, in MiB/s. '—' when the lane has no PUT target; a missing upload is not a zero.">Upload (MiB/s)</th>
        <th title="this run's steered ÷ the client-only run's steered, in words. Inside ±15% reads as 'same', because two runs minutes apart drift that much.">vs client only</th>
        <th title="RSC while the samples ran, from the fingerprint (off = the condition Microsoft blames in the MDE escalation)">RSC</th><th>Recorded</th></tr></thead>
      <tbody id="ipBody"></tbody>
    </table>
  </div>
  <div class="ip-empty" id="ipEmpty">No measurements match the current filters.</div>
</section>
</section>

<div class="ip-foot">A bar is the median of one combination × transport's last three runs; its whisker is the
  min–max of those runs. <b>Interop</b> is the stack (Umbrella, Squid, FortiClient, Firewall, Global Secure Access) plus the AV
  product the probe found on the VM; the "AWS" in some slot titles is the environment, not an interop. A run taken
  without the lane's declared AV is named after the stack alone, because that is the machine the number came from.
  <b>LAN direct</b> is the private LAN sink the client bypasses; a value at or above <b>__FAST_PATH_MIBS__ MiB/s</b> is
  marked <b>fast LAN</b> because that path has two states and the fast one is not a product effect. <b>Through client</b>
  is a download the client processes over its tunnel. <b>Client only</b> is the control: the client installed with no
  interop products, measured on the same build and transport minutes before the products were installed.
  <b>Retained</b> = with products ÷ client only on the tunnel path; 100% = the products cost nothing.
  <b>Overview</b> puts the three headline numbers side by side per product, medians across the runs in view,
  worst retention first. <b>The comparison</b> and the trend use the selected metric.
  The CSV keeps two extra ratios for analysis: <b>tunnel share</b> (through client ÷ LAN direct) and a share-basis
  retention, which is left out when the two passes differ by more than <b>__PATH_ANOMALY_PCT__%</b> on LAN direct.
  Hover a row for the run id, client version and sample count.</div>

<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script>__JS__</script>
"""


def render(rows):
    """The page body for already-shaped rows (pure; no DB)."""
    threshold = str(PATH_ANOMALY_PCT)
    fast = str(FAST_PATH_MIBS)
    js = (_JS.replace("__ROWS__", _json(rows))
             .replace("__PATH_ANOMALY_PCT__", threshold)
             .replace("__FAST_PATH_MIBS__", fast))
    body = (_BODY.replace("__CSS__", _CSS)
                 .replace("__JS__", js)
                 .replace("__PATH_ANOMALY_PCT__", threshold)
                 .replace("__FAST_PATH_MIBS__", fast))
    return report.PAGE_TEMPLATE.format(release="Interop", body=body)


def build_page():
    """Query the DB and render. Empty DB -> the page still renders (empty state)."""
    return render(shape(load_rows()))


if __name__ == "__main__":
    sys.stdout.write(build_page())
