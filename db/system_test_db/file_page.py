"""The /file page: every file on the temporary build file server, with a URL to paste into build_url.

  list_files(root)                 [(relative path, size in bytes, mtime)] of every regular file under root, newest first
  file_page_html(root, host, port) body of the page: name, folder, URL, size, date

The file server is `python3 -m http.server 8090 --directory <root>` on the same VM as this report server (unit grs-files), so the
listing is read from disk on each request and a newly uploaded build shows up with no edit. The URL is built from the host the
reader used to reach this page, so it works from the reader's side of the network. The page uses only the report's own look.
"""

import html
import os
import time
import urllib.parse

FILES_DIR = os.environ.get("GRS_FILES_DIR", "/home/nsadmin/grs_files")
FILE_PORT = 8090


def list_files(root):
    """Regular files under root (symlinks not followed), newest first; a missing root gives []."""
    out = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            path = os.path.join(folder, name)
            if name.startswith(".") or os.path.islink(path):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            out.append((os.path.relpath(path, root).replace(os.sep, "/"), st.st_size, st.st_mtime))
    out.sort(key=lambda r: (-r[2], r[0]))
    return out


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def file_url(host, port, rel):
    return f"http://{host}:{port}/" + urllib.parse.quote(rel)


def file_page_html(root, host, port=FILE_PORT):
    import report  # the report module owns the look (card / table); imported here so this file stays importable alone

    rows = []
    for rel, size, mtime in list_files(root):
        url = file_url(host, port, rel)
        folder, _, name = rel.rpartition("/")
        link = f'<a class="tname" href="{html.escape(url)}">{html.escape(url)}</a>'
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime))
        rows.append([html.escape(name), html.escape(folder or "-"), link, f"{size:,} ({human_size(size)})", stamp])
    intro = (
        '<div class="card"><h2>Build files</h2><div class="cpu-explain">Files on the temporary build file server '
        f"(port {port}, folder <code>{html.escape(root)}</code>). Copy the URL into the <code>build_url</code> "
        "parameter. The listing is read from disk on each request; Date is the file's modified time on the server.</div></div>"
    )
    if not rows:
        return intro + '<div class="card"><p class="foot">No files on the server.</p></div>'
    table = report.table(["Name", "Folder", "URL", "Size (bytes)", "Date"], rows, raw_cols={0, 1, 2, 3, 4})
    return intro + f'<div class="card">{table}<p class="foot">{len(rows)} file(s)</p></div>'
