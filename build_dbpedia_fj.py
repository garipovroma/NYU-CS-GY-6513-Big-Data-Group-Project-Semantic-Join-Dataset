#!/usr/bin/env python3
"""
Build AutoFJ-style fuzzy-join datasets from DBpedia snapshots, on entity
types that do NOT appear in the AutoFJ benchmark.

Recipe (same as Auto-FuzzyJoin, Li et al. SIGMOD 2021):
  * Take the newest snapshot. For each DBpedia ontology class, the LEFT table
    is the names of all entities of that class (the "reference table").
  * For each older snapshot, find entities (matched by Wikipedia page ID,
    which survives article renames) whose name was different back then.
    Those old names form the RIGHT table; ground truth links each old name
    to the entity's current name.

Output, per class, in exactly the AutoFJ format:
  out/<Class>/left.csv   id,title
  out/<Class>/right.csv  id,title
  out/<Class>/gt.csv     id_l,title_l,id_r,title_r
  out/<Class>/gt_meta.csv   extra provenance (page id, which snapshot)
  out/summary.csv           one row per class with sizes
  out/dropped.csv           counts of rows removed by each filter

Typical run (on a machine with internet access and ~10 GB disk):
  python build_dbpedia_fj.py --autofj-dir AutomaticFuzzyJoin/src/autofj/benchmark \
      --snapshots 3.9 2014 2015-10 2016-10 --cache cache --out out
"""

import argparse
import bz2
import csv
import gzip
import hashlib
import os
import random
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict

ONT = "http://dbpedia.org/ontology/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
PAGE_ID = "http://dbpedia.org/ontology/wikiPageID"

# ---------------------------------------------------------------- download


def candidate_urls(base, version, name):
    """Old DBpedia releases used slightly different layouts and extensions.
    3.9 / 2014:          <base>/<v>/en/<name>_en.nt.bz2
    2015-04 .. 2016-10:  <base>/<v>/core-i18n/en/<name>_en.ttl.bz2
    We just try the plausible combinations in order."""
    for sub in ("core-i18n/en", "en"):
        for ext in ("ttl", "nt"):
            yield f"{base}/{version}/{sub}/{name}_en.{ext}.bz2"


def fetch(base, version, name, cache):
    """Return local path for dataset `name` of `version`, downloading if needed.
    Anything already in cache/<version>/ named <name>_en.(ttl|nt)(.bz2|.gz)?
    is used as-is, so files can also be placed there by hand."""
    vdir = os.path.join(cache, version)
    os.makedirs(vdir, exist_ok=True)
    for ext in ("ttl.bz2", "nt.bz2", "ttl.gz", "nt.gz", "ttl", "nt"):
        p = os.path.join(vdir, f"{name}_en.{ext}")
        if os.path.exists(p):
            return p
    errors = []
    for url in candidate_urls(base, version, name):
        dest = os.path.join(vdir, os.path.basename(url))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dbpedia-fj-builder/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                total = int(r.headers.get("Content-Length") or 0)
                part = dest + ".part"
                done = 0
                with open(part, "wb") as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if total:
                            print(f"\r  {os.path.basename(url)} [{version}] "
                                  f"{done/1e6:.0f}/{total/1e6:.0f} MB", end="", file=sys.stderr)
                print(file=sys.stderr)
                os.replace(part, dest)
                return dest
        except urllib.error.HTTPError as e:
            errors.append(f"{url} -> HTTP {e.code}")
        except urllib.error.URLError as e:
            errors.append(f"{url} -> {e.reason}")
    raise SystemExit(f"Could not download {name} for {version}:\n  " + "\n  ".join(errors)
                     + f"\nDownload it manually into {vdir}/ and re-run.")


# ---------------------------------------------------------------- parsing

TRIPLE = re.compile(r'^<([^>]*)>\s+<([^>]*)>\s+(.*?)\s*\.\s*$')
LITERAL = re.compile(r'^"(.*)"(?:@[A-Za-z0-9-]+|\^\^<[^>]*>)?$', re.S)
ESC = re.compile(r'\\(u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[tbnrf"\'\\])')
SIMPLE = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f", '"': '"', "'": "'", "\\": "\\"}


def unescape(s):
    def rep(m):
        g = m.group(1)
        if g[0] in "uU":
            try:
                return chr(int(g[1:], 16))
            except ValueError:
                return m.group(0)
        return SIMPLE[g]
    return ESC.sub(rep, s)


def open_any(path):
    if path.endswith(".bz2"):
        return bz2.open(path, "rt", encoding="utf-8", errors="replace")
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def triples(path, predicate):
    """Yield (subject, object) for lines with the given predicate."""
    n = 0
    with open_any(path) as f:
        for line in f:
            if predicate not in line:
                continue
            m = TRIPLE.match(line)
            if not m or m.group(2) != predicate:
                continue
            n += 1
            if n % 2_000_000 == 0:
                print(f"    ...{n:,} triples from {os.path.basename(path)}", file=sys.stderr)
            yield m.group(1), m.group(3)


def literal(obj):
    m = LITERAL.match(obj)
    return unescape(m.group(1)) if m else None


def load_types(path):
    """uri -> set of DBpedia ontology class local names."""
    types = defaultdict(set)
    for s, o in triples(path, RDF_TYPE):
        if o.startswith("<" + ONT):
            types[s].add(o[len(ONT) + 1:-1])
    return types


def load_page_ids(path, keep_uris=None, keep_ids=None):
    """uri -> page id, filtered either by uri or by page id."""
    out = {}
    for s, o in triples(path, PAGE_ID):
        if keep_uris is not None and s not in keep_uris:
            continue
        v = literal(o)
        if v is None or not v.lstrip("-").isdigit():
            continue
        pid = int(v)
        if keep_ids is not None and pid not in keep_ids:
            continue
        out[s] = pid
    return out


def load_labels(path, keep_uris):
    out = {}
    for s, o in triples(path, RDFS_LABEL):
        if s in keep_uris:
            v = literal(o)
            if v:
                out[s] = v.strip()
    return out


# ---------------------------------------------------------------- helpers


def norm(s):
    return " ".join(s.lower().split())


def load_autofj(autofj_dir):
    """Return (class names, set of normalized titles) used by AutoFJ."""
    classes, titles = set(), set()
    for d in sorted(os.listdir(autofj_dir)):
        p = os.path.join(autofj_dir, d)
        if not os.path.isdir(p):
            continue
        classes.add(d)
        for fn in ("left.csv", "right.csv"):
            fp = os.path.join(p, fn)
            if os.path.exists(fp):
                with open(fp, newline="", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        titles.add(norm(row["title"]))
    if not classes:
        raise SystemExit(f"No AutoFJ datasets found in {autofj_dir}")
    return classes, titles


def split_of(cls, dev_frac, seed):
    h = int(hashlib.md5(f"{seed}:{cls}".encode()).hexdigest(), 16) % 10_000
    return "dev" if h < dev_frac * 10_000 else "train"


BAD_PREFIXES = ("list of ", "lists of ", "index of ", "outline of ")


def usable(title):
    t = title.lower()
    return bool(title) and not t.startswith(BAD_PREFIXES) and len(title) <= 200


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--autofj-dir", required=True,
                    help="path to AutoFJ benchmark folder (…/src/autofj/benchmark)")
    ap.add_argument("--snapshots", nargs="+", default=["3.9", "2014", "2015-10", "2016-10"],
                    help="DBpedia versions, oldest first; the LAST one is the reference (left) snapshot")
    ap.add_argument("--types", choices=["direct", "transitive"], default="direct",
                    help="direct: most specific class only (closest to AutoFJ). "
                         "transitive: also parent classes (Stadium entities also count as Place, ...)")
    ap.add_argument("--classes", nargs="*", default=None,
                    help="only build these classes (default: every class that passes --min-right)")
    ap.add_argument("--min-right", type=int, default=20, help="skip classes with fewer matched right rows")
    ap.add_argument("--min-left", type=int, default=100, help="skip classes with fewer left rows")
    ap.add_argument("--max-left", type=int, default=7000, help="subsample left to this size (AutoFJ max ~6.9k)")
    ap.add_argument("--max-right", type=int, default=1200, help="subsample right to this size (AutoFJ max ~1.2k)")
    ap.add_argument("--dev-frac", type=float, default=0.2, help="fraction of classes assigned to dev split")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--base-url", default="https://downloads.dbpedia.org")
    ap.add_argument("--cache", default="cache")
    ap.add_argument("--out", default="out")
    ap.add_argument("--download-only", action="store_true",
                    help="only fetch files into --cache and exit (for login/transfer nodes with internet)")
    args = ap.parse_args()

    if args.download_only:
        *older, newest = args.snapshots
        tname = "instance_types_transitive" if args.types == "transitive" else "instance_types"
        fetch(args.base_url, newest, tname, args.cache)
        for v in args.snapshots:
            fetch(args.base_url, v, "page_ids", args.cache)
            fetch(args.base_url, v, "labels", args.cache)
        print("All files downloaded.", file=sys.stderr)
        return

    rng = random.Random(args.seed)
    autofj_classes, autofj_titles = load_autofj(args.autofj_dir)
    print(f"AutoFJ: {len(autofj_classes)} classes excluded, {len(autofj_titles):,} titles blocked",
          file=sys.stderr)

    *older, newest = args.snapshots
    if not older:
        raise SystemExit("Need at least two snapshots.")

    # ---- newest snapshot: types -> page ids -> labels
    print(f"[{newest}] loading types", file=sys.stderr)
    tname = "instance_types_transitive" if args.types == "transitive" else "instance_types"
    types = load_types(fetch(args.base_url, newest, tname, args.cache))
    wanted_classes = set(args.classes) if args.classes else None
    types = {u: {c for c in cs if c not in autofj_classes and c != "Thing"
                 and (wanted_classes is None or c in wanted_classes)}
             for u, cs in types.items()}
    types = {u: cs for u, cs in types.items() if cs}
    print(f"[{newest}] {len(types):,} typed entities in candidate classes", file=sys.stderr)

    print(f"[{newest}] loading page ids", file=sys.stderr)
    new_pid = load_page_ids(fetch(args.base_url, newest, "page_ids", args.cache), keep_uris=types)
    print(f"[{newest}] loading labels", file=sys.stderr)
    new_label = load_labels(fetch(args.base_url, newest, "labels", args.cache), set(new_pid))

    # page id -> (current name, classes)
    entity = {}
    for u, pid in new_pid.items():
        lab = new_label.get(u)
        if lab and usable(lab):
            entity[pid] = (lab, types[u])
    del types, new_pid, new_label
    wanted_ids = set(entity)
    print(f"[{newest}] {len(entity):,} labelled entities", file=sys.stderr)

    # ---- older snapshots: page ids -> labels, keep names that differ
    old_names = defaultdict(dict)  # pid -> {old name: first snapshot it appeared in}
    for v in older:
        print(f"[{v}] loading page ids", file=sys.stderr)
        pid_of = load_page_ids(fetch(args.base_url, v, "page_ids", args.cache), keep_ids=wanted_ids)
        print(f"[{v}] loading labels", file=sys.stderr)
        lab_of = load_labels(fetch(args.base_url, v, "labels", args.cache), set(pid_of))
        changed = 0
        for u, pid in pid_of.items():
            old = lab_of.get(u)
            if old and usable(old) and old != entity[pid][0] and old not in old_names[pid]:
                old_names[pid][old] = v
                changed += 1
        print(f"[{v}] {changed:,} renamed entities found", file=sys.stderr)

    # ---- assemble per class
    by_class = defaultdict(list)
    for pid, (name, classes) in entity.items():
        for c in classes:
            by_class[c].append(pid)

    os.makedirs(args.out, exist_ok=True)
    summary, dropped_rows = [], []
    for cls in sorted(by_class):
        drops = defaultdict(int)
        pids = by_class[cls]

        # left: current names, minus anything AutoFJ contains; dedupe on name
        left, seen = {}, set()
        for pid in pids:
            name = entity[pid][0]
            if norm(name) in autofj_titles:
                drops["left_in_autofj"] += 1
                continue
            if name in seen:
                drops["left_duplicate_name"] += 1
                continue
            seen.add(name)
            left[pid] = name
        left_names_norm = {norm(n): pid for pid, n in left.items()}

        # right: old names of entities still in left
        pairs = []  # (pid, old, snapshot)
        right_seen = set()
        for pid in left:
            for old, snap in old_names.get(pid, {}).items():
                n = norm(old)
                if n in autofj_titles:
                    drops["right_in_autofj"] += 1
                    continue
                other = left_names_norm.get(n)
                if other is not None and other != pid:
                    # old name is now another entity's name -> ambiguous ground truth
                    drops["right_is_other_left_name"] += 1
                    continue
                if old in right_seen:
                    drops["right_duplicate_name"] += 1
                    continue
                right_seen.add(old)
                pairs.append((pid, old, snap))

        if len(pairs) > args.max_right:
            drops["right_subsampled"] += len(pairs) - args.max_right
            pairs = rng.sample(pairs, args.max_right)

        # subsample left but always keep matched entities
        matched = {p for p, _, _ in pairs}
        if len(left) > args.max_left:
            rest = [p for p in left if p not in matched]
            k = max(0, args.max_left - len(matched))
            keep = matched | set(rng.sample(rest, min(k, len(rest))))
            drops["left_subsampled"] += len(left) - len(keep)
            left = {p: left[p] for p in left if p in keep}

        dropped_rows.append({"class": cls, **drops})
        if len(pairs) < args.min_right or len(left) < args.min_left:
            continue

        d = os.path.join(args.out, cls)
        os.makedirs(d, exist_ok=True)
        lids = list(left)
        rng.shuffle(lids)
        lid = {pid: i for i, pid in enumerate(lids)}
        rng.shuffle(pairs)
        with open(os.path.join(d, "left.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "title"])
            for pid in lids:
                w.writerow([lid[pid], left[pid]])
        with open(os.path.join(d, "right.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "title"])
            for i, (_, old, _) in enumerate(pairs):
                w.writerow([i, old])
        with open(os.path.join(d, "gt.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id_l", "title_l", "id_r", "title_r"])
            for i, (pid, old, _) in enumerate(pairs):
                w.writerow([lid[pid], left[pid], i, old])
        with open(os.path.join(d, "gt_meta.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id_l", "id_r", "wiki_page_id", "old_snapshot", "new_snapshot"])
            for i, (pid, _, snap) in enumerate(pairs):
                w.writerow([lid[pid], i, pid, snap, newest])

        summary.append({"class": cls, "split": split_of(cls, args.dev_frac, args.seed),
                        "left": len(lids), "right": len(pairs), "gt": len(pairs)})

    with open(os.path.join(args.out, "summary.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["class", "split", "left", "right", "gt"])
        w.writeheader()
        w.writerows(summary)
    keys = sorted({k for r in dropped_rows for k in r if k != "class"})
    with open(os.path.join(args.out, "dropped.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["class"] + keys, restval=0)
        w.writeheader()
        w.writerows(dropped_rows)

    tot = sum(r["gt"] for r in summary)
    print(f"\nWrote {len(summary)} datasets, {tot:,} ground-truth pairs -> {args.out}/", file=sys.stderr)


if __name__ == "__main__":
    main()
