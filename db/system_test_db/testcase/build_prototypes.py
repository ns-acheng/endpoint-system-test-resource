"""Write the /testcase prototypes: p1.html .. p4.html (each one self-contained, data embedded) and index.html.

    python db/system_test_db/testcase/build_data.py        # cases.json from the merged spec workbook
    python db/system_test_db/testcase/build_prototypes.py  # the html files next to this script

The report server serves them at /testcase and /testcase/<name> (see report_server.py).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import core  # noqa: E402
from protos_a import P1, P2  # noqa: E402
from protos_b import P3, P4  # noqa: E402

PROTOS = [("p1", P1), ("p2", P2), ("p3", P3), ("p4", P4)]


def page(name, proto, data_json):
    title, idea, body, js = proto
    links = "".join(f'<a href="/testcase/{n}"{" class=on" if n == name else ""}>{p[0].split(" ")[0]}</a>' for n, p in PROTOS)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Test cases — prototype {title}</title>"
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        '<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">'
        f"<style>{core.CSS}</style></head><body>{core.NAV.format(links=links)}"
        f'<div class="page"><div style="margin-bottom:14px"><h1>Test cases <span class="muted" style="font-size:16px">prototype {title}</span></h1>'
        f'<p class="muted">{idea}</p></div>{body}</div>{core.API_DIALOG}'
        f"<script>const DATA={data_json};\n{core.JS}\n{js}</script></body></html>"
    )


def index(data):
    n = len(data["cases"])
    cards = "".join(
        f'<a class="pc" href="/testcase/{k}"><h2>{p[0]}</h2><p>{p[1]}</p></a>' for k, p in PROTOS
    )
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Test cases — prototypes</title>'
        '<link rel="icon" type="image/svg+xml" href="/favicon.svg">'
        f"<style>{core.CSS}.pcs{{display:grid;grid-template-columns:repeat(2,1fr);gap:18px}}"
        ".pc{display:block;text-decoration:none;color:var(--fg);background:var(--card);border:1px solid var(--border);border-radius:12px;padding:18px 22px}"
        ".pc:hover{border-color:var(--border2)}.pc h2{border:0;margin-bottom:6px;padding:0}</style></head><body>"
        + core.NAV.format(links="")
        + f'<div class="page"><h1>Test cases — four prototypes</h1><p class="muted" style="margin:6px 0 18px">'
        f"{n} cases from the merged spec workbook, Windows and macOS columns, filters for IPC, Stress, Done and Spec only. "
        "Same data in all four; only the layout differs. Pick one, or mix.</p><div class=\"pcs\">" + cards + "</div></div>"
        + core.API_DIALOG
        + "<script>function apiDlg(){document.getElementById('api').showModal()}</script></body></html>"
    )


def main():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    for name, proto in PROTOS:
        with open(os.path.join(HERE, name + ".html"), "w", encoding="utf-8") as fh:
            fh.write(page(name, proto, data_json))
    with open(os.path.join(HERE, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(index(data))
    print("wrote", ", ".join(n + ".html" for n, _ in PROTOS), "and index.html;", len(data["cases"]), "cases;",
          {n: os.path.getsize(os.path.join(HERE, n + ".html")) // 1024 for n, _ in PROTOS}, "KB")


if __name__ == "__main__":
    main()
