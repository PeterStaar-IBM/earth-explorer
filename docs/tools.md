# Tools

A **tool** is something a chat model can do, often with an online [service](services.md). You can turn each tool on or off; a model only gets the tools that are on, and a tool is off when a service that it needs is off.

Type `/tools` to see what a model can do. The tools are in groups, such as **Globe** or **Read documents**, and one that belongs to two groups is in both, with the same switch. Click a tool to see its inputs, what it changes, and why a model can't use it now:

| Tool | What it does |
| --- | --- |
| `search_places` | Compares the places that match a name |
| `show_place` | Moves the globe to a place |
| `find_features` | Finds things on the map, such as airports or oil wells, in areas or within a distance of a place |
| `search_wikidata` | Finds things with an article, such as oil fields or volcanoes |
| `show_markers` | Shows the rows of tables on the globe, with a list beside it, or says that they have no locations |
| `measure_distance` | Calculates the distance between places, in a straight line |
| `draw_circle` | Draws a circle with a radius around a place |
| `create_table` | Makes a new table from values that you give |
| `edit_table` | Adds, changes and deletes rows and columns of a table |
| `query_tables` | Filters, calculates and combines tables, and can save the result, as a new table or as the next version of one |
| `make_chart` | Draws a histogram, bar, line or scatter chart of a table |
| `query_wikidata` | Runs a SPARQL query on Wikidata and saves the rows as a table, or looks up ids of items and properties |
| `search_web` | Searches the web |
| `read_webpage` | Reads a web page or a PDF, converts it with Docling, and saves it in the library. A PDF needs Docling's models, and at most 100 pages and 50 MB, also when `/library add` saved the address before. It converts only in the app: a model never sends a file to Docling Serve. If `/library add` saved the address before, in any format, such as Markdown, it gives that document: you added it, so nothing is downloaded or converted, and `read_document` could read it too |
| `read_document` | Reads more of a document, finds words in it, saves one of its tables as a table, or looks at one of its pictures, with what was measured in it. With the text come its `places`, such as `e12 p3 text: Porosity was…`: element 12 of this version, on page 3. With `place`, such as `e12`, or `e40:r3c2` for a cell of a table, the model gets that element exactly as the document has it, with its section and the headers of a cell. `contents` gives all headings with their places, pages and levels, 200 at a time, and `section` the text below one of them. A model that can see images (Vision in `/model`) gets the image; other models get the caption |
| `locate_map` | Finds where a map or a cross-section in a document is on Earth, adds the locations to its picture, and can show them on the globe. See [Maps and charts in documents](#maps-and-charts-in-documents) |
| `show_picture_places` | Shows the locations that a picture of a document has on the globe, or those of all pictures of a document or of a job **Locate maps** |
| `read_chart` | Turns a line, scatter, bar or pie chart in a document into a table, and adds it to its picture |
| `check_molecule` | Checks the SMILES of a molecule, and draws it next to the picture that it was read from. See [Materials in documents](#materials-in-documents) |
| `save_materials` | Saves the materials of a document with their properties, compositions and how they are made, in the document itself |
| `read_materials` | Shows the materials that were saved in a document, and can make a table of them |
| `search_pubchem` | Looks up a molecule by its name, SMILES, InChIKey or formula |
| `search_crystals` | Looks up crystal structures by their formula or elements |
| `list_assets` | Finds tables and documents, also from other sessions, or those of a collection |
| `list_jobs` | Shows the background jobs, the documents they made, and why items failed. It only reads |
| `edit_document_metadata` | Sets or removes the title and metadata of documents, never their content |
| `propose_job_action` | Proposes to start, cancel, stop, resume or retry a job. Only you can do it |
| `prepare_analysis_job` | Prepares a background job that asks a model about many documents. Only you can start it. It can extract metadata and references, classify documents by type or with your labels, extract a table, gather values, summarize, classify and describe pictures, describe tables and repair headings |
| `prepare_agent_task` | Prepares a background job in which an agent compares places of one kind in 2 to 4 regions, and makes one table. Only you can start it |
| `identify` | Tells what an ID is: a job, a collection, a document, a table or a session. It only reads |
| `list_collections` | Shows the collections, with their descriptions and topics. It only reads |
| `propose_collection_description` | Drafts the description and topics of a collection. Only you can save it |
| `propose_collection_change` | Proposes documents and tables to add to a collection, or to take out. Only you can apply it |
| `clear_map` | Removes everything from the map |
| `show_view` | Opens the collections, jobs, documents, tables or the globe left of the chat, or one of them, such as picture 3 of a document. If you went elsewhere since your question, or are editing, you get a button for it |
| `ask_agent` | Gives a question to another agent, and gets its answer. Only an agent that [may ask others](guide.md#agents-that-ask-each-other) has it |

Good to know:

- A model can take up to 100 steps for one question (`tool_steps` in `models.yaml`). The chat shows each tool it uses and what came out.
- Click a result to fly to it, or **Source** to open its page in your browser.
- **What a model may do is decided when you ask.** It only hears of the tools, inputs and operations that it may use, and the app refuses any other. A tool or service that you turn off stops at once. One that you turn on is for the next question.
- More than 300 results are grouped into hexagons: the darker, the more results. Zoom in or click a hexagon to see single dots.
- **Results are often incomplete.** Volunteers edit OpenStreetMap and Wikidata, and a search loads at most 100,000 results from OpenStreetMap or 2,000 from Wikidata.
- The public Overpass server is often busy. The app waits and tries again up to three times.

| Tool | Needs | Better with |
| --- | --- | --- |
| `search_places`, `show_place`, `measure_distance`, `draw_circle` | Nominatim or Open-Meteo | Wikidata |
| `find_features` | Nominatim and Overpass | – |
| `search_wikidata` | Nominatim and Wikidata | – |
| `query_wikidata` | Wikidata | – |
| `search_web` | Web search | – |
| `read_webpage` | Web pages | – |
| `search_pubchem` | PubChem | – |
| `search_crystals` | Open Materials Database, Materials Project or OQMD | – |
| `show_markers`, `create_table`, `edit_table`, `query_tables`, `make_chart`, `read_document`, `locate_map`, `show_picture_places`, `read_chart` (to measure, the model needs Vision), `check_molecule`, `save_materials`, `read_materials`, `list_assets`, `list_jobs`, `edit_document_metadata`, `propose_job_action`, `prepare_analysis_job`, `prepare_agent_task` (what the agent needs is said before Start), `identify`, `list_collections`, `propose_collection_description`, `propose_collection_change`, `clear_map`, `show_view`, `ask_agent` (each agent needs what its own tools need) | – | – |

## Wikidata queries

A model can write SPARQL for anything in Wikidata, also things without a place, such as "a table of all geological ages with their start and end". You can also give it a query. It looks up the ids it needs, and the rows become a table: items become ids with a link, numbers stay numbers, and coordinates become `latitude` and `longitude`.

## Tables that tools make

`find_features`, `search_wikidata` and `query_wikidata` save their results as tables, and `create_table`, `edit_table`, `query_tables` and `read_document` can make new tables. A tool answers the model with a reference such as `3f0c1a2b_v1`, which other tools and the chat links use. The same search within a day uses the saved table; a new search makes a new version of it.

`list_assets` shows the model the latest 40 tables and 40 documents, and the collections of each. When there are more, it gives the model a cursor for the next 40. With `collection_id` (the whole UUID, found exactly) or `collection` (a name), it shows only the members of that collection.

## Maps and charts in documents

A model is good at seeing what a picture shows, and bad at reading exact positions. So with `locate_map` and `read_chart` the model says what is where, in pixels, and the app calculates the rest (`georeference.py` and `chart_reading.py`). The model then gets the picture back with what was used drawn over it, to correct itself. A model that can't see images gets an error, and nothing is measured.

**`locate_map`** needs one of these from a map: two numbers on each edge, two places far from each other, or one place with the scale bar and north. What is left over checks the rest. It takes the simplest fit, in which the map is only moved, turned and scaled, and another one only when that fits much better.

- The answer is `checked` when there was something to check it with, and otherwise `approximate`. When something is missing or contradicts, there is no position, and the error says what.
- `uncertainty_km` says how far a position can be off by how well pixels can be read. It doesn't know of a wrong place, or of a map that was drawn roughly.
- Distances are on a sphere, which is at most 0.5% off. Printed grids in meters, such as UTM, can't be used: use known places instead.
- **A section**, a cut through the ground, is placed along a line on the surface: between two places on it, or from one with the scale and the direction. Its vertical axis, such as the depth, becomes a column. The globe shows the line and the points on it.

**`read_chart`** finds each line, dot, bar or slice by its color. Axes can be linear or logarithmic, with a second one at the right. Bars can stand, lie or be stacked. Numbers that are printed on bars or slices count more than what is measured. A number of an axis is put on its grid line when it is close to one. When colors don't tell the series apart, the model gives the points, and the table says `picked`. Dots that overlap count as one.

**Where it is saved:** with `save_in_document`, the table goes into the picture in the document, in DocLang's `<tabular>`. This makes a new version; the earlier ones stay as they are. Data that is there already is only replaced with `replace`. DocLang gives every picture with such a table the class `chart`, also a map; its label, such as `geographical_map`, stays. The Library shows the table below the picture, with **Show on the globe** when it has positions. With `save_as`, it is saved as a table too.

## Materials in documents

The model says what something means and where it is written, and the app looks it up in the document (`materials.py`). A name, a quote or a number that is not at its place is refused, and the rest is saved. The app then finds the other mentions of each name itself. Names count as they are written, so Co is not CO. An identifier, such as a CID or a formula, must be in the document, come from a picture, or have been looked up since the app started, because models often remember them wrongly. A short word such as “In” is only a mention where the model says so.

**`check_molecule`** checks a SMILES with RDKit, and gives its formula, weight and InChIKey. With a picture, the model gets an image of the picture next to a drawing of the SMILES, to compare them. Only a structure that was compared like this can be saved for a picture. An open place of a Markush structure is `*`, and can have a name: `*c1ccccc1 |$R1;;;;;;$|`. For a large molecule, the model gives the CID of a compound that it looked up, as it can't copy a long SMILES without mistakes, and says where R is: `open_place` with `{"on": "Co"}` or `{"instead_of": "C#N"}`. PubChem writes a metal beside its ligands, without bonds to them, so the drawing has it apart.

**`save_materials`** saves everything in the annotations of the DCLX file, with DocLang: `document.xml` stays byte for byte. A document that has annotations of others keeps them. Saving the same again changes nothing, and `remove` takes something out.

| In the file | What it is |
| --- | --- |
| Instance | A place in the document: the path of an element, and the characters of its text. For a drawn molecule, the picture |
| Entity | What it stands for: a `material`, `identifier`, `measurement`, `condition`, `amount`, `formulation`, `step` or `material_class` |
| Relation | Links two entities: `has_identifier`, `in_class`, `has_property`, `under` (a condition), `has_component`, `has_ingredient`, `of` (the material of an amount), `has_step` and `produces` |
| Property | `smiles` of a picture |

**`read_materials`** reads them, and with `save_as` makes a table with one row for each value and component.

**`search_pubchem`** and **`search_crystals`** look up what was found. The values of the crystal databases are calculated, and are never saved as values of the document. See [services.md](services.md#databases-of-molecules-and-crystals).

## Document metadata

`edit_document_metadata` sets or removes the title and metadata of up to 50 documents at a time: `title`, `entry_type` (the BibTeX entry type: `article`, `book`, `inbook`, `incollection`, `inproceedings`, `proceedings`, `phdthesis`, `mastersthesis`, `techreport`, `manual`, `unpublished` or `misc`), `document_type` (what kind of document it is, in the words of the [list of types](guide.md#types-of-documents)), `subtitle`, `authors`, `editors`, `year`, `month`, `journal`, `booktitle`, `publisher`, `address`, `volume`, `number`, `pages`, `edition`, `series`, `institution`, `school`, `organization`, `doi`, `url`, `isbn`, `issn`, `summary`, `keywords`, `language` and `note`: what a BibTeX entry needs; and `references` (the list of references, up to 1000, each as the document writes it). Each author is an object, as PubMed has them: `last_name`, `first_name`, `orcid`, `affiliations` (of this author), `equal_contribution` and `corresponding`; a plain name such as "A. Smith" is taken too. The list of all affiliations comes from the authors. `list_assets` and `identify` give the number of references, not each one. It never changes the content: no new version, and the text, pages, pictures, tables and files stay as the converter made them. A title that is given wins over the one that the converter read, also after converting again; removing it gives that one back. It needs no button. The chat saves only the fields it proposed to change when the answer finishes. Stopping the answer, hitting the tool limit or losing the model response discards the proposed edits. If someone changed a field in the meantime, the app skips that edit and reports the conflict. Each saved change records the value before and after (`metadata_changes`, in [database.md](database.md)). `list_assets` and `identify` show the metadata to the model, and the Library shows it in Details. Ask, for example, "read the first page of each document in ocr-models and find its title, authors, year, journal and DOI".

## Collections

`list_collections` shows the model the collections with their ID, descriptions, topics and number of members, 40 at a time. A model can't change a collection by itself. The three collection tools take `collection_id` or `collection`, not both: a `collection_id` that is not there fails, and is never read as a name, and a whole UUID in `collection` is an ID too. The collection open in the Collections view, or the one a Library list is filtered by, reaches the model with its `collection_id`. `propose_collection_description` only drafts a description: the chat shows it with **Save** and **Cancel**, and only **Save** writes a new version of the description document. Ask, for example, "read the documents of Tarim Basin and propose a description".

`propose_collection_change` only proposes members: documents and tables by their IDs, or all the documents that a job added. The chat lists them with **Add N documents and tables to “…”** (or **Remove …**) and **Cancel**, and nothing changes until you click the first. With `create`, the proposal is a new collection of that name, made when you click. Ask, for example, "add the documents of job c43bdddd to Oil & Gas papers and reports".

You can name anything by its ID in the chat: the full UUID of a job, a collection, a document, a table or a session, its first 8 characters (as the lists show), a reference such as `3f0c1a2b_v1`, or a job number such as `#3`. `identify` tells the model what it is and which tool to use next; it reads only the catalogue, and gives titles and names, never paths.

`list_jobs` shows the model the latest 20 jobs with their number, UUID, name and counts, or only those of a `kind` or in a `state` such as `running`, and the next 20 with a cursor. For one job, by its number, UUID or the first 8 characters of its UUID, it shows the failed items with their reasons, or with `items` all, every item with its state and the document it made, 100 at a time. It can't start, stop or change a job by itself: `propose_job_action` proposes to start, cancel, stop, resume or retry one, by its number or UUID, and the chat shows it with a button, such as **Retry job #2 “…” (7 items)**, and **Cancel**. Only the button does it, as **Start** or `/jobs` would; a start uses the overview that the model read, so a job whose overview changed since is not started. Ask, for example, "retry the failed files of job f7970126". It gives names, never paths or keys. A title or an item is only its last name: "~/clients/papers and 2 more" becomes "papers and 2 more", and `https://example.org/files/notes.md?token=…` becomes "notes.md". A reason is a fixed text for each kind of failure, such as "Docling could not convert this file.", and a message is one that the app writes itself, such as "Nothing to do.". The text of an error can hold a path, an address or a key, so only you see it, in `/jobs`.

`prepare_analysis_job` takes an `operation`, a `scope` (one of `on_screen`, `collection_id`, `documents` or `library`, and for `summarize` also `results`, the labels or rows of an earlier job), its `options` (such as the `labels` of `classify`, or the `columns` of `extract`), `parts` for some pictures or tables of one document (`classify_pictures`, `describe_pictures`, `describe_tables`, `locate_maps`, `read_charts`), and nothing else. The chat shows the overview of the job, with **Start** and **Cancel**. With `on_screen`, the app fills in the collection or document that was on screen when you asked. The overview warns when the job targets something else, including a broader scope than the open document. An answer that prepares a job can't also change metadata itself: `edit_document_metadata` is refused after it or together with it, and what it changed before is not saved. The chat says so in both cases, also when the model says that it made the change. Which session and question asked comes from the app, not from the model. See [Jobs that ask a model about documents](guide.md#jobs-that-ask-a-model-about-documents).

`prepare_agent_task` takes the `subject` (the kind of place), the `regions`, and if you have one a saved `table`, a `title` and `no_lookups`. With a table there are two agents for it, and the model can choose one with `agent`: `general` works only with the table, `geo` also looks at the map. It only gets that choice when both can do it now. The chat model can't give the agent instructions, tools, a model or limits. See [Compare regions in the background](guide.md#compare-regions-in-the-background).

A test checks that every tool of `src/backend/earth_explorer/tools.py` is in this document (`tests/backend/test_docs.py`). To add a tool, see [development.md](development.md#add-a-tool).
