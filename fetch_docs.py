"""Download publicly available tender documents linked from TED notices.

For every tender row in db/tenders/hist-*.json that has a documents link, fetch the link once:
- if it returns a file (not a web page), save it;
- if it returns a web page, save the document files that page links to directly
  (.pdf, .zip, .doc(x), .xls(x), .rar, .7z, .odt, .ods), up to MAX_FILES per tender.
Pages behind a login, or with no direct file links, are recorded as "manual" so they can be downloaded by hand.

Output (OUT folder): <OUT>/<notice id>/<files> and <OUT>/index.json
Runs incrementally: notices already in index.json are skipped unless their status was "error".
"""
import html
import json
import glob
import os
import re
import sys
import time
import urllib.parse
import urllib.request

OUT = os.environ.get("DOCS_OUT", "store/docs")
UA = "bikeshare-feeds/1.0 (tender research; github.com/Nutley-Ventures/bikeshare-feeds)"
MAX_FILE = 40 * 1024 * 1024
MAX_FILES = 10
MAX_TOTAL = 1200 * 1024 * 1024
EXT = re.compile(r"\.(pdf|zip|docx?|xlsx?|rar|7z|odt|ods)(?:$|[?#])", re.I)


def get(url, limit=MAX_FILE):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=60) as r:
        ctype = (r.headers.get("Content-Type") or "").lower()
        disp = r.headers.get("Content-Disposition") or ""
        size = int(r.headers.get("Content-Length") or 0)
        if size > limit:
            return r.geturl(), ctype, disp, None, size
        data = r.read(limit + 1)
        if len(data) > limit:
            return r.geturl(), ctype, disp, None, len(data)
        return r.geturl(), ctype, disp, data, len(data)


def fname(url, disp, ctype):
    m = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", disp, re.I)
    name = urllib.parse.unquote(m.group(1)) if m else urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(url).path))
    name = re.sub(r"[^\w.\- ()]+", "_", name).strip("._ ")[:120] or "document"
    if "." not in name:
        name += {"application/pdf": ".pdf", "application/zip": ".zip"}.get(ctype.split(";")[0], ".bin")
    return name


def is_page(ctype, data):
    return "html" in ctype or (data or b"")[:200].lstrip().lower().startswith((b"<!doctype html", b"<html"))


def main():
    rows = [r for f in sorted(glob.glob("db/tenders/hist-*.json")) for r in json.load(open(f, encoding="utf-8"))["rows"]]
    os.makedirs(OUT, exist_ok=True)
    ipath = os.path.join(OUT, "index.json")
    index = json.load(open(ipath, encoding="utf-8")) if os.path.exists(ipath) else {}
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(OUT, "*", "*")))
    todo = [r for r in rows if r.get("doc") and r.get("k") != "wider" and index.get(r["id"], {}).get("status") in (None, "error")]
    print(f"{len(todo)} notices to try; {total // 1048576} MB stored so far", flush=True)
    for r in todo:
        pid, url = r["id"], html.unescape(r["doc"].strip())
        if not url.startswith("http"):
            url = "https://" + url
        rec = {"doc": url, "city": r.get("city"), "date": r.get("d"), "files": [], "checked": time.strftime("%Y-%m-%d")}
        try:
            final, ctype, disp, data, size = get(url)
            if data is None:
                rec.update(status="manual", note=f"file too large ({size // 1048576} MB): download by hand")
            elif not is_page(ctype, data):
                os.makedirs(os.path.join(OUT, pid), exist_ok=True)
                name = fname(final, disp, ctype)
                open(os.path.join(OUT, pid, name), "wb").write(data)
                total += len(data)
                rec["files"].append({"name": name, "url": final, "bytes": len(data)})
                rec["status"] = "downloaded"
            else:
                text = data.decode("utf-8", "ignore")
                links = []
                for href in re.findall(r"href\s*=\s*[\"']([^\"'#]+)", text, re.I):
                    full = urllib.parse.urljoin(final, html.unescape(href))
                    if EXT.search(full) and full not in links:
                        links.append(full)
                for link in links[:MAX_FILES]:
                    if total > MAX_TOTAL:
                        rec["note"] = "storage cap reached"
                        break
                    try:
                        f2, ct2, d2, b2, s2 = get(link)
                        if b2 is None or is_page(ct2, b2):
                            continue
                        os.makedirs(os.path.join(OUT, pid), exist_ok=True)
                        name = fname(f2, d2, ct2)
                        open(os.path.join(OUT, pid, name), "wb").write(b2)
                        total += len(b2)
                        rec["files"].append({"name": name, "url": f2, "bytes": len(b2)})
                    except Exception as e:  # one bad link shouldn't stop the rest
                        rec.setdefault("skipped", []).append(f"{link}: {str(e)[:80]}")
                    time.sleep(1)
                rec["status"] = "downloaded" if rec["files"] else "manual"
                if not rec["files"]:
                    rec["note"] = "portal page with no public file links (login or search needed)"
        except Exception as e:
            rec.update(status="error", note=str(e)[:160])
        index[pid] = rec
        print(f"{pid} {rec['status']} {len(rec['files'])} files", flush=True)
        json.dump(index, open(ipath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        time.sleep(1)
    c = {}
    for v in index.values():
        c[v["status"]] = c.get(v["status"], 0) + 1
    print("done:", c, f"{total // 1048576} MB")


if __name__ == "__main__":
    sys.exit(main())
