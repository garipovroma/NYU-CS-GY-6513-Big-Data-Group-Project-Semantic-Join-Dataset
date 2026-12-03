#!/usr/bin/env python3
"""
Quick sampler: Wikipedia redirects -> AutoFJ-style CSVs.

Fetches pages from a Wikipedia category, collects their redirects,
and writes left.csv / right.csv / gt.csv in AutoFJ format.

Usage:
  python3 sample_wikipedia.py --category "English-language films" --out out_sample --limit 1000
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "semantic-join-sampler/1.0 (rg5200@nyu.edu)"}


def api_get(params):
    url = API + "?" + urllib.parse.urlencode({**params, "format": "json"})
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def get_category_members(category, limit):
    pages = []
    cont = {}
    while len(pages) < limit:
        data = api_get({"action": "query", "list": "categorymembers",
                        "cmtitle": f"Category:{category}", "cmtype": "page",
                        "cmlimit": min(500, limit - len(pages)), **cont})
        members = data["query"]["categorymembers"]
        pages.extend(m["title"] for m in members)
        print(f"  fetched {len(pages)} category members so far...", file=sys.stderr)
        if "continue" not in data or not members:
            break
        cont = data["continue"]
        time.sleep(0.1)
    return pages[:limit]


def get_redirects_batch(titles):
    """Return dict title -> [redirect_title, ...] for a batch of up to 50 titles."""
    data = api_get({"action": "query", "titles": "|".join(titles),
                    "prop": "redirects", "rdlimit": "max", "rdnamespace": "0"})
    result = {}
    for page in data["query"]["pages"].values():
        t = page.get("title", "")
        rds = [r["title"] for r in page.get("redirects", [])
               if r["title"] != t and len(r["title"]) <= 200]
        if rds:
            result[t] = rds
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--category", default="English-language films",
                    help="Wikipedia category name (without 'Category:' prefix)")
    ap.add_argument("--pages", type=int, default=500,
                    help="number of category members to fetch")
    ap.add_argument("--limit", type=int, default=1000,
                    help="max number of output pairs")
    ap.add_argument("--max-redir-per-page", type=int, default=10,
                    help="max redirects to use per page")
    ap.add_argument("--out", default="out_sample")
    ap.add_argument("--cls", default="Film", help="class name for the output subfolder")
    args = ap.parse_args()

    print(f"Fetching up to {args.pages} pages from 'Category:{args.category}'...",
          file=sys.stderr)
    pages = get_category_members(args.category, args.pages)
    print(f"Got {len(pages)} pages.", file=sys.stderr)

    print("Fetching redirects (batches of 50)...", file=sys.stderr)
    redir = {}
    for i in range(0, len(pages), 50):
        batch = pages[i:i + 50]
        redir.update(get_redirects_batch(batch))
        print(f"  processed {min(i + 50, len(pages))}/{len(pages)} pages, "
              f"{len(redir)} have redirects", file=sys.stderr, end="\r")
        time.sleep(0.1)
    print(file=sys.stderr)
    print(f"{len(redir)} pages have at least one redirect.", file=sys.stderr)

    # Build (current, redirect) pairs
    pairs = []
    for current in pages:
        for rd in redir.get(current, [])[:args.max_redir_per_page]:
            pairs.append((current, rd))
            if len(pairs) >= args.limit:
                break
        if len(pairs) >= args.limit:
            break

    print(f"Generated {len(pairs)} pairs.", file=sys.stderr)

    out_dir = os.path.join(args.out, args.cls)
    os.makedirs(out_dir, exist_ok=True)

    left_titles = list(dict.fromkeys(p[0] for p in pairs))  # dedupe, preserve order
    left_id = {t: i for i, t in enumerate(left_titles)}

    with open(os.path.join(out_dir, "left.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "title"])
        for t, i in left_id.items():
            w.writerow([i, t])

    with open(os.path.join(out_dir, "right.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "title"])
        for i, (_, rd) in enumerate(pairs):
            w.writerow([i, rd])

    with open(os.path.join(out_dir, "gt.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id_l", "title_l", "id_r", "title_r"])
        for i, (cur, rd) in enumerate(pairs):
            w.writerow([left_id[cur], cur, i, rd])

    print(f"Written to {out_dir}/", file=sys.stderr)
    print("\nSample pairs (first 30):")
    for cur, rd in pairs[:30]:
        print(f"  {rd!r:50s} -> {cur!r}")


if __name__ == "__main__":
    main()
