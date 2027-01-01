# Your data

All data of Earth Explorer is in one folder, the **data home**: `.local/` in the repository, or the absolute path in `EARTH_EXPLORER_HOME`. Git ignores `.local/`. A folder that exists must be empty, or a data home already: in a folder with other files, such as your home folder chosen by mistake, the app changes nothing and stops with a message. The folders are private to you (700) and the files too (600).

```
.local/
  app.lock                  only one Earth Explorer at a time uses this home
  config/
    models.yaml             chat models, thinking levels, the model in use
    services.yaml           services, their addresses and keys, and which tools are on
  db/
    catalogue.sqlite        the metadata of all assets and the index of the sessions
    cache.sqlite            places that were looked up
  assets/<asset_id>/v<n>/   the files of each version of a table or document
  sessions/                 the session logs
  staging/                  versions that are being written, and documents that are being converted
  trash/                    what you deleted, and what a crash left
  backups/                  the catalogue before each migration
  thumbnails/               small pictures of first pages, made again when they are missing
  _legacy/<date>/           data from before 25 December 2026
```

Only `src/backend/earth_explorer/paths.py` knows these folders. One thing is outside the data home: Docling's models for PDFs (`npm run setup -- --pdf`) are in `~/.cache/docling/models`, or in `$DOCLING_CACHE_DIR/models`, where Docling itself keeps them.

## Metadata and data

| What | Where | Changes? |
| --- | --- | --- |
| Rows of a table | `assets/<id>/v<n>/data.parquet` | Never. An edit makes a new version |
| Shapes of the areas of a search | `assets/<id>/v<n>/areas.json.gz` | Never |
| A document | `assets/<id>/v<n>/document.dclx`: a DocLang archive with the converted document and the original | Never |
| Titles, versions, columns, origins, file digests | `db/catalogue.sqlite` (see [database.md](database.md)) | Yes, in transactions |
| Session logs | `sessions/<time>.jsonl` and `sessions/<time>.data/` (see [sessions.md](sessions.md)) | Only appended |
| Settings | `config/*.yaml` | When you change them in the app |

There is no `asset.json` in a version folder: the catalogue is the only metadata. Python, R and DuckDB can read the Parquet files directly.

## One app at a time

The backend holds a lock on `app.lock` while it runs, and waits for it at most 3 seconds at start. A second app on the same home stops with a message. The operating system releases the lock when the process ends, also after a crash. Two apps with two different homes can run at the same time.

`launch.sh` finds the app that uses the same home, from the process id in `app.lock`, and asks if it should close it. On yes, it closes that app as `/bye` does: the sessions finish their writes, and the backend stops. If you start the app another way, such as with `npm start`, close the other app first.

## How a version is saved

A new version is written so that a crash at any moment leaves either the old state or the new one, never half a version:

1. **Reserve.** In one transaction: a new version number and a storage operation in state `reserved`, with the folder `staging/<operation_id>`.
2. **Stage.** The files are written in the staging folder and synced. Then, in one transaction: the version (state `pending`), its files with their SHA-256, and all its facts; the operation becomes `staged`.
3. **Place.** The staging folder is renamed to `assets/<id>/v<n>`. A rename on the same disk is one step.
4. **Publish.** In one transaction: the version becomes `live`, it becomes the current version of the asset, and the operation becomes `committed`.

A document is converted **before** step 1, in its own folder `staging/convert_<id>`, without the lock of the store: a long conversion doesn't stop other saves. Then steps 1 to 4 move its files in and publish them. A conversion that fails moves its folder to `trash/<time>/failed_convert_<id>`.

A move to or from the trash is a storage operation too: one rename, and one transaction after it.

### When a document is edited

A new description, class or level of a heading makes a new version of the document. DocLang writes its file (`archive_editor.py`): only the bytes of the edit change in the markup, and the images and the original are copied as they are. Before the version is saved, the new file is read again and compared with the old one:

- every file of the archive is there, in the same order, and apart from the markup with the same content;
- every element says the same, has the same path and is on the same page, apart from the edit;
- Docling reads the same document, apart from the edit, and can open the file with its images;
- DocLang finds no problem in it that the old file didn't have.

If one of these fails, no version is saved, and the edit is refused with the reason. An archive can have a table of contents beside its markup. When DocLang made it, it is made again with the new levels. When somebody wrote it, the levels can't be changed.

Nearly all the time goes into these checks: 1 second for a document of 17 MB, and 17 seconds for the largest that was tried (255 MB, with 892 pictures). The write takes less than half a second of that.

### Recovery at start

Before it answers anything, the backend reads the storage operations that did not finish, and for each one:

| State | Files | What it does |
| --- | --- | --- |
| `reserved` | – | Stops it (`abandoned`). Staged files go to `trash/<time>/unfinished_<id>_v<n>` |
| `staged` | The target folder matches the digests | Publishes it |
| `staged` | The staging folder matches the digests | Places and publishes it |
| `staged` | Neither matches | The files go to `trash/<time>/damaged_<id>_v<n>`; the version becomes `quarantined` and is not shown |
| a move | The target exists and the source not | Finishes it |
| a move | Otherwise | Stops it: the rename did not happen |

Then a `staging/convert_<id>` folder of a conversion that a crash stopped goes to `trash/<time>/unfinished_convert_<id>`. It reads no other folder: files in `assets/` that the catalogue doesn't know are left alone. If a placed folder is already there (a copy by hand), it goes to the trash first.

## The trash

Delete never deletes: it moves the folder of the version to `trash/<time>/<asset_id>/v<n>`, also the last version of an asset, whose empty folder stays in `assets/`. So versions come back in any order, and a restore never overwrites a version that is there. The app never empties the trash. To put something back, close the app, then:

```bash
uv run --directory src/backend python -m earth_explorer.store trash             # list what can be restored
uv run --directory src/backend python -m earth_explorer.store restore <move_id>
```

Moving a folder back by hand does not restore it: the catalogue doesn't know it then. You can delete folders in `trash/` yourself when you no longer want them.

## Backups

- Before a migration changes a catalogue with data, the backend copies it to `backups/catalogue-<time>.sqlite`.
- To back up everything, close the app and copy the whole home. All folders in the catalogue are relative to the home, so a copy works in another place too (set `EARTH_EXPLORER_HOME` to it).
- To go back to a backup of the catalogue, close the app and copy it over `db/catalogue.sqlite`. Versions that were made after the backup are then in `assets/` but not in the catalogue, and are not shown.

## Data from before 25 December 2026

The old app kept its data in `assets/`, `sessions/`, `models.yaml` and `services.yaml` at the top of the repository. The app no longer reads it, and says so in the backend log at start. Close the app and run:

```bash
src/scripts/move-legacy-data.sh
```

It moves the settings to `.local/config/` and the old datasets and sessions to `.local/_legacy/<date>/`. Nothing is deleted or converted.
