# Semantic Join Training Data

Training data for a semantic join operator — pairs of strings that refer to the same real-world entity but are written differently.

## Data

**`out_wikidata/`** — 456,370 ground-truth pairs across 37 entity classes, in [AutoFJ](https://github.com/chu-data-lab/AutomaticFuzzyJoin) format.

| Class | Pairs | Examples |
|---|---|---|
| Gene | 49,058 | `TP53` ↔ `tumor protein p53` |
| Protein | 61,164 | `insulin` ↔ `INS` |
| Company | 85,353 | `Apple Inc.` ↔ `Apple Computer` |
| Airport | 24,313 | `Charles de Gaulle Airport` ↔ `CDG` |
| Ship | 37,704 | `HMS Victory` ↔ `Victory (1765)` |
| University | 10,458 | `MIT` ↔ `Massachusetts Institute of Technology` |
| Film | 11,171 | `Parasite` ↔ `Gisaengchung` |
| VideoGame | 9,360 | ... |
| + 29 more | ... | Airport, City, River, Museum, FootballClub, ... |

Each class folder contains:
- `left.csv` — canonical names (reference table)
- `right.csv` — alternate names (query table)
- `gt.csv` — ground truth links between them

All entity names that appear in the AutoFJ benchmark are filtered out to prevent overlap with the evaluation set.

## How it was obtained

Data sourced from **Wikidata** via its public SPARQL endpoint:
- `rdfs:label` → canonical English name → `left.csv`
- `skos:altLabel` → alternate English names / aliases → `right.csv`

Two entities are matched if they share the same Wikidata item URI (Q-number). This gives clean, verifiable ground truth: the alias `CDG` and `Charles de Gaulle Airport` both describe `wd:Q83422`, so they are a valid match.

Types of variation captured: abbreviations, acronyms, former names, foreign-language titles, alternate spellings, punctuation differences, ISO/IATA/ICAO codes.

## Scripts

| Script | Description |
|---|---|
| `build_wikidata_fj.py` | Builds the dataset above. Configurable classes, parallel fetching, resume-safe. |
| `build_dbpedia_fj.py` | Alternative builder using DBpedia snapshots (same approach as AutoFJ itself). Requires internet access to `downloads.dbpedia.org`. |
| `sample_wikipedia.py` | Samples Wikipedia redirect pages as match pairs. Good for Film/Album categories. |

### Re-running

```bash
python3 build_wikidata_fj.py \
    --autofj-dir AutomaticFuzzyJoin/src/autofj/benchmark \
    --workers 4 \
    --resume \
    --out out_wikidata
```
