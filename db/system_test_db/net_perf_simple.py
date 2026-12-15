"""The one-screen answer to "did the network get slower, and which product did it".

Deliberately not the dashboard: no filters, no charts, no jargon. One verdict
line, one card per product, and the few combinations that stand out. Chinese
labels with big numbers, because the reader should not need to know what
"retained" or "TLS" means to get the answer.

The two numbers behind it:

* a product's own cost = its run / the same day's, same-stack, same-transport
  no-AV run (100% = the product costs nothing);
* a combination's cost = its run / the same build's client-only control
  (100% = the stack and the product cost nothing).

Pure functions (`analyse`, `render`) so the unit tests need no DB.
"""

from __future__ import annotations

import html
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import net_perf_report as npr  # noqa: E402


def _median(values):
    return statistics.median(values) if values else None


def _stack(name):
    return (name or "").split(" · ")[0].strip()


def analyse(rows):
    """The product cards and the combinations that stand out.

    ``rows`` are the shaped rows the dashboard uses (``net_perf_report.shape``).
    """
    base = {(r["build"], r["transport"]): r for r in rows if r["combo"] == "baseline"}
    prod = [r for r in rows if r["combo"] not in ("baseline", "noclient")]

    # Same day, same stack, same transport, no AV: the control an AV's own cost
    # is read against.
    controls = {}
    for r in prod:
        if not r.get("ts") or not r.get("steered"):
            continue
        if (r.get("av") or "no AV") != "no AV":
            continue
        controls.setdefault((r["ts"][:10], _stack(r["name"]), r["transport"]), []).append(r["steered"])

    avs = {}
    for r in prod:
        name = r.get("av") or "no AV"
        g = avs.setdefault(name, {"effect": [], "runs": 0})
        g["runs"] += 1
        if name == "no AV" or not r.get("ts") or not r.get("steered"):
            continue
        ctrl = controls.get((r["ts"][:10], _stack(r["name"]), r["transport"]))
        if ctrl:
            g["effect"].append(r["steered"] / _median(ctrl) * 100)

    av_rows = [
        {"name": name, "effect": _median(g["effect"]), "pairs": len(g["effect"]), "runs": g["runs"]}
        for name, g in avs.items()
        if name != "no AV"
    ]
    av_rows.sort(key=lambda x: (x["effect"] is None, x["effect"] if x["effect"] is not None else 999))

    combos = {}
    for r in prod:
        b = base.get((r["build"], r["transport"]))
        if not b or not b.get("steered") or not r.get("steered"):
            continue
        combos.setdefault(r["name"], []).append(r["steered"] / b["steered"] * 100)
    combo_rows = [{"name": n, "retained": _median(v), "n": len(v)} for n, v in combos.items()]
    combo_rows.sort(key=lambda x: x["retained"])

    return {"avs": av_rows, "combos": combo_rows, "runs": len({r["run"] for r in prod})}


def _tone(value):
    if value is None:
        return "unknown"
    if value < 80:
        return "bad"
    if value < 90:
        return "warn"
    return "good"


_TAGS = {
    "good": "✅ 沒影響",
    "warn": "⚠️ 有一點慢",
    "bad": "❌ 明顯變慢",
    "unknown": "❔ 資料不夠",
}


def _verdict(result):
    """(tone, headline, sub) in plain Chinese.

    Two levels, because they answer different questions: a product's own cost
    (the AV cards) and a whole combination's cost (the stack + the AV, the
    list). A product can be free while a combination it appears in is slow.
    """
    avs = result["avs"]
    slow_combos = [c for c in result["combos"] if c["retained"] < 80]
    measured = [a for a in avs if a["effect"] is not None and a["pairs"] >= 3]
    slow_av = [a for a in measured if a["effect"] < 80]
    if slow_av:
        worst = slow_av[0]
        return (
            "bad",
            f"⚠️ {worst['name']} 讓網路速度掉到 {worst['effect']:.0f}%",
            "其他產品請看下面的卡片。",
        )
    if slow_combos:
        worst = slow_combos[0]
        return (
            "warn",
            "⚠️ 產品本身沒問題，但有些組合變慢",
            f"最慢的組合是 {worst['name']}（{worst['retained']:.0f}%），見下方清單。",
        )
    if measured:
        worst = min(measured, key=lambda a: a["effect"])
        return (
            "good",
            "✅ 沒有產品讓網路速度明顯變慢",
            f"最慢的是 {worst['name']}（{worst['effect']:.0f}%），在誤差範圍內。",
        )
    return ("unknown", "❔ 資料還不夠", "還沒有同一台機器的對照測量。")


_CSS = """
:root{--bg:#f6f7fb;--card:#fff;--fg:#111827;--muted:#6b7280;--line:#e5e7eb;
      --good:#059669;--goodbg:#ecfdf5;--warn:#b45309;--warnbg:#fffbeb;--bad:#dc2626;--badbg:#fef2f2}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:'Inter','Noto Sans TC','PingFang TC',sans-serif;background:var(--bg);color:var(--fg);padding:28px 18px}
main{max-width:960px;margin:0 auto}
h1{font-size:30px;letter-spacing:-.01em;margin-bottom:6px}
.sub{color:var(--muted);font-size:15px;margin-bottom:22px}
.verdict{border-radius:16px;padding:26px 28px;margin-bottom:26px;border:1px solid var(--line)}
.verdict .big{font-size:34px;font-weight:800;line-height:1.2}
.verdict .small{font-size:17px;margin-top:8px}
.verdict.good{background:var(--goodbg);border-color:#a7f3d0;color:#065f46}
.verdict.bad{background:var(--badbg);border-color:#fecaca;color:#991b1b}
.verdict.unknown,.verdict.warn{background:var(--warnbg);border-color:#fde68a;color:#92400e}
h2{font-size:20px;margin:26px 0 12px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 16px 14px}
.card .name{font-size:16px;font-weight:700;margin-bottom:10px}
.card .num{font-size:40px;font-weight:800;line-height:1;letter-spacing:-.02em}
.card .tag{font-size:15px;font-weight:600;margin-top:8px}
.card .meta{font-size:13px;color:var(--muted);margin-top:4px}
.card.good .num,.card.good .tag{color:var(--good)}
.card.warn .num,.card.warn .tag{color:var(--warn)}
.card.bad .num,.card.bad .tag{color:var(--bad)}
.card.unknown .num{color:var(--muted)}
ul.slow{list-style:none}
ul.slow li{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin-bottom:8px;font-size:16px}
ul.slow b{color:var(--bad);font-size:18px}
.note{color:var(--muted);font-size:14px;line-height:1.7;margin-top:22px}
.foot{margin-top:26px;font-size:14px}
a{color:#2563eb}
"""


def _card(a):
    tone = _tone(a["effect"])
    num = "—" if a["effect"] is None else "%.0f%%" % a["effect"]
    return (
        '<div class="card %s">' % tone
        + '<div class="name">%s</div>' % html.escape(a["name"])
        + '<div class="num">%s</div>' % num
        + '<div class="tag">%s</div>' % _TAGS[tone]
        + '<div class="meta">比對 %d 次（共測 %d 次）</div></div>' % (a["pairs"], a["runs"])
    )


def render(rows):
    """The simple page for already-shaped rows (pure; no DB)."""
    result = analyse(rows)
    tone, headline, sub = _verdict(result)
    cards = "".join(_card(a) for a in result["avs"])
    slow = [c for c in result["combos"] if c["retained"] < 80]
    if slow:
        slow_html = (
            "<h2>明顯變慢的組合</h2><ul class=\"slow\">"
            + "".join(
                '<li>%s <b>%.0f%%</b>（測過 %d 次）</li>'
                % (html.escape(c["name"]), c["retained"], c["n"])
                for c in slow
            )
            + "</ul>"
        )
    else:
        slow_html = ""
    body = f"""
<main>
  <h1>網路速度有沒有變慢？</h1>
  <div class="sub">比較「裝了 interop 產品」和「只裝 NSClient」的網路速度。</div>
  <div class="verdict {tone}">
    <div class="big">{headline}</div>
    <div class="small">{sub}</div>
  </div>
  <h2>每個產品自己的影響</h2>
  <div class="cards">{cards}</div>
  {slow_html}
  <p class="note">100% = 跟「只裝 NSClient」一樣快；90% = 慢 10%。<br>
  產品自己的影響：同一天、同一台機器、同一個 stack，有裝產品 vs 沒裝產品。<br>
  誤差大約 ±15%，所以 85–115% 都算「沒差」。</p>
  <p class="foot"><a href="/interop">看詳細資料（給工程師）→</a></p>
</main>
"""
    return (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>網路速度有沒有變慢？</title>"
        f"<style>{_CSS}</style></head><body>{body}</body></html>"
    )


def build_page():
    """Query the DB and render. Empty DB -> the page still renders."""
    return render(npr.shape(npr.load_rows()))


if __name__ == "__main__":
    sys.stdout.write(build_page())
