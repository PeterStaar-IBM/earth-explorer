# Links between asset rows and library items: an ontology in tables

Proposal, 2026-12-24. **Nothing is built.** This plan gives five designs to review. Select one, or a combination, before work starts. Sections 7 and 8 give a recommendation and the open questions.

**Summary:** today, the app has no record that the row "Junggar Basin" in an asset and the web page "Junggar Basin - Wikipedia" in the library are about the same thing. You can only see the link if you know it. This plan stores such links as an **ontology in tables**: each table is one *type of relationship*, and each table has the string column `entity_name`. The designs differ in what they store, how the links are found, and how much the user and the model can change them.

## 1. The example

Session `2026-12-24_13-17-22` made the asset `6d366662` "Sedimentary basins in China all data" (13 rows from Wikidata) and saved the library item `08ea0d35` "Junggar Basin - Wikipedia".

| Asset row (`6d366662`) | | Library item (`08ea0d35`) | |
| --- | --- | --- | --- |
| `item` | `Q1156656` | `origin.url` | `https://en.wikipedia.org/wiki/Junggar_Basin` |
| `itemLabel` | `Junggar Basin` | `title` | `Junggar Basin - Wikipedia` |
| `instanceLabel` | `sedimentary basin` (and a second row: `depression`) | `source.html` | contains the Wikidata link `Q1156656` |

The two are the same entity, and the page says so: **its Wikidata ID is the value of the `item` column.**

## 2. What the data has now (measured)

- **The library has 8 items. All are Wikipedia pages, and each page names exactly one Wikidata ID** in its HTML (the "Wikidata item" link). The app does not keep this ID now.
- **Matches by Wikidata ID, over all 16 structured assets:** 4 assets have links to library items. `6d366662` has Junggar and Sichuan. `6e91e338` and `d80e6d76` have the same two. `dc52ebdf` has Junggar, Qaidam, Sichuan, Tarim and Turpan.
- **The ID columns have different names:** `item` (Wikidata), `wikidata_id` (OSM tag, in `d80e6d76` and `aeaa752d`) and `wikidata` (OSM tag, in `b4b6c495` and `c530a49c`). The OSM tag is a bridge between OpenStreetMap and Wikidata.
- **Names are not reliable:**
  - The asset has `Junggar Basin`, `Junggar Coalfield`, `East Junggar coalfield` and `Zhunggar coalfield`. These are different entities with similar names.
  - The library item from the URL `…/wiki/Ordos_Basin` has the title "Ordos Plateau", because Wikipedia redirected the URL. A match by name misses it.
- **Rows have no stable ID.** A version does not change, but the next version can have different rows in a different order. Row 4 of version 1 is not always row 4 of version 2. Also, one entity can have more than one row: Junggar Basin has 2 rows, one for each `instance`.
- **The column roles** `id`, `label` and `url` are already in `asset.json`. Section 1 of the assets plan already has the idea of a *collection*: a table with one row per document that links to the documents.

**Consequence:** link **entities, not rows**. A row refers to an entity through a key value (its Wikidata ID or its name). The app finds the rows of an entity at the time it shows them. All designs below follow this rule.

## 3. The shared base: the table contract

All five designs use this contract, or a part of it. It extends your idea ("each table is one type of relationship, with at least one string column `entity_name`").

**A relationship table** is a structured asset with `origin.type = "ontology"` and these columns:

| Column | Type | Required | Meaning |
| --- | --- | --- | --- |
| `entity_name` | VARCHAR | yes | The name of the subject entity, as people write it: `Junggar Basin` |
| `entity_id` | VARCHAR | no | A stable ID, if there is one: `wikidata:Q1156656`, `osm:relation/123` |
| one or more object columns | any | yes | What the subject is related to. The name tells the relation: `document`, `located_in`, `instance_of` |
| `source` | VARCHAR | yes | Who made the row: `rule:wikidata-id`, `model:<name>`, `user` |
| `evidence` | VARCHAR | no | Why: `the page links to Q1156656`, or a quote from the text |
| `confidence` | DOUBLE | no | 1.0 for an ID match or a user's choice; lower for a guess |

Rules:

- **`entity_name` is required**, so that each table can be read and joined by a person. **`entity_id` is strongly recommended**, because names are not reliable (section 2). Matching uses the ID first, then the name.
- **An ID has a prefix** (`wikidata:`, `osm:`), so that IDs from different sources cannot collide.
- **A link to an asset uses the asset ID, not the version.** The link must stay correct when the user saves a new version of the page. A version is given only when the content of that version is the evidence.
- Tables are versioned like all assets. "Folders are the truth" does not change.

**Example tables for Junggar Basin:**

`described_by` (entity → library item):

| entity_name | entity_id | document | source | evidence | confidence |
| --- | --- | --- | --- | --- | --- |
| Junggar Basin | wikidata:Q1156656 | 08ea0d35… | rule:wikidata-id | the page links to Q1156656 | 1.0 |

`instance_of`, `located_in`, `same_as`, `mentions`: the same form, with other object columns (examples in the designs below).

## 4. Where a user sees the links (the same for all designs)

| Place | What it shows |
| --- | --- |
| **Table view** | A small "links" mark on each row that has links. Click it to see the list: "Described by: Junggar Basin - Wikipedia". Click an item to open it in the DocLang viewer. |
| **Library viewer** | A panel "In your data": the rows (asset, row, label) that refer to the entity of this document. Click one to open the table at that row, or show the place on the map. |
| **Map** | The popup of a marker shows its links. |
| **Chat** | The model can read the relationship tables with `query_tables`. A new tool `links_of` gives the links of one entity (section 6). |
| **`/assets`** | Relationship tables are a separate group, "Ontology", so that they do not mix with data. |

## 5. The designs

### Design A: Computed links, nothing stored

**How it works.** The app keeps a small list of *match rules* in code. When it shows a row, it runs the rules and computes the links. Nothing is saved.

- Rule 1, **ID**: a column with the role `id`, or a known name (`item`, `wikidata`, `wikidata_id`), equals the Wikidata ID of a library item. For this, the app reads the ID once when it saves a page and keeps it in `asset.json` (`version.entity_ids`).
- Rule 2, **URL**: a column with the role `url` equals the URL of a library item (also its redirect target).
- Rule 3, **name**: the `label` column equals the title of a library item without " - Wikipedia". Its confidence is low, and the app shows it as "possible".

In DuckDB this is one view per rule: a join between the asset and a small table of library items. 16 assets and 8 documents take milliseconds.

**For:** always up to date; no data to keep correct; small (about 1–2 days); finds the 7 links of section 2 at once.
**Against:** no ontology tables, so it does not do what you asked for. A user cannot add, correct or delete a link. Only relations that a rule can find exist ("is described by"); "located in" or "mentions" are not possible.

### Design B: Relationship tables, filled by rules, the model and the user (your idea, made complete)

**How it works.** The contract of section 3, as asset tables. Three writers fill them:

1. **Rules on save.** When the app saves a library item, it reads the Wikidata ID and adds a row to `described_by`. When it saves a search result with an ID column, it adds nothing: the link comes from the join at read time (see below).
2. **The model.** A new tool `relate(relation, entity_name, entity_id?, object, evidence)` adds a row. Example: after `read_webpage` on the Junggar page, the model adds `located_in(Junggar Basin, Xinjiang)` with a quote as evidence.
3. **The user.** The tables are normal tables in the table view. The user can add, correct and delete rows. A row with `source = user` wins over the rows from the rules and the model.

**Finding the links of a row:** the app takes the `id` and `label` values of the row and looks them up in the `entity_id` and `entity_name` columns of all relationship tables. One DuckDB query over all ontology Parquet files does this.

**For:** this is your model. It is open (any new relation is a new table), the user can read and correct it, and the model can query it with SQL. The provenance (`source`, `evidence`) is stored.
**Against:** the tables can become wrong when an asset changes. A relation that has two entities (`located_in`) needs a second name column; your rule "at least `entity_name`" allows this, but the object column then has no common name. There is no central list of entities, so the same entity can have 3 spellings in 3 tables. About 4–6 days.

### Design C: An entity table as the hub, and relationship tables around it

**How it works.** Like design B, but with one special table, `entities`:

| entity_name | entity_id | type | aliases |
| --- | --- | --- | --- |
| Junggar Basin | wikidata:Q1156656 | sedimentary basin | Dzungarian Basin; 准噶尔盆地 |
| Junggar Coalfield | wikidata:Q137883023 | coal basin | |

All other relationship tables refer to entities by `entity_name` (and `entity_id`). The object column of a relation between two entities is also an entity name, for example `located_in.object_entity_name`. Two more relations connect the hub to the data:

- `appears_in` (entity → asset, column, key value): "Junggar Basin is the value `Q1156656` in column `item` of asset `6d366662`". The app finds the rows of an entity with this value. It does not use row numbers.
- `same_as` (entity → entity): "OSM `relation/…` is the same as `wikidata:Q1156656`". This joins the OSM assets (`wikidata_id`, `wikidata` columns) and the Wikidata assets.

**For:** one name and one ID for each entity, with aliases, so that "Dzungarian Basin" in a PDF also finds the asset row. Relations between entities are clean. The model can answer "what do we know about Junggar Basin?" with one query. This is the most correct form of an ontology in tables.
**Against:** more work for each new asset (its entities must go into the hub), and a question each time: is this a new entity or a known one? It needs a merge function in the app for duplicates. About 7–10 days.

### Design D: Design C, filled from the documents ("mentions")

**How it works.** Design C, and the app also reads the text of each library item. The `documents` group already has `gliner2` (for location extraction from PDFs). For each saved document, the app:

1. finds the names of places and geological units in the text (gliner2, or the model);
2. matches them to the `entities` table (by name and aliases);
3. adds rows to `mentions(entity_name, entity_id, document, section, quote)`. The section comes from the DocLang tree, so that the viewer can open the document at the right heading.

Example: the Junggar page mentions Karamay, the Tarim Basin and the Tian Shan. The rows "Tarim Basin" and "Karamay oil field" in other assets then get the link "mentioned in Junggar Basin - Wikipedia", with the section and a quote.

**For:** this is *discovery*. It finds links that no ID can give, and it works also for PDFs without a Wikidata ID. It uses the flat DocLang structure of docling PR 6042: a section is a heading and the blocks that follow it.
**Against:** it is the largest design (design C plus 5–8 days). The `documents` group must be installed (large download, models). Some names are matched wrongly, so the user must be able to reject a row (`source = user`, `confidence = 0`). It takes time for each document, so it must run in the background.

### Design E: One triple table instead of one table for each relation

**How it works.** A single table `statements(entity_name, entity_id, relation, object, object_kind, source, evidence, confidence)`. One relationship type is one value of `relation`, not one table. A view for each relation (`CREATE VIEW described_by AS SELECT … WHERE relation = 'described_by'`) gives the tables of designs B to D for reading.

**For:** a new relation needs no new table or schema. One query finds all links of an entity. It is easy to export to RDF (Wikidata, other tools).
**Against:** this is not "one table for each relationship type". The object column must be text for all relations, so its type (number, date, asset ID) is lost, or it needs one column for each type. The table view is less readable for a person.

## 6. Parts that all designs need

| Part | What | Design |
| --- | --- | --- |
| **Keep the Wikidata ID of a page** | When the app saves a web page, it reads the link "Wikidata item" (`Q…`) and the final URL after redirects, and keeps them in `asset.json`. It also reads the IDs of the 8 pages that are already saved. | All |
| **Find the key columns of an asset** | Add the role `id` to `item`, `wikidata` and `wikidata_id` (only `wikidata_id` has it now) and a prefix rule (`Q…` → `wikidata:`). | All |
| **`links_of` tool** | For the model: the links of an entity name or ID, from all rules and tables. | All |
| **Links in the table view and the library viewer** | Section 4. | All |
| **`relate` tool** | For the model: add a row to a relationship table, with evidence. | B–E |
| **The "Ontology" group in `/assets`** | Relationship tables apart from the data. | B–E |
| **Merge of entities** | Two entities in `entities` are one: keep one name, move the aliases and the relations. | C, D |

## 7. Comparison and recommendation

| | A: computed | B: relation tables | C: entity hub | D: hub + mentions | E: triples |
| --- | --- | --- | --- | --- | --- |
| Your model (one table for each relation, `entity_name`) | no | **yes** | **yes** | **yes** | views only |
| Finds Junggar row ↔ page | yes | yes | yes | yes | yes |
| User can correct a link | no | yes | yes | yes | yes |
| Relations between entities (`located_in`) | no | yes, without a fixed form | **yes** | **yes** | yes |
| Same entity with different names | no | no | **yes (aliases)** | **yes** | no |
| Finds links in the text | no | by the model only | by the model only | **yes** | by the model only |
| Can be wrong after a change | no | yes | yes | yes | yes |
| Size | 1–2 days | 4–6 days | 7–10 days | 12–18 days | 4–6 days |

**Recommendation: build in steps, so that each step is useful alone.**

1. **Step 1, design A** with the parts of section 6 for all designs. The 7 links of section 2 appear at once. This step also gives the ID data that all later steps need.
2. **Step 2, design C** (it includes B). The rule links of step 1 become rows with `source = rule:…` in `described_by`, and the user and the model can add and correct rows. Start with the relations `described_by`, `instance_of`, `located_in` and `same_as`.
3. **Step 3, design D**, only if step 2 shows that the links by ID and by the model are not sufficient. It is the most expensive step.

Design E is a possible storage form for step 2, if you prefer it to one Parquet file for each relation. My recommendation is one table for each relation, as you proposed, because the table view and SQL are then easier to read.

## 8. Questions for you

1. **Is `entity_name` alone sufficient as a key, or do you accept `entity_id` as a second recommended column?** Section 2 shows why names alone fail (Junggar Basin, Junggar Coalfield; Ordos Basin, Ordos Plateau).
2. **Are the ontology tables global (for all sessions) or for each session?** The assets are global. My recommendation is global, with the session that made a row in `source`.
3. **Who may write without a question?** Rules and the model can add rows directly, or the app can show them as "proposed" until the user accepts them.
4. **Which relations do you need first?** My proposal: `described_by`, `instance_of`, `located_in`, `same_as`; later `mentions`.
5. **Must links also go to a part of a document** (a section or a table of the Junggar page), or only to the whole document?
