"""Write index.html, the /testcase page (one self-contained file, the case data embedded).

    python db/system_test_db/testcase/build_data.py   --base <newest snapshot json>   # cases.json from the newest snapshot (no workbook)
    python db/system_test_db/testcase/build_page.py   # index.html next to this script

The report server serves it at /testcase (see report_server.py).
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import api_doc  # noqa: E402
import auto_rate  # noqa: E402
import owner_queue  # noqa: E402
import page  # noqa: E402


def main():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    data_json = json.dumps(data, ensure_ascii=False).replace("</", "<\/")
    out = os.path.join(HERE, "index.html")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(page.html(data_json))
    print("wrote index.html;", len(data["cases"]), "cases;", os.path.getsize(out) // 1024, "KB")
    api_doc.main()
    auto_rate.main()
    owner_queue.main_page()


if __name__ == "__main__":
    main()
