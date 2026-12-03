#!/usr/bin/env python3
"""
Build AutoFJ-style datasets from Wikidata labels + aliases.

For each entity class, queries Wikidata SPARQL for:
  rdfs:label    -> left table  (canonical English name)
  skos:altLabel -> right table (alternate English names / aliases)

Filters any name that appears in the AutoFJ benchmark (if --autofj-dir given).

Usage:
  # full run targeting ~1M pairs, resume-safe
  python3 build_wikidata_fj.py --out out_wikidata --max-items 50000 --resume

  # with AutoFJ filter
  python3 build_wikidata_fj.py --autofj-dir AutomaticFuzzyJoin/src/autofj/benchmark \\
      --out out_wikidata --max-items 50000 --resume

  # specific classes
  python3 build_wikidata_fj.py --classes Film Drug Airport --max-items 10000 --out out_wikidata
"""

import argparse
import csv
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

SPARQL = "https://query.wikidata.org/sparql"
HEADERS = {"User-Agent": "semantic-join-builder/1.0 (academic research project)"}

# ---------------------------------------------------------------------------
# Entity classes: name -> Wikidata QID
# Ordered roughly by expected pair yield (highest first).
# ---------------------------------------------------------------------------
CLASSES = {
    # --- Science / Medicine ---
    "Drug":             "Q12140",   # generic + brand + INN names
    "Protein":          "Q8054",    # gene symbols, synonyms
    "Gene":             "Q7187",    # gene names + synonyms
    # --- Geography (codes + alternate names) ---
    "Airport":          "Q1248784", # IATA + ICAO + full name
    "Country":          "Q6256",    # ISO codes + official names + exonyms
    "City":             "Q515",     # alt spellings, former names
    "Mountain":         "Q8502",    # foreign-language names
    "River":            "Q4022",
    "Lake":             "Q23397",
    "Island":           "Q23442",
    "RailwayStation":   "Q55488",   # codes + name variants
    "Bridge":           "Q12280",
    # --- Film & TV ---
    "Film":             "Q11424",
    "TVSeries":         "Q5398426",
    "Anime":            "Q202866",
    # --- Music ---
    "Album":            "Q482994",
    "Song":             "Q7366",
    "Single":           "Q177220",
    "Band":             "Q215380",
    # --- Literature ---
    "Book":             "Q571",
    "Newspaper":        "Q11032",
    "Magazine":         "Q41298",
    # --- Games ---
    "VideoGame":        "Q7889",
    # --- Organizations ---
    "University":       "Q3918",
    "School":           "Q3914",
    "Hospital":         "Q16917",
    "Company":          "Q4830453",
    "PoliticalParty":   "Q7278",
    # --- Sports ---
    "FootballClub":     "Q476028",
    "Stadium":          "Q483110",
    "SportsLeague":     "Q623109",
    "TennisTournament": "Q13219666",
    "Race":             "Q5056037",
    # --- Culture & Art ---
    "Museum":           "Q33506",
    "Award":            "Q618779",
    "Festival":         "Q132241",
    "Artwork":          "Q838948",
    # --- Transport ---
    "Ship":             "Q11446",
    "Aircraft":         "Q11436",
    "AutomobileModel":  "Q3231690",
    # --- Nature (scientific + common names) ---
    "Taxon":            "Q16521",
}

# Per-class overrides: (max_items, alias_fetch_multiplier).
# max_items here is the natural ceiling for that class — --max-items on the
# command line acts as a hard cap and can reduce this further.
# alias_fetch_multiplier: alias rows fetched = max_items * multiplier.
CLASS_OVERRIDES = {
    "Country":          (1000,   20),
    "Drug":             (20000,  15),
    "Protein":          (20000,  15),
    "Gene":             (20000,  10),
    "Airport":          (30000,  15),
    "Taxon":            (25000,   8),  # capped to avoid SPARQL timeouts
    "RailwayStation":   (30000,   8),
    "City":             (25000,   8),
    "Film":             (25000,   5),
    "Song":             (25000,   5),
    "Single":           (25000,   5),
    "Album":            (25000,   5),
    "Book":             (25000,   5),
    "VideoGame":        (25000,   8),
    "TVSeries":         (25000,   5),
}

BAD_PREFIXES = ("list of ", "lists of ", "index of ", "outline of ")

# Rate-limit concurrent SPARQL requests to avoid 429s.
# Wikidata recommends max ~5 concurrent requests for bots.
_sparql_sem = threading.Semaphore(4)
_summary_lock = threading.Lock()


# ---------------------------------------------------------------- SPARQL

def sparql_query(query, retries=4):
    url = SPARQL + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    req = urllib.request.Request(url, headers=HEADERS)
    for attempt in range(retries):
        try:
            with _sparql_sem:
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.loads(r.read())
        except Exception as e:
            if attempt == retries - 1:
                raise
            wait = 15 * (attempt + 1)
            print(f"\n  [{attempt+1}/{retries}] error: {e} — retry in {wait}s",
                  file=sys.stderr)
            time.sleep(wait)


def fetch_page(qid, prop, var, page_size, offset):
    q = f"""
SELECT ?item ?{var} WHERE {{
  ?item wdt:P31 wd:{qid} .
  ?item {prop} ?{var} .
  FILTER(LANG(?{var}) = "en")
}}
LIMIT {page_size} OFFSET {offset}
"""
    data = sparql_query(q)
    return [(r["item"]["value"], r[var]["value"])
            for r in data["results"]["bindings"]]


def paginate(cls, qid, prop, var, page_size, max_rows):
    rows, offset = [], 0
    while len(rows) < max_rows:
        batch = fetch_page(qid, prop, var, page_size, offset)
        rows.extend(batch)
        pct = 100 * len(rows) / max_rows
        print(f"  [{cls}] {var}: {len(rows):,}/{max_rows:,} ({pct:.0f}%)",
              file=sys.stderr, end="\r")
        if len(batch) < page_size:
            break
        offset += page_size
        time.sleep(1.0)
    print(file=sys.stderr)
    return rows[:max_rows]


# ---------------------------------------------------------------- AutoFJ filter

def norm(s):
    return " ".join(s.lower().split())


def load_autofj_titles(autofj_dir):
    if not autofj_dir or not os.path.isdir(autofj_dir):
        return set()
    titles = set()
    for d in os.listdir(autofj_dir):
        p = os.path.join(autofj_dir, d)
        if not os.path.isdir(p):
            continue
        for fn in ("left.csv", "right.csv"):
            fp = os.path.join(p, fn)
            if not os.path.exists(fp):
                continue
            with open(fp, newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    titles.add(norm(row["title"]))
    return titles


def usable(title):
    t = title.lower()
    return (bool(title)
            and not any(t.startswith(b) for b in BAD_PREFIXES)
            and len(title) <= 200)


# ---------------------------------------------------------------- per-class build

def build_class(cls, qid, max_items, alias_mult, page_size,
                out_dir, blocked, min_left, min_right):
    print(f"\n[{cls}] fetching labels...", file=sys.stderr)
    label_rows = paginate(cls, qid, "rdfs:label", "label", page_size, max_items)

    item_label, label_seen = {}, set()
    for uri, label in label_rows:
        if uri in item_label or not usable(label):
            continue
        n = norm(label)
        if n in blocked or n in label_seen:
            continue
        item_label[uri] = label
        label_seen.add(n)

    print(f"[{cls}] {len(item_label):,} usable labelled items", file=sys.stderr)
    if len(item_label) < min_left:
        print(f"[{cls}] skipped — fewer than {min_left} left rows", file=sys.stderr)
        return None

    print(f"[{cls}] fetching aliases...", file=sys.stderr)
    max_alias_rows = len(item_label) * alias_mult
    alias_rows = paginate(cls, qid, "skos:altLabel", "alias",
                          page_size, max_alias_rows)

    left_norm = {norm(label): uri for uri, label in item_label.items()}
    pairs, alias_seen = [], set()
    for uri, alias in alias_rows:
        if uri not in item_label or not usable(alias):
            continue
        n = norm(alias)
        if n in blocked or alias == item_label[uri]:
            continue
        other = left_norm.get(n)
        if other is not None and other != uri:
            continue  # alias is another item's canonical name -> ambiguous
        if alias in alias_seen:
            continue
        alias_seen.add(alias)
        pairs.append((uri, alias))

    print(f"[{cls}] {len(pairs):,} pairs", file=sys.stderr)
    if len(pairs) < min_right:
        print(f"[{cls}] skipped — fewer than {min_right} right rows", file=sys.stderr)
        return None

    d = os.path.join(out_dir, cls)
    os.makedirs(d, exist_ok=True)
    left_items = list(item_label.items())
    lid = {uri: i for i, (uri, _) in enumerate(left_items)}

    with open(os.path.join(d, "left.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "title"])
        for i, (_, label) in enumerate(left_items):
            w.writerow([i, label])

    with open(os.path.join(d, "right.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "title"])
        for i, (_, alias) in enumerate(pairs):
            w.writerow([i, alias])

    with open(os.path.join(d, "gt.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id_l", "title_l", "id_r", "title_r"])
        for i, (uri, alias) in enumerate(pairs):
            w.writerow([lid[uri], item_label[uri], i, alias])

    return {"class": cls, "left": len(left_items), "right": len(pairs), "gt": len(pairs)}


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--classes", nargs="*", default=list(CLASSES.keys()),
                    help="classes to build (default: all)")
    ap.add_argument("--autofj-dir", default=None,
                    help="AutoFJ benchmark folder; its names will be blocked from output")
    ap.add_argument("--max-items", type=int, default=999_999,
                    help="hard cap on labelled items per class; CLASS_OVERRIDES apply first (default: unlimited)")
    ap.add_argument("--alias-mult", type=int, default=10,
                    help="alias fetch rows = max_items * alias_mult unless overridden (default 10)")
    ap.add_argument("--page-size", type=int, default=5000,
                    help="SPARQL page size (default 5000)")
    ap.add_argument("--min-left",  type=int, default=100)
    ap.add_argument("--min-right", type=int, default=20)
    ap.add_argument("--workers", type=int, default=4,
                    help="parallel class workers (default 4; semaphore limits SPARQL to 4 concurrent)")
    ap.add_argument("--resume", action="store_true",
                    help="skip classes whose gt.csv already exists in --out")
    ap.add_argument("--out", default="out_wikidata")
    args = ap.parse_args()

    blocked = load_autofj_titles(args.autofj_dir)
    if blocked:
        print(f"AutoFJ filter: {len(blocked):,} normalised titles blocked", file=sys.stderr)
    else:
        print("No AutoFJ dir — skipping AutoFJ filter", file=sys.stderr)

    os.makedirs(args.out, exist_ok=True)

    # load existing summary rows if resuming
    summary_path = os.path.join(args.out, "summary.csv")
    summary = []
    if args.resume and os.path.exists(summary_path):
        with open(summary_path, newline="", encoding="utf-8") as f:
            summary = list(csv.DictReader(f))
        for r in summary:
            r["left"] = int(r["left"]); r["right"] = int(r["right"]); r["gt"] = int(r["gt"])
        done = {r["class"] for r in summary}
        print(f"Resume: {len(done)} classes already done: {', '.join(sorted(done))}",
              file=sys.stderr)
    else:
        done = set()

    todo = []
    for cls in args.classes:
        if cls not in CLASSES:
            print(f"Unknown class '{cls}' — available: {', '.join(CLASSES)}",
                  file=sys.stderr)
            continue
        if cls in done:
            print(f"[{cls}] already done, skipping", file=sys.stderr)
            continue
        todo.append(cls)

    def run_class(cls):
        class_max, alias_mult = CLASS_OVERRIDES.get(cls, (args.max_items, args.alias_mult))
        max_items = min(class_max, args.max_items)
        return cls, build_class(cls, CLASSES[cls], max_items, alias_mult,
                                args.page_size, args.out, blocked,
                                args.min_left, args.min_right)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_class, cls): cls for cls in todo}
        for fut in as_completed(futures):
            cls = futures[fut]
            try:
                cls, row = fut.result()
                if row:
                    with _summary_lock:
                        summary.append(row)
                        with open(summary_path, "w", newline="", encoding="utf-8") as f:
                            w = csv.DictWriter(f, fieldnames=["class", "left", "right", "gt"])
                            w.writeheader()
                            w.writerows(summary)
                        total_so_far = sum(r["gt"] for r in summary)
                    print(f"[{cls}] done — running total: {total_so_far:,} pairs",
                          file=sys.stderr)
            except Exception as e:
                print(f"[{cls}] ERROR: {e}", file=sys.stderr)

    total = sum(r["gt"] for r in summary)
    print(f"\nFinished: {len(summary)} classes, {total:,} pairs -> {args.out}/",
          file=sys.stderr)


if __name__ == "__main__":
    main()
