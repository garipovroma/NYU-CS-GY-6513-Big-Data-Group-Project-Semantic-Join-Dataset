# Semantic Join Training Data

Training data for a semantic join operator — pairs of strings that refer to the same real-world entity but are written differently (abbreviations, former names, alternate spellings, foreign-language titles, codes, etc.).

## Data

**`out_wikidata/`** — 456,370 ground-truth pairs across 37 entity classes, in [AutoFJ](https://github.com/chu-data-lab/AutomaticFuzzyJoin) format.

Each class folder contains:
- `left.csv` — canonical names (`id, title`)
- `right.csv` — alternate names (`id, title`)
- `gt.csv` — ground truth links (`id_l, title_l, id_r, title_r`)

### Classes

| Class | Pairs | Left items | Description |
|---|---|---|---|
| **Gene** | 49,058 | 17,594 | Gene names and their synonyms / symbols (e.g. `TP53` ↔ `tumor protein p53`) |
| **Protein** | 61,164 | 17,467 | Protein names, gene symbols, and alternate identifiers |
| **Company** | 85,353 | 202,055 | Company names including former names, abbreviations, and trade names |
| **Ship** | 37,704 | 68,839 | Vessel names including pennant numbers and alternate designations |
| **Airport** | 24,313 | 20,848 | Airport names with IATA codes, ICAO codes, and alternate names (e.g. `Charles de Gaulle Airport` ↔ `CDG`) |
| **FootballClub** | 12,384 | 29,214 | Football club names including short forms and former names |
| **Film** | 11,171 | 22,365 | Film titles including original-language titles and alternate releases |
| **University** | 10,458 | 12,705 | University names including abbreviations and former names (e.g. `MIT` ↔ `Massachusetts Institute of Technology`) |
| **VideoGame** | 9,360 | 23,382 | Video game titles including regional release names |
| **Museum** | 11,006 | 29,021 | Museum names including former names and common short forms |
| **Newspaper** | 12,005 | 34,531 | Newspaper names including former titles |
| **Island** | 13,075 | 79,175 | Island names including alternate and historical names |
| **Mountain** | 12,023 | 297,164 | Mountain names including local-language and historical names |
| **River** | 20,177 | 225,539 | River names including alternate and historical names |
| **Band** | 13,104 | 77,193 | Music group names including former names and alternate spellings |
| **Magazine** | 4,811 | 20,102 | Magazine names including former titles |
| **Hospital** | 5,596 | 22,110 | Hospital names including former names and common abbreviations |
| **School** | 5,766 | 172,106 | School names including short forms and former names |
| **PoliticalParty** | 4,623 | 12,968 | Political party names including abbreviations and former names |
| **RailwayStation** | 11,921 | 26,873 | Railway station names including codes and alternate names |
| **Lake** | 7,714 | 121,062 | Lake names including alternate and historical names |
| **City** | 6,562 | 7,787 | City names including former names and alternate spellings |
| **Bridge** | 3,279 | 20,856 | Bridge names including former names |
| **TVSeries** | 3,624 | 21,640 | TV series titles including alternate and regional names |
| **Album** | 1,776 | 21,290 | Music album titles including alternate releases |
| **Song** | 1,530 | 12,419 | Song titles including alternate and translated titles |
| **Award** | 5,555 | 17,473 | Award names including former names and abbreviations |
| **Anime** | 2,073 | 3,395 | Anime titles including romanizations and English releases |
| **Stadium** | 1,614 | 4,988 | Stadium names including former (sponsored) names |
| **SportsLeague** | 1,064 | 3,201 | Sports league names including abbreviations and former names |
| **Festival** | 1,491 | 4,618 | Festival names including former names |
| **Drug** | 798 | 843 | Drug names including generic, brand, and INN names |
| **Artwork** | 792 | 20,470 | Artwork titles including alternate and translated titles |
| **AutomobileModel** | 2,571 | 11,107 | Automobile model names including regional variants |
| **Aircraft** | 617 | 2,828 | Aircraft names including alternate designations |
| **Book** | 177 | 1,357 | Book titles including alternate and translated titles |
| **TennisTournament** | 61 | 320 | Tennis tournament names including former names |

### Summary

```
Total pairs:      456,370
Total classes:    37
Total left items: ~1.3M unique canonical entities
```

## How the data was obtained

Each pair `(left_title, right_title)` comes from a single Wikidata entity that has two different English-language name strings attached to it:

- `rdfs:label` — the primary Wikidata label → becomes `left_title` (canonical name)
- `skos:altLabel` — a Wikidata alias → becomes `right_title` (alternate name)

Since both strings are attached to the same Wikidata item (identified by its Q-number), the ground truth is exact and verifiable.

## AutoFJ filtering

The [AutoFJ benchmark](https://github.com/chu-data-lab/AutomaticFuzzyJoin) is our evaluation set, so any entity name that appears there must not appear in this training data.

The filter works as follows:

1. All titles from every `left.csv` and `right.csv` in the AutoFJ benchmark are collected into a blocked set (~163,847 normalised strings).
2. Normalisation: lowercase + collapse whitespace (so `"Charles De Gaulle"` and `"charles de gaulle"` are treated as the same string).
3. During dataset construction, any canonical name or alias whose normalised form is in the blocked set is silently dropped — both from the left table and from the right table.

This is a **name-level** (entity-level) filter: even if a class name overlaps with AutoFJ (e.g. both have a "Museum" class), no specific entity name that AutoFJ contains will appear here.

## Scripts

| Script | Description |
|---|---|
| `build_wikidata_fj.py` | Builds the dataset above. Configurable classes and limits, 4 parallel workers, resume-safe. |
| `build_dbpedia_fj.py` | Alternative builder using DBpedia snapshots (same construction as AutoFJ itself). Requires access to `downloads.dbpedia.org`. |
| `sample_wikipedia.py` | Samples Wikipedia redirect pages as match pairs, good for Film/Album year-based categories. |

### Re-running

```bash
# clone AutoFJ for the entity-level filter
git clone --depth 1 https://github.com/chu-data-lab/AutomaticFuzzyJoin.git

python3 build_wikidata_fj.py \
    --autofj-dir AutomaticFuzzyJoin/src/autofj/benchmark \
    --workers 4 \
    --resume \
    --out out_wikidata
```
