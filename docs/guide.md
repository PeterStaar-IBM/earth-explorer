# Using Earth Explorer

Type a place name to fly there, or `/` for the [commands](commands.md). A long message wraps, and the box grows with it; Enter sends it and Shift+Enter starts a new line. This page is about the rest: chat models, tables, documents and sessions.

**Every view works the same way.** A list has one row for each thing: a picture, a title, one line, and a ⋯ menu. Click a row to open it. Each row shows its ID: of a UUID the first 8 characters, which every command takes; point at it for the whole ID. You can use an ID in the chat too: "add the documents of job c43bdddd to Oil & Gas papers and reports", or "what is 65aebb01?". The model looks up what the ID is (a job, a collection, a document, a table or a session) and what to do with it. It can give documents a title and metadata, such as its type, authors, year, journal, volume, pages and DOI, from what they say ("find the title, authors, year and DOI of each document in ocr-models"); it never changes their content, and Details in the Library shows what it set. It can also propose to start, stop, resume or retry a job ("retry job f7970126"). A change to a job or a collection comes as a proposal in the chat, with a button, such as **Retry** or **Add** with the list of documents, and **Cancel**: nothing changes until you click it. In Services and Tools, each row has its switch, and opens a page with its address, key and Details. What you open fills the view under one bar: ← with its title on the left, and what it can do on the right. Below the bar, **Details** folds out what the list doesn't show, as a table of names and values to read, without buttons: the whole ID, where it came from, its versions, the sessions that use it and its collections. What you can do with it is in the bar and the ⋯ menu. ←, Escape, ⌘[ (Alt+←) or the back button of a mouse goes back to the list.

## Chat models

Connect a model to ask questions such as *"What is the highest mountain in Switzerland? Show it to me."* The model answers, and can use [tools](tools.md) to search and to change the map.

Type `/model` to open the Models panel:

- **Choose a model** by clicking its row, or type `/model` with its number (in its picture) or part of its name. Each server is a heading with its address, key, and Edit and Remove. Ollama and LM Studio appear by themselves when they are running.
- **Add any other OpenAI-compatible API** with **Add server**. You can edit and remove servers there too.
- **See what each model can do,** such as using tools or reading images, and **set how much it thinks**. Less thinking gives faster answers.

Good to know:

- Choose a model with **Tools**, or it can't search or use the globe.
- **A faster first answer with Ollama:** when the app starts or you choose a model, it loads the model and lets it read the system prompt. You can already ask questions while the chat says "getting ready". The model stays in memory for 30 minutes after its last use. To free memory sooner, add for example `keep_loaded_minutes: 10` to `.local/config/models.yaml`.
- **Limits of a model:** **Limits** in `/model` sets how many tokens a question with its answer may have (its context), and how many one answer. For Ollama and LM Studio the app also reads how the model is loaded now, which is often much less than the model could do; the smallest counts. When a conversation no longer fits, the oldest questions stay out of the next request, each with all its steps. They stay in the chat. What can't fit at all is not sent, and the chat says which limit it met. The app estimates tokens, and corrects that with what the server counts.
- **Long answers:** one answer can use tools in up to 100 steps, for example to read a long document part by part. If it reaches that before it is done, it says so, with **Continue**: click it to let it go on, with up to 100 steps more. For more steps in every answer, add for example `tool_steps: 200` to `.local/config/models.yaml` (at most 1000).
- Ollama and LM Studio report what their models can do. For other servers, the panel says that this isn't known. When such a model first needs to look at a picture, the app has it read a number from a small test image, and shows it your pictures only when it can. This is once for each start of the app. To skip the test, add `vision: true` to its server in `models.yaml`, or a list of the models that can see images, such as `vision: [gpt-4o]`. The panel then shows **Vision**.
- While a model is in use, plain text goes to the model. `/go <place>` still searches directly.
- **An answer that breaks off** says so and why, such as when the model reached the most tokens that it may write, or the connection ended. Its last tool calls do not run, changes of titles and metadata are not saved, and the model does not remember it. What earlier steps did stays.
- **A model reads a document as text,** in parts of 6,000 characters, or the passages around a word. Each figure is a line such as `[Picture 1, page 2: Figure 1: Location map …]`. A model that can see images (**Vision** in `/model`) can look at a figure: the app sends it the image, at most 1,600 pixels wide or high, during that answer only. The chat shows the picture under the step, with its page and caption; click it to open the document. Other models get the caption.
- **The model can open a view for you:** "show my running jobs", or "open picture 3 of this document". It never does so under your hands: if you opened something else since your question, or are editing, the chat gives you a button for it, such as **Open the jobs: running** or **Show on the globe**.
- **The model knows what is open left of the chat:** a document in the Library or a table in Assets. Ask "who are the authors of this document?" or "how many rows does this table have?" The app sends only its id. The model reads the document or table with its tools.
- The line above the input shows what the app is waiting for and how long: loading the model, the model's reply, or a service such as Overpass.
- You can follow the model's thinking as it happens. It stays open afterwards; click its title to fold it away.
- A new message stops the reply that is being written.
- Your conversation is sent to the server you choose.

### Agents

An agent is who answers in a session, with its own instructions and tools:

- **General** can use nearly everything, and asks the two mappers and the materials expert for the rest. It answers in new sessions.
- **Documents** reads, compares and analyzes your documents, and cites them. It has no web and no maps.
- **Maps** finds places and things on the map, measures, and shows results on the globe.
- **Geographic mapper** finds out where a map or a cross-section in a document is on Earth, adds a table with the locations to that picture, and shows them on the globe.
- **Chart mapper** turns a line, scatter, bar or pie chart in a document into a table with its numbers, and adds it to that picture.
- **Materials expert** is a chemist and a solid-state physicist: it finds the materials in a document, with their properties, compositions and how they are made, reads drawn molecules, and saves all of it in the document.

Type `/agents` to see them, or `/agents maps`, a part of a name or a number to use one in this session, from your next question. An answer that is being written goes on with its own agent. Each session keeps its agent, also after a restart. The line below the name of the session says who answers, and with which model; click the agent to open the list.

Another agent goes on with the same session: it gets your earlier questions, their answers, and the tables and documents that they saved, but not the steps in between. So let Documents make a table, type `/agents maps`, and ask "show those on the globe".

Open an agent to see its instructions, model, limits and tools on one card. **✓** is what it has, **–** what it doesn't have, and **!** what it has but can't use now, with the reason. **Single tools** lists each tool:

- **Edit** changes its name, description, instructions, model, thinking, steps and tools, in all sessions. **Check** shows what it would have, without saving. **Reset** goes back to what is built in, also its name. An agent with another name keeps its ID: `/agents geo` still finds Maps. The choices are saved in `.local/config/agents.yaml`; see [`config/agents.example.yaml`](config/agents.example.yaml).
- **Use for new sessions** makes it the agent of new sessions. The open ones keep theirs.

**An agent of your own:** click **Add agent** in `/agents`. Give it a name, such as Volcanoes, and a description of what it is for, and choose which agent it starts from: it gets the built-in instructions and tools of a built-in agent, without your changes to them. Then write your own instructions for it, and choose its model and tools. Use it as the others, for example with `/agents volcanoes`. **Reset** keeps its name and where it started from. **Remove** takes it away; a session that used it asks for another agent. It answers in the chat: [comparing regions in the background](#compare-regions-in-the-background) is still done by General or Maps.

#### Agents that ask each other

An agent can ask other agents while it answers. Open it in `/agents`, click **Edit**, and choose them in **May ask these agents**. Several agents can ask the same one, and one agent can ask several. At first only General and Documents may ask others: the two mappers and the materials expert.

For example, let Documents ask Maps. Then ask Documents "which of the fields in this report are within 50 km of Bergen?": it reads the report, asks Maps about the distances, and answers you. The chat shows each question to another agent as a step, with what that agent used and answered. The **description** of an agent tells the others when to ask it, so write there what it is for.

- **The other agent works with its own instructions, tools and model.** So an agent can do more through it than by itself: Documents has no web, but it can get something from the web when it may ask an agent that has it.
- **It gets only the question,** not your conversation. When its model runs on another server, the question goes there, with whatever the first agent writes in it, such as words from a document. The form and the card say so: "Questions to it go to …". The chat doesn't ask first.
- **What it finds is there at once:** tables that it saves are in `/assets`, and what it shows is on the globe.
- **It can't** prepare or change jobs, propose changes, change metadata or open views, and it can't ask other agents in turn.
- One answer asks at most 10 times, and the other agent takes at most 30 steps each time.

#### Maps and charts in documents

Ask General or Documents, such as "where are Areas 1 and 2 of the location map in this paper? Show them on the globe" or "make a table of the chart in Figure 4". It asks the mapper, or you use one yourself with `/agents geographic-mapper` or `/agents chart-mapper`.

- **The model must see images** (Vision in `/model`): the one of the chat, or one that you choose for the mapper in `/agents`.
- **The table is saved in the picture,** in a new version of the document, without a button. Open the picture in the Library to see it, with **Show on the globe** for places. The earlier version stays.
- **It is measured, and not certain.** Places come with an uncertainty in km, and `approximate` means that nothing was left to check them with. The numbers of a chart are as exact as its pixels. How it works is in [tools.md](tools.md#maps-and-charts-in-documents).
- Without numbers at the edges, two known places, or one with a scale and north, a map can't be placed. Then you hear what is missing. You can help: "the dot at the top left is Hail".

#### Materials in documents

Ask General or Documents, such as "which materials are in this paper, and what are their band gaps?", "read the structure in Figure 2 as SMILES" or "how was the polymer in section 2 made?". It asks the materials expert, or you use it yourself with `/agents materials-expert`. It finds:

- **Materials:** organic and inorganic compounds, polymers, alloys, minerals and so on, with every place where each is mentioned.
- **Drawn molecules,** as SMILES. A structure with an R is a Markush structure: its backbone is saved, with the open places. The model must see images for it.
- **Values,** such as a band gap or a yield strength, with their conditions. They stay as the document writes them, in its units.
- **Compositions,** such as the elements of an alloy, and **formulations:** ingredients, amounts and steps.

What it finds is saved in the document, in a new version, without a button. Open the document in the Library and click **materials** to see it. Say "save them as a table" to compare several documents.

- **Each name, number and quote must be in the document,** or it is refused. Whether a number belongs to the right material is still up to the model, so check what matters: hover over a value to see its words.
- **A molecule that was read from a picture can be wrong.** The model compares a drawing of its SMILES with the picture, and looks for it in PubChem. Large structures, and those with metals, go wrong most often.
- A long document takes many steps. Ask for some pages or some materials at a time, or for more when it stops. What was saved stays, and more is added to it.
- Names, formulas and SMILES are sent to PubChem and the databases of crystals. See [services.md](services.md#databases-of-molecules-and-crystals).
- When you convert the document again, the new version has no materials. The earlier one keeps them.

**Earlier questions stay where they were answered until you say otherwise.** When the next answer comes from another server, because you chose another model or the agent has its own, the chat asks once if your earlier questions may go there. To a model on this computer they may always go.

### Threads and concurrent model tasks

Jobs work in the background. `/settings` says how much they do at the same time, and shows what they do now:

- **Threads** is work on this computer. The default is the number of processor cores minus 2.
- **Concurrent model tasks** (`agents` in `app.yaml`) is how many documents a model works on at the same time, in all jobs. Those that no waiting document needs help with the others: the pictures, tables or parts of one document are then read at the same time. The default is 16. With a model that runs elsewhere it can be much higher than the threads, because such a task mostly waits.
- **A server on this computer gets one request of the jobs at a time,** and your questions in the chat go first. For another number, edit the server in `/model`: **Requests of jobs at the same time**.

A change counts at once. With fewer model tasks, those that are running finish first. The jobs of the library convert documents, which has its own limits: model tasks are for the [jobs that ask a model about documents](#jobs-that-ask-a-model-about-documents).

When a server answers that it gets too many requests, the jobs wait as long as it asks, and then send it half as many at the same time. The number goes up again with each round that works.

**Tasks** in `/model` chooses the model for work that the app asks for by itself. It is the chat's model, unless you choose another for all tasks or for one. If a chosen model is gone, the panel says so, and no other model takes its place. **Extract metadata and references** is the model for that [job](#extract-metadata-and-references). **Name jobs** gives a new job a short name. It only uses a model that runs on this computer, so that the names of your files don't leave it.

<details>
<summary><b>Edit the settings file by hand</b></summary>

The app saves servers, thinking levels and the model in use in `.local/config/models.yaml`. Git ignores `.local/`. It can contain API keys, so to keep them out of it, refer to an environment variable instead. See [`config/models.example.yaml`](config/models.example.yaml).

```yaml
default: Gateway                  # the model in use

models:
  - name: Gateway
    url: https://gateway.example.com/v1
    model: my-model               # leave out to list every model on the server
    api_key: ${GATEWAY_API_KEY}   # read from an environment variable

thinking:                         # off, on, minimal, low, medium, high, xhigh or max
  Gateway: low
```

Type `/model` again after changing the file.

</details>

## Tables

Each search with `find_features`, `search_wikidata` or `query_wikidata` is saved as a table. Type `/assets` to see the tables, 50 at a time and the latest first: one row each, as in the Library, with its rows, columns, size and source, and its collections. **Show more** shows the next 50; if a table was saved in the meantime, **Refresh** shows it at the top.

- **Click a row** to open the table, also from the chat. Click a column to sort by it. **Details**, above its rows, shows its whole ID, license, rows, columns and how it was made, its versions, the sessions that use it and its collections. The ⋯ menu of a row has Add to a collection…, the versions, the sessions, Copy the ID, and Move to the trash….
- **Ask for new tables in the chat,** such as "make a table of these hospitals with their distance to Livigno", or "create a table of properties with name, date, address, coordinate, price, type: apartment|house|ground and url". A table with the columns `latitude` and `longitude`, or a `coordinate` column, can be shown on the globe.
- **Make your own tables with New table,** then add columns and rows. Columns can hold text, numbers, whole numbers, yes or no, dates, dates with a time, links, coordinates such as `46.54, 10.13`, or a choice of fixed options such as `rent, buy`. Values that don't fit are refused when you save, with the row and the column.
- **Edit** changes the cells, adds and deletes rows, and renames, adds, deletes or changes columns. **Save** makes a new version; **Cancel** throws the changes away. In the app you can edit tables of up to 5,000 rows; in the chat ("raise the price of Casa Rossa to 450,000", "delete the rentals") up to 50,000.
- **Search results don't change.** **Edit a copy** makes a table of them that you can change. Older versions can be copied the same way.
- **How it was made** shows the SQL of a calculated table, and the tables it came from.
- **Ask for charts in the chat,** such as "make a histogram of their distances" or "a bar chart of how many are in each town". The chart appears in the chat, with how many rows have no value. Point at a bar to see its numbers. **Open larger** shows it above its table.
- **Click a bar or column of a chart to see its rows on the globe.** Click it again to see all rows. This works for histograms and bar charts of tables with a position.
- **The same search is instant for a day.** The chat then shows how old the results are. Ask the model for the latest data to search again.
- **A new search adds a version.** Sessions keep the version they used. Versions stay until you delete them.
- **Move to the trash** moves a version to `.local/trash/` (Versions… in the ⋯ menu), or all of them (Move to the trash… in the ⋯ menu). The app never empties this folder. To put a version back, see [data.md](data.md#the-trash).
- **Refresh,** above an open table, shows its latest version, such as after you asked the chat to change it ("remove the reference numbers from the model names in this table"). The versions from before stay.
- **Ask the chat to show a table on the globe.** It looks for the locations in it, and says so when there are none.
- **If a new search fails,** the model gets the older results, and is told so.

Each version of a table is a folder in `.local/assets/<id>/v<n>/` with a `data.parquet`, and `areas.json.gz` for the shapes of the areas of a search. Python, R and DuckDB can read Parquet files. Each search result has its position, area and link. OpenStreetMap results also have all their tags, with a column for each common one. What is known of each table, such as its title, its columns and the search that made it, is in the catalogue (see [database.md](database.md)).

OpenStreetMap data has a [license](https://www.openstreetmap.org/copyright) that also applies when you share a table.

## Library

Web pages that you or a model read, and files that you add, are saved as documents. Type `/library` to see them, 50 at a time and the latest first.

- **Each document is one row:** a picture of its first page, its title, then its file name or address, pages, tables and size, and its collections. A document without page images, such as a web page, shows its format instead, such as HTML. `v2` shows that it has more than one version. The app shows no paths of your files.
- **Click a row to open the document.** Its **⋯** menu has the rest: **Rename…**, **Edit details…**, **Add to a collection…**, its **Versions**, the sessions that used it, **Copy the ID** for commands such as `/library delete`, and **Move to the trash…**.
- **Rename and edit the details** with **Edit** in the bar of an open document, or **Rename…** and **Edit details…** in its ⋯ menu: its title and the fields of a BibTeX entry: the type (article, book, thesis, report, …), subtitle, authors (each with their first and last name, ORCID, their own affiliations, and whether they contributed equally or are the corresponding author), editors, year, month, journal, book or proceedings, publisher, place, volume, number, page range, edition, series, institution, university, organization, DOI, URL, ISBN, ISSN, summary, keywords, language and a note, and the references, one on each line. Any other list takes semicolons: `A. Smith; B. Jones`. This never changes the content: the text, pages, pictures, tables and files stay as they were converted. A title that you give wins over the one in the file, also after converting again; an empty title gives that one back. Below the bar, folded next to each other, are **Metadata** with **Edit** beside it, the **tables**, the **pictures** and **Details**; one opens at a time. The tables are a table with the number, page, rows × columns, caption and column names of each, and **Save as table** on the right; the pictures one with the number, page, a thumbnail, the caption and what the converter classified it as, such as logo, map or flow chart. Click a page number to go to that page in the viewer, with the table or picture selected there, as if you had clicked it. Click a table or a picture to see it on its own, in place of the document: the picture large with its caption and classes, or all the rows of the table, with **Save as table**. It is made from the document when you open it and never saved. **Show in the document** goes back to the document, at its page, with it selected; **←** goes back to the document as it was. The chat can ask about it while it is open: "what does this picture show?" means that picture. Metadata shows the filled fields: the authors with the numbers of their affiliations, the affiliations numbered below, and the references, which fold out. **Details** shows the name of the file, the title in the file when it differs, how it was converted, and the document as a BibTeX entry to select and copy. When a model changes them, an open document shows it at once. Every change, yours or a model's, is kept with the value before and after.
- **The filter** above the list keeps the documents with a text in their title, their path or address, or the name of one of their collections. Escape empties it.
- `/library --model granite_docling_v2_2b` shows only the documents whose current version that model made, and `/library --pipeline vlm` those of a pipeline: `standard`, `vlm`, `simple` (web and office formats) or `import` (kept as DocLang). **Show all** above the list ends it. Earlier versions are in each document's details.
- `/library add https://…` reads a web page. A model does the same with `read_webpage`, such as "read https://en.wikipedia.org/wiki/Geologic_time_scale and make a table of its periods".
- [Docling](https://github.com/docling-project/docling) converts the page. Menus, sidebars and footers are left out.
- **Open** shows the document in the [DocLang viewer](https://github.com/doclang-project/viewer). The document fills the view, under one bar with **←** (back to the list), its title, its version, when it was read, its size and pages, and **Pages**, **Text** and **Both**. A PDF opens on **Both**, its pages beside its text; another document with page images opens on its pages. One without, such as a web page, shows only its text. A link to a document, such as from a job or the chat, opens its latest version, also when the job read an earlier one. When there are more, its version is a menu that shows another one.
- Above the viewer are the tables of the document. **Save as table** makes one of them a table, which you can query, chart, edit and show on the globe.
- **The same page is read again after a day,** as a new version. Ask the model to read it again sooner.
- Only public addresses are read: not pages on your computer or local network. A model reads PDFs too, when Docling's models are installed (below), of at most 100 pages and 50 MB. Larger PDFs and other files are for `/library add`.

Each document is a folder in `.local/assets/` with a `document.dclx` for each version: a DocLang archive with the converted document and the original page.

### Add files and folders

Type `/library add ~/papers`, or drop files and folders on the Library. **Drop them on the message box** to type their paths there, as in a terminal: a path with a space comes in quotes, and you can add options such as `--collection` before you send it.

- **An overview comes first:** how many files will be converted, in which formats, how many are new documents or new versions, and what is skipped and why. Nothing is converted before you click **Start**. **Show the files** opens the job, where a check box for each format chooses what is converted.
- Docling in the app reads DOCX, PPTX, XLSX, OpenDocument, HTML, Markdown, AsciiDoc, CSV, LaTeX, e-mail, EPUB, JATS, USPTO, MediaWiki, WebVTT and iCalendar files, and keeps DCLX files as they are.
- **PDFs and images** need Docling's models. Run `npm run setup -- --pdf` once: it installs PyTorch and Docling's layout and table models (about 1.2 GB). After that, PDFs convert on this computer without a network: with the text in reading order, tables, a picture of each page, and OCR for scanned pages. The overview shows the pages and the time it expects, at about 0.5 seconds for each page. Without the models, PDFs and images go to [Docling Serve](services.md#docling-serve) when you turn it on in `/services`.
- **`--model <preset>`** converts the PDFs and images with one of Docling's vision-language models instead (after `--model`, the suggestions list the models that can run on this computer, as `/services` does), such as `--model granite-docling-v2-2b` or `--model granite_docling_v2_500m`. It needs `npm run setup -- --vlm <preset>` once, which downloads the model; it does not need `--pdf`. Other formats convert as before.
  - On a Mac with Apple Silicon the app runs the model with MLX, else with transformers, which is much slower: on an M-series Mac, `granite_docling_v2_500m` takes about 3 seconds a page with MLX and 30 with transformers, `granite_docling_v2_2b` about 6 and 2 minutes.
  - The overview names the model and its engine, the time it expects, and what the job installs first: when `mlx-vlm` is missing, the job installs it before its first PDF. If that fails, the model runs with transformers when it can, else the PDFs need review.
  - A PDF that the model can't convert in the app goes to [Docling Serve](services.md#docling-serve) with the model, if the server shows that it takes it; `--via service` sends it there. Else it is skipped with the reason, never converted with the standard pipeline in its place.
  - Each version records how it was made, as the Library shows under it: the model, its exact revision and the engine.
- A folder is read with its subfolders. Hidden files and folders, `node_modules`, files that another program is writing, links to folders and files over 500 MB are skipped. A scan stops at 50,000 files.
- **The same file is never converted twice.** A file that didn't change is skipped. A file that changed becomes a new version. A copy of a file that is in the library, in another place, becomes a second source of the same document; when one copy changes later, it becomes a document of its own. Only the current version counts: a file with the content of an older version becomes a new document. Two copies in one job are converted once: the second copy waits for the first, and is then linked to its document; if the first copy fails, the second fails too, with its name. A copy needs no converter: a PDF whose content is in the library is linked even when the app can't read PDFs. Only the files that must be converted are skipped as "no converter".
- Each file is converted in a separate process, with a time limit, so a damaged file fails alone. The original file is kept inside the DCLX; the file on your disk is never changed.
- **A file that changed after the scan needs review.** Before anything is saved, linked or sent, the app reads the file again and checks that it is what the overview showed. Add it again to see the new file in an overview.
- The chat shows the progress, and a line at the end with **Show in Library** and **Details**. An open Library shows the new documents at once. The documents are in the session in which you added them.
- **The progress bar** counts pages when every file to convert has them, such as a folder of PDFs: "184 of 397 pages · 4 of 8 files · about 21 min left", with the file that is being converted now. Else it counts files. The time left goes by the seconds of each page so far. In the Jobs view, the overview is in **Details**, with the job's number, its folder, when it ran and the session that asked for it; it is open before Start and folds away after it, and each file is a row as in the Library: its first page once it is converted, else a mark (● converting, ○ waiting, ! failed), its name, its pages and size, and why it failed.
- `~` and paths that don't start with `/` start in your home folder.

- **Addresses** work too, such as `/library add https://example.org/report.docx`, also several in one command. Each address is one document: the app downloads what is there (at most 15 MB of HTML, or 200 MB of anything else) and follows no links. The service **Web pages** must be on. The format comes from what the site says, else from the name, else from the first bytes; when the site and the name disagree, the address is skipped. A web page keeps only its content, as when a model reads it, and the same address is the same document: a changed page is a new version. The downloads wait in `staging/` until Start, and go to the trash after the job.
- `--collection "Tarim Basin"` puts the documents in a collection, with their paths below the folder. A file that didn't change is then put in the collection without converting it again. The overview in the Jobs view can change the collection before **Start**.

### Delete and convert again

- `/library delete 08ea0d35` moves a document, with all its versions, to the trash; `--version 2` moves only that version. The chat first shows what moves, the sessions that used it and its collections, and waits for **Move to the trash**. A document that a job writes to now can't be deleted. Collections keep it, shown as in the trash. The file on your disk stays as it is.
- `/library reconvert 08ea0d35` converts the original inside the document again, such as after an update of Docling, into a new version. It is a job with an overview and **Start**. A document that was added as a DCLX has nothing to convert again. `--model <preset>` converts it with a vision-language model, as for `/library add`: a version that the same model, with the same weights and engine, already made completely from the same original is then skipped, and `--again` converts it anyway.
- **A partial conversion does not replace a complete one.** When a converter fails on some pages, such as Docling Serve on pages that need OCR, and the current version of the same original is complete, nothing is saved: the item fails with the first problem, and the complete version stays current. A new or changed file keeps its partial conversion, because it is the only one.

## Collections

A **collection** is a named group of documents and tables, such as all papers on one basin. Type `/collections` to see them.

- **A document or table can be in several collections.** Removing it from one deletes nothing. Collections are flat: a member keeps its path, such as `2019/survey.docx`, but there are no collections inside collections.
- A collection shows the current version of each member. A member that you move to the trash stays in it, shown as in the trash.
- Make one with **New collection**, `/collections new "Tarim Basin"`, or `/library add ~/papers --collection "Tarim Basin"`. **Add to collection…** on a card in the Library or the Assets puts it in one; the names on a card open its collections.
- **Each collection has a description:** its name, a short text and topics, such as `basins, Xinjiang`. It is a document of its own (a DCLX), and each change is a new version of it, so the old ones stay. It shows only with its collection. Write it with **Edit** or `/collections describe`, or ask a chat model to propose one, and save it with **Save**.
- **Show in the library** and **Show in the assets**, in the ⋯ menu of a collection, show only its members.
- `/collections delete` moves a collection and its description to the trash, after you confirm. Its documents and tables stay. Restoring the description brings the collection back.
- Models can read collections (`list_collections`, `list_assets`), but they can't change them.

## Jobs

Work that takes longer, such as converting a folder of documents, runs as a **job** in the background. Type `/jobs` to see all jobs, or `/library jobs` for those of the library. Each job has a number, such as `#3`, and a UUID, in its row and its Details; the commands take either, or the first 8 characters of the UUID (`/jobs show c43bdddd`). When the scan ends, the chat model in use gives the job a name, such as "Carbonate reservoir field reports", from the folder's name and the file names (never the folders above it). It does so only when the model runs on this computer, such as with Ollama or LM Studio, and not for a dry run: the file names never go to a model elsewhere. Otherwise the name is "8 PDFs from update111".

- **Nothing runs before you press Start.** A job first finds what it will do, and shows an overview: how many items, and which are skipped and why. Then it waits for **Start** or **Cancel**. After 24 hours it is cancelled.
- While it runs, the view shows how many items are done and the time left. **Stop** stops it: what is done stays. After Stop, no file is sent to Docling Serve and nothing is added to the library. If a file is being sent or a version is being saved when you click Stop, Stop waits until that step ends. **Resume** runs the stopped items again, and **Retry the failed** the failed ones.
- **A restart doesn't lose work.** A job that was running continues where it was, and an item that was saved is not saved again.
- **State**, above the list, shows only the jobs in one state, such as **Running**, also when many newer jobs have ended. `/jobs` shows all of them again.
- **Clear finished jobs** hides them from the view. The jobs stay in the catalogue.
- A model can see the jobs and why items failed (`list_jobs`). It can propose to start, stop or retry one (`propose_job_action`), but only your click on its button does it.
- A document that a running job writes to or reads can't go to the trash. Stop the job first, or wait.

### Jobs that ask a model about documents

Eight do the same with each document: [extract metadata and references](#extract-metadata-and-references), [say what type of document it is](#types-of-documents), [classify it with your labels](#classify-documents), [extract a table](#extract-a-table), [classify its pictures](#classes-of-pictures), [describe its pictures or its tables](#describe-pictures-and-tables), and [repair its headings](#repair-headings). Two read all documents and make one new thing: [gather values](#gather-values-about-one-thing) and [summarize](#summarize-many-documents). This is how they work:

- **You ask once,** in the chat ("do … for this collection, as a job") or with **Analyse documents** in Jobs. The job writes down the exact versions of the documents. What you add to the collection later is not read, and asking the same thing twice in one question makes one job. When the job is for something else than what you have open, the overview begins with **Not what is on screen**. If you have one document open, check this warning before starting a job for a collection, additional documents or the whole library.
- **The overview says what Start allows:** who asked for it and whose kind of work it is; the documents, and those that are left out with the reason; the model, why it is that one, and whether it runs on this computer or where the text is sent; how many requests it needs, and the most that it may send; and what it writes. It also says how long the longest request is and whether it fits in the model: the app makes the requests during the scan, and only measures them. For a model with little room, extracting a table, gathering values, summarizing and reading references take smaller parts of each document, so that they fit; that takes more requests, which the overview counts. Steps that can't fit fail without being sent, and a job of which a whole part can't fit doesn't start. Until Start, no model reads anything. If something changed since then, such as a new version, another model or its limits, the job says so, and **Look again** makes a new overview.
- **Only the overview starts it.** `/jobs start` and a proposal in the chat open the overview first, if it was not on screen.
- **The bar counts steps,** such as the parts of a long document, and says what is read now and the time left. The time comes from the steps that are done, so at first it says "estimating the time".
- **Each document has a box with its state:** grey is queued, blue is in progress, green is done and red is failed. The numbers of each are above the list. Under a document, **Result** shows what came out of it, also while the job still runs, and **Session** what the model was asked and answered.
- **When you remove a document** from the collection or move it to the trash, the job checks for the change before sending the next request body and before publishing its output. Requests already in flight may reach the model. Earlier saved versions stay available.
- **Stop, Resume and a restart** keep every answer. They never send more than Start allowed.
- **Retry** asks again for what failed, and its button says what that allows: "Retry 3 documents · up to 24 requests". A document of which a step fails is left as it was.
- **A job stops by itself** when its server doesn't take the key, doesn't have the model, or fails five times in a row for the same reason. It says why, and **Resume** goes on.

### Extract metadata and references

Open a collection and ask "extract the metadata and references of this collection, as a job", or click **Analyse documents** in Jobs. The job reads the first pages of each document and its lists of references, also lists without a heading and in other languages.

- **Every value has its place in the document.** A value counts only when the model gives the words that say it, and the app finds these words in the document. Under **Result**, click **p. 3** to see them with what is around them.
- **The text of a reference comes from the document, not from the model.** The model only says where each entry starts and ends.
- **Empty fields are filled in at once, without a review.** Where something is uncertain, the result says so: the model concluded it itself, such as the type or the language, a number is missing in a list of references, or not all of the document could be read.
- **When a document is converted again while the job reads it,** the result may be about something that changed. It is not saved by itself, says so, and waits for you. New descriptions, classes or levels of headings don't matter here, as the text stays the same.
- **What is there stays.** When the document already has another value, the result is **Kept what was there**, and shows both. Click **Use this instead** to take the one that was found.
- **To overwrite what is there,** say so in the chat ("… and overwrite everything"), or choose **overwrite what is there** in Jobs. The overview says how many documents have values that can be overwritten. What you typed yourself always stays, and so does a field for which the job finds nothing. A value that a model set stays only without this choice, also when you asked for it in the chat. The result shows the old value crossed out, and **Undo** gives it back.
- **Undo** gives back the value from before. If somebody changed the field meanwhile, it stays as it is. What you undo or reject, a later job doesn't fill in again; **Review again** takes that back.
- **To choose:** only some fields, or only the references. If you want to check everything first, say so in the chat, or choose **only after your review** in Jobs: then nothing is saved until you open the line "5 results wait for your review" above the documents, select results, and click **Accept** or **Reject**.
- What is longer than a field can hold, such as an abstract of more than 2,000 characters, is shown and never cut.
- **Sessions**, under the job in the chat, has every document with its state. Open one to follow what the model is asked and answers while it works, or to read it later.
- **Session**, under each document of the job in Jobs, shows everything that the model was asked about it and answered, also answers that could not be used. Each has its own UUID and a file on your computer; see [Session logs](sessions.md#sessions-of-jobs).
- The documents themselves don't change, and get no new version. Only [classes of pictures](#classes-of-pictures), [descriptions](#describe-pictures-and-tables) and [repaired headings](#repair-headings) make one.

### Types of documents

Ask "classify the documents of this collection by type, as a job", or choose **Classify documents by type** in the form.

- **The type comes from a fixed list** with three levels, such as *Technical, Engineering & Product › Geoscience & Subsurface › Well Report / Log*. When the exact type isn't clear, the document gets only the first one or two. One that fits nothing gets none, with the reason.
- **It is in the metadata,** as **Type of document**, with the words of the document that show it. **Reference type** is something else: the BibTeX type, such as `article`.
- **A type that is there stays,** unless you choose to overwrite it. One that you typed always stays. **Undo** gives back what was there.

For labels of your own, use [Classify](#classify-documents).

### Classify documents

Ask "classify this collection as a job: does a paper introduce a model, a dataset or neither?", or choose **Classify** in the form, with one label on each line:

```text
model: Introduces a new model
benchmark: Introduces a dataset or a metric
```

- **Each document gets one label of your list,** or several when you ask for that. Under it are the reason and the words of the document that show it. A document that fits no label is **unclear**, with the reason.
- **The model reads the start of each document,** its headings and the start of each section, not every word.

### Extract a table

Ask "make a table of all results in these papers, as a job: the model, the dataset and the score", or choose **Extract a table** in the form, with one column on each line:

```text
Model*: The name of the model
Dataset: What it was measured on
Score, number (%): As printed
```

After the name come the type when it isn't text (number, whole number or yes/no), and a unit in brackets. A `*` is for a value that every row needs. The model in the chat can suggest labels and columns.

- **Every value is what the document prints.** The model says where a value is, and the app reads it there. What isn't there is left out, and the result says so. The whole text and all tables are read, but not the pictures and the lists of references.
- **A number is never converted or rounded.** What is printed as a limit, a range or in another unit, such as `<5`, `3–5` or `250 °F` in a column of °C, is no number: the cell stays empty, and **Notes** has what is printed.
- **The app reads the unit** after the number or in the table header, including a header such as `ft` on its own or `Depth ft`. A letter or a word that is more often a name, such as the `K` of potassium or the `min` of *Depth min*, is no unit there. It recognizes common forms such as `m per second`, `m/s` and `Pa·s`. Capitals matter for symbols such as `mW` and `MW`. If the units conflict, the number stays blank and Notes keeps the measurement. The app never converts values. When it cannot find a printed unit, it can use a unit suggested by the model. Some words, such as *points*, are outside the unit list.
- **A job can miss a row.** Compare with the document where every row counts.

### The table of labels or rows

When the documents are read, the job makes one new table in Assets by itself. The chat says so, with **Open table**. You can filter, change, chart and export it as any other. **Name of the table** in the form gives it a name; else it has that of the job.

- **Leave out** under a result takes it out of the table, and **Take in again** brings it back. Each makes a new version of the table. When you or the chat changed the table meanwhile, it stays as it is, and the job makes another one.
- **A document that can't be read** is left out, and the chat says how many there are. **Retry** reads them again, and adds their rows to the table.
- **A job that was stopped** makes no table. **Make the table** above its documents makes one of what was read.
- **Each row can be traced back:** it has the document with its version, the page and the ID of its result.

### Gather values about one thing

Ask "gather all metrics of ExampleOCR in this collection in a table, as a job", or choose **Gather values** in the form. The job makes one new table in Assets when all documents are read.

- **This computer first looks for the name** in the text and tables of each document, also written as Example-OCR or Example OCR. Give other names under **Also called**. Documents without any of them are not read, and the list says so. That doesn't mean that they have no values: pictures and lists of references are not searched. **Also documents without the name** reads them too.
- **Every value is a row,** with the metric, the unit, what it was measured on, the conditions, and the document with its page. Nothing is converted or averaged.
- **When documents report different values for the same,** all stay, and **Notes** says what the others report. It also says when a row calls the thing otherwise, such as "our model": check these.

### Classes of pictures

Ask "classify the pictures of this collection, as a job", or choose **Classify pictures** in the form. Each picture gets one class, such as map, line chart, photograph or logo.

- **Pictures that have a class are skipped.** Many get one when a document is converted. To classify them too, ask for it, or choose **Classify again pictures that have a class**.
- **Each document gets one new version** with its classes, which the Library shows under **Classified as**. **Undo** takes one back, unless somebody changed it since. A class that was there already, such as from another job, is **Unchanged**, and has no Undo.
- **It needs a model that sees images,** as descriptions do. The same image in one document, such as a logo on every page, is asked about once.
- **Nothing can check a class.** Look at the picture where it counts.

### An agent for each map or chart

Ask "locate all maps of this collection on the globe, as a job", or choose **Locate maps** or **Read charts** in the form. Every picture gets an agent of its own: the [geographic mapper or the chart mapper](#maps-and-charts-in-documents). Several work at the same time, as many as `/speed` allows, also on one document.

- **The pictures need their classes first,** with **Classify pictures**. Locate maps takes geographical maps, topographical maps and stratigraphic charts, and Read charts takes line, scatter, bar and pie charts. **Kinds of pictures** chooses others. A picture that you name by its number needs no class.
- **Each document gets one new version,** when all its pictures are done. Pictures that have data are skipped, unless you ask to do them again. **Undo** takes back the data of one picture.
- **Not every picture has a place.** A column of rock units without a location has none: the agent then saves nothing, and its result says why.
- **To see them together on the globe,** ask "show the maps of job 12 on the globe".
- **An agent has at most 24 requests,** and the overview shows the most for the whole job. It uses your instructions and your model for that agent in `/agents`, and only the tools that look something up or measure. What it looks up is not saved as tables. After Stop, Resume goes on with each picture where it was.
- **Each agent looks at its own result** before it saves it, but nobody else checks it. Look at the places where they count.

### Describe pictures and tables

Ask "describe all pictures of this collection, as a job", or choose **Describe pictures** or **Describe tables** in the form. For one document you can give numbers, such as 1, 4.

- **Each document gets one new version** with all its descriptions, also with forty pictures. Nothing else in the file changes, and the earlier version stays. The Library shows the descriptions in the lists of pictures and tables, and under **Details** what a version was made from.
- **Pictures need a model that sees images.** When the app doesn't know whether yours does, the job first shows it a small test image. A model that can't say what is on it stops the job, before it sees a document. Choose another one for the task in `/model`.
- **Pictures without an image,** or with one that can't be read, are left out, and the others keep their numbers. The result names them. A document with an image that can't be read can't be opened in the Library, with or without descriptions.
- **Numbers in the description of a table** must be printed in the table: a sentence with another number is left out. A description of a picture can't be checked like this. Names and numbers in it can be wrong, so look at the picture where they count.
- **Descriptions that are there stay,** unless you choose to overwrite them. **Undo** takes one back, in a new version.
- **The chat reads the descriptions too,** marked as descriptions and not as words of the document.
- **`/library reconvert`** makes a version from the original, without descriptions. Run the job again for that one.

### Repair headings

A converter often gives all headings the same level, or puts 3.1 next to 3. Ask "repair the headings of this collection, as a job", or choose **Repair headings** in the form.

- **Each document gets one new version** with the new levels. Only levels change: no words, no order, and no text becomes a heading. A printed table of contents stays as it is.
- **Result** shows the contents before and after, next to each other. **Undo** takes one level back, and **Undo all** gives back what was there, in a new version.
- **The rules are checked:** 3.1 is right below 3, a repeated heading keeps its level, and a heading is at most one level below the one before it. Where these overrule the model, or the model was unsure, the result says so. Without numbers, two levels can both be right, so look at these.
- **The first heading becomes the title** only when nothing comes before it. Otherwise it stays with the highest sections.
- **To check first,** choose **only after your review**, and accept all or some. A level that would leave a gap in the contents waits until you accept the headings around it too.
- **A document without headings** is left out. When it shows some, convert it again with another model.
- **`/library reconvert`** makes a version from the original, with its old levels. Run the job again for that one.

To see the contents of any document, open it in the Library and click **127 headings** below its title. A heading goes to its page. In a document without pages, it shows the text of the section.

### Summarize many documents

Ask "summarize this collection as a job: how do the papers read tables?", or choose **Summarize** in the form. The job makes one new document in the library, by theme, with where the documents disagree and a list of the sources.

- **Every sentence cites its documents,** and is compared with the passages by a model. What they don't say, or say otherwise, is left out, and so is a sentence with a number that is not in them. **Sentences and their sources**, in the job, shows all of them, with the exact places, and why some were left out. The check can be wrong too.
- **Reading and writing can use different models:** choose them for the task in `/model`, such as a small one to read and a large one to write.
- **Summarizing earlier results** starts with **What an earlier job found** and the job number. The checker uses source passages and cited table cells with their original headers. A label definition helps interpret the passage. For example, a bridge opened in 1907 qualifies as *old* under a rule of *opened before 1915*. The date in the rule cannot supply a missing date in the document. Leaving a result out before publication counts as a missing document for that summary.
- Documents that a job wrote are left out of later jobs on a collection or the library, unless you name them.

### When a document can't be read

A job that makes one table or document writes nothing when a document fails, and asks you: **Retry**, or **Write without 1 document**, which says so in the document. The same goes for a document that left the collection, or went to the trash, before the summary was saved: put it back and click **Retry**, which doesn't read it again, or write without it. When a later **Retry** does read it, the job makes a new version of the same table or document. If you changed it, or put it in the trash, the job makes a new one and leaves yours as it is.

### Compare regions in the background

Ask in the chat, such as "compare the geothermal power plants in Iceland and Italy in the background". An agent then works by itself: it chooses what to search for in each of 2 to 4 regions, and makes one table of all places with their region, position, link and source.

- **You approve it first.** The overview says which agent does it, what it reads, where it looks things up, which model it asks and where that runs, and the most requests, lookups, tokens and minutes. Nothing goes out before **Start**.
- **Without a table,** Maps does it, with OpenStreetMap.
- **With a saved table** that has positions, two agents can do it. **General** works only with your table, and looks nothing up. **Maps** also checks which of your places are on the map within 1 km (`confirmed_by`), and adds those that the table misses. The chat chooses by what you ask, and the overview says which agent, and who chose it. When nobody chooses, it is General. Say "look nothing up", and Maps can't be chosen.
- **In Jobs,** **Compare regions** opens a form for the same, where you choose yourself.
- **The model can't make up a place.** It only says which rows of a search or of your table are the result. The app copies them.
- **It can't do anything else:** no other tables or documents, no web pages, no other jobs, and it never changes what you see. When it ends, click **Open table** or **Show on the globe**.
- **Stop, Resume and Retry** go on where it was. What succeeded is not asked again, and there is never more than you approved. When nothing is left, ask for a new job.
- A service that you turn off in `/services` stops the job at once, and so does one that doesn't answer two searches in a row. Resume goes on with what is left, also later.

**Look at what was counted.** Under the numbers it says so for each region, such as `OpenStreetMap with power=plant`. That is all power plants, not only the geothermal ones: a model can make this mistake. The numbers are also only as complete as OpenStreetMap is there.

## Sessions

Each session has its own chat, memory and map. The name above the chat is the first question. Under it are the session's UUID, to give in the chat or to `/sessions`, and the model in use, with what its server says about it: its size and quantization, the runner, the longest context, its default temperature, and the thinking level. In the chat, a command that only opens a view, such as `/library`, is one grey line, and long paths are short (`~/…/GeoArabia/1996/Vol_1`): point at a command to see all of it.

- **Start one** with **+**, `/sessions new` or ⌘N (Ctrl+N).
- **Switch** by clicking the name, with `/sessions switch`, or with ⌘K (Ctrl+K). The map returns to where you left it. What you were typing stays too.
- **Sessions keep working in the background.** The header shows how many are answering or have a new answer.
- **Saved sessions continue where they stopped,** also after a restart. The model remembers the last 10 questions. Results that it found before the restart are still on the map, and it can use them again.
- All sessions use the same model. Local servers such as Ollama often write one answer at a time, so another session may have to wait for its turn. Searches do run at the same time.

Each session is saved as its own file in `.local/sessions/`. Type `/sessions` to see them, latest first and 50 at a time: one row each, as in the Library, with its first question, when it started and last changed, and its ID. Click one to see what happened, step by step; its ⋯ menu also has Continue and Copy the ID. Click a step to read it as JSON. **Continue** opens the session again, without repeating its searches. See [sessions.md](sessions.md) for the format.

## Convert a PDF to Docling JSON

This tool runs separately from the app. The first run installs large machine-learning libraries and downloads models.

```bash
uv run --project src/backend --locked --group documents \
  python src/backend/scripts/process_pdf_docling.py --input /path/to/report.pdf
```

This writes `src/backend/output/report.docling.json`. Run it with `--help` for its options.
