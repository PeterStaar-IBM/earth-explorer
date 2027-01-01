# Notes for coding agents

## Documents go through DocLang

Everything that reads or changes a document (a DCLX file, or the DocLang markup in it) uses the `doclang` package and its native API. Don't write code of your own for it.

- **Don't** open a DCLX with `zipfile`, and don't read or change its `document.xml` with an XML parser, regular expressions or string replacement.
- **Open** an archive with `read_dclx` of `src/backend/earth_explorer/doclang_io.py`. It gives a `DoclangXDocument`, with the limits and the errors of the app. Read a part with `part_bytes`.
- **Call** DocLang directly, with `from doclang import ...` at the top of the file. Don't put a class of our own around it.
- **Change** a saved document through `archive_editor.py`, which has DocLang write the edit and then checks that nothing else changed. A change makes a new version: never write over a saved file.
- **When DocLang can't do something,** say so and propose the change to DocLang. Don't work around it here.

Docling still has its own tasks, through its own functions for DocLang:

- It makes new documents: from PDFs, web pages and other files, and those that the app writes, such as summaries.
- It says which item each element became, for the numbers in `document_index.py`.
- It reads a document that is added or edited, to check that it can.

Only a test or a check script may use `zipfile`, to make an archive that is broken on purpose.

The API is in DocLang's [guide for Python](https://github.com/doclang-project/doclang/blob/5c3b247f2a127e8cb65c5e421ac0534a87d6041e/docs/api/native-py-api.md), at the commit that `uv.lock` has. How to update DocLang, and how to compare a library before and after it, is in [docs/development.md](docs/development.md#a-new-doclang-or-docling).
