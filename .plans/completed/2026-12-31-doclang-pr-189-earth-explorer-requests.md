# DocLang PR #189 — changes that Earth Explorer needs first

31 December 2026 · For [doclang-project/doclang#189](https://github.com/doclang-project/doclang/pull/189) · Checked at [40584bb](https://github.com/doclang-project/doclang/commit/40584bbe0db7757c47285b9ca2d1c4b1abfb11cd)

**Goal.** Earth Explorer continues from the PR, without waiting for a DocLang release. **No downloadable wheels are needed now:** setup compiles DocLang from a pinned commit (§4). This lists what must change in the PR before the [integration](2026-12-31-earth-explorer-doclang-integration.md) starts. File paths refer to the DocLang repository.

| # | Change | Needed for | Priority |
| --- | --- | --- | --- |
| 1 | Look up the default resolution once | Index and validation of converted PDFs | Required |
| 2 | Ignore whitespace between independent text blocks | Same cell text, so stored evidence stays valid | Required before the index is switched |
| 3 | A version number of its own | Telling this build from the one on PyPI | Recommended. The lockfile already names the commit |
| 4 | A commit that stays available and builds in place | `npm run setup` compiles DocLang on each computer | Required |
| 5 | Headings inside pictures don't change the outline | Heading parents and the TOC | Recommended. The app can work around it |

## 1. Look up the default resolution once

**Problem.** Indexing and validation take quadratic time when elements have a `<location>` and the document has no `<head>`. That is the normal output of a PDF conversion.

`default_limit()` in `src/doclang/validation/rules.h` calls `first_child(root, "head")` for every coordinate without its own `resolution`. Without a `<head>`, each call goes through all children of the root. Callers:

- `coordinate_resolution()` in `rules.h`, used by `validate_location_block()` and by `src/doclang/traversal.h`
- `traversal.h`, directly, for the scale of each axis
- `src/doclang/quad.h`, directly (new in `40584bb`)

So `document_index()`, `iter_elements()`, `iterate_items()` and `validate()` are all slow.

**Measured** on an Apple Silicon Mac, one run each, before and after the fix below.

| Document | Call | Now | Fixed |
| --- | --- | ---: | ---: |
| 5,000 texts with 4 locations | `document_index()` | 1.02 s | 0.02 s |
| 10,000 texts with 4 locations | `document_index()` | 3.75 s | 0.04 s |
| | `validate()` | 3.88 s | 0.06 s |
| | `iter_elements()` | 3.75 s | 0.05 s |
| | `iterate_items()` | 3.67 s | 0.01 s |
| List of 10,000 items with 4 locations | `iterate_items()` | 3.82 s | 0.02 s |
| Largest library file, 3.3 MB XML | `document_index()` | 4.64 s | 0.14 s |
| | `validate_archive()` | 4.64 s | 0.14 s |

**Reproduce**

```python
import time
from doclang import DoclangDocument

locations = "".join(f'<location value="{n}"/>' for n in (1, 2, 3, 4))
for count in (5_000, 10_000):
    doc = DoclangDocument(f'<doclang version="0.11">{f"<text>{locations}abc</text>" * count}</doclang>')
    start = time.perf_counter()
    doc.document_index()
    print(count, round(time.perf_counter() - start, 2))
```

**Fix.** Replace `default_limit()` and `coordinate_resolution()` in `rules.h` by a value that is read once and passed on. The functions that need it no longer get the root, so they can't search it again.

```cpp
// How often this thread looked up the document defaults. For tests.
inline thread_local std::size_t resolution_lookups = 0;

// The default resolution of each axis. Read it once, then pass it on.
struct default_resolution
{
  double width = 512.0, height = 512.0;

  static default_resolution read(pugi::xml_node root, bool accept_empty_namespace)
  {
    ++resolution_lookups;
    const auto head = first_child(root, "head", accept_empty_namespace);
    const auto node = first_child(head, "default_resolution", accept_empty_namespace);
    const auto value = [&](const char* name) {
      const auto attribute = node.attribute(name);
      return attribute ? number(attribute.value()) : 512.0;
    };
    return { value("width"), value("height") };
  }
  double axis(bool x_axis) const { return x_axis ? width : height; }
  double of(pugi::xml_node location, bool x_axis) const
  {
    const auto attribute = location.attribute("resolution");
    return attribute ? number(attribute.value()) : axis(x_axis);
  }
};
```

Where it is read, and who gets it:

| File | Read once | Passed to |
| --- | --- | --- |
| `validation/rules.h` | Before the loop over the location blocks | `validate_location_block()`, in place of `root` |
| `index_source.h` | In the constructor of `reader`, as a member | `detail::locations()` |
| `traversal.h` | In the constructor of `document_cursor`, as a member. The cursor already refuses a changed document | `detail::locations()`, `doclang_location_values()` |
| `traversal.h`, bounding box of one path | At the call, as it is one element | `doclang_location_values()` |
| `quad.h` | At the start of `validate_quad()` | Its own loop |

For example in `validation/rules.h`:

```cpp
const auto defaults = detail::default_resolution::read(root, accept_empty_namespace);
for(const auto node : nodes)
  {
    if(detail::named(node, "location", accept_empty_namespace)
       and not detail::named(detail::previous_element(node), "location", accept_empty_namespace))
      {
        detail::validate_location_block(node, defaults, version, accept_empty_namespace, issues);
      }
  }
```

**Regression test** for `tests/cpp/test_reading.cpp`, which then also includes `<doclang/index.h>`. It counts lookups, so it does not depend on the speed of the computer.

```cpp
for(std::size_t size : { 10, 1000 })
  {
    std::string xml = "<doclang version=\"0.12\">";
    for(std::size_t i = 0; i < size; ++i)
      {
        xml += "<text><location value=\"1\"/><location value=\"2\"/>"
               "<location value=\"3\"/><location value=\"4\"/>A</text>";
      }
    dclg_document doc;
    CHECK(doc.read(xml + "</doclang>"));
    validation_detail::resolution_lookups = 0;
    doc.index({});
    CHECK(validation_detail::resolution_lookups == 1);
    validation_detail::resolution_lookups = 0;
    CHECK(doc.validate().ok());
    CHECK(validation_detail::resolution_lookups == 1);
  }
```

**Tested** on a copy of `40584bb`: this code compiles, all 26 native tests pass, and the Python suite gives the same result as before. The new test fails when the lookup is put back into the loop.

**Work**

- [ ] Apply the fix in the four files.
- [ ] Add the regression test, and the same check for `iterate_items()`, which the test above does not cover.
- [ ] Keep the order: the coordinate's own `resolution`, then the default of its axis, then 512. Keep the handling of invalid values and of the empty namespace.
- [ ] Add locations without a `<head>` to `tests/cpp/benchmark.py`. The present flat and table cases have none, so they missed this.

**Done when** twice the elements take about twice the time in all four calls, with unchanged geometry results.

## 2. Ignore whitespace between independent text blocks

**Problem.** Indentation between two `<text>` elements in a cell is read as a space. It is only layout: each `<text>` is a block of its own.

```python
from doclang import DoclangDocument

parts = [
    "<text>[</text>",
    '<text><href uri="https://example.org/"/>Map</text>',
    "<text>]</text>",
]
table = "/doclang[1]/table[1]"
for gap in ("", "\n    "):
    doc = DoclangDocument(
        f'<doclang version="0.12"><table><fcel/>{gap.join(parts)}<nl/></table></doclang>'
    )
    index = doc.document_index()
    cell = index.table_at(table).cell_at(0, 0)
    print(repr(index.item_text(cell.xpath)), repr(doc.at(xpath=table, mode="text")), repr(cell.text))
```

| Reading | Adjacent | Indented, now | Indented, expected |
| --- | --- | --- | --- |
| `index.item_text(cell.xpath)` | `[Map]` | `[ Map ]` | `[Map]` |
| `doc.at(xpath=table, mode="text")` | `[Map]` | `[ Map ]` | `[Map]` |
| `cell.text`, with a newline between blocks | `[\nMap\n]` | `[\nMap\n]` | `[\nMap\n]` |

**Cause.** `read_virtual()` in `src/doclang/reading.h` uses one `block_reader` for all that follows the delimiter. That reader keeps whitespace pending until the next character, also across the end of a `<text>`. So the indentation after `[` becomes a space before `Map`.

**Fix.** Finish the reading at the end of each independent block, and drop its pending whitespace. Then join the blocks without a separator. Two cases show the difference:

| Cell body | Expected | Why |
| --- | --- | --- |
| `<text>A</text> <text>B</text>` | `AB` | Two blocks. The space between them is layout |
| `<bold>A</bold> <italic>B</italic>` | `A B` | One block with formatting. The space is text |

Starting again at every child element would break the second case. The same applies to list items and transcript turns.

**Work.** The steps, the full regression test and all cases are in the [whitespace plan](2026-12-31-doclang-structured-cell-whitespace.md). That plan counts if the two differ.

**Why it comes first.** In 123 library files, 11 of 234,898 cells read differently. An evidence digest covers all cells of its table, so one changed cell can invalidate evidence elsewhere in that table. The catalogue has 9,075 evidence rows.

**Done when** `item_text()` equals the app's reading for all 234,898 cells and all 24,249 list items.

## 3. A version number of its own

**Problem.** PyPI has had a pure Python `doclang 0.12.0` since 10 December. The PR builds a native wheel that is also called `0.12.0`. The lockfile tells them apart by the commit, but the version number does not: not in a log, a bug report, or an install without the lockfile.

**Work**

- [ ] Set a version above `0.12.0` and below `0.13`, such as `0.12.1.dev1`. The docling-core branch asks for `>=0.12,<0.13`. `0.13.0.dev1` does not satisfy that.
- [ ] Raise the number for each build that Earth Explorer takes. Never reuse one for other content.
- [ ] Check `utils/sync_version.py`, `utils/prepare_release.py` and their tests with a `.dev` version. They are written for `X.Y.Z`.

Tested: the package builds as `0.12.1.dev1`, and its library keeps the name `libdoclang.0.12`.

**Done when** `importlib.metadata.version("doclang")` identifies the build.

## 4. A commit that stays available and builds in place

**Decided.** There are no wheels to download for now. Earth Explorer pins a commit of the PR, and `uv sync --locked` compiles it during `npm run setup`.

**Tested** at `40584bb` on macOS with Apple Silicon and Python 3.13, on a copy of the backend project:

- It locks together with the current docling and docling-core branches, and installs `doclang._native`.
- CMake and Ninja need not be installed. A C++20 compiler and LibXml2 must be there: on a Mac the Xcode Command Line Tools have both.
- The whole sync took 44 s with an empty cache, and under 1 s when nothing had changed.

**Keep the commit with a branch, not a tag.** After a squash, a force push or a deleted branch, a commit can disappear, and then setup fails for everybody. A tag would prevent that, but it breaks DocLang's own scripts. With a local tag `earth-explorer-1`, `_version_from_git()` in `doclang/version.py` returned `None`, and `git describe --tags --abbrev=0`, which `utils/prepare_release.py` uses for the start of the release notes, returned that tag instead of `v0.12.0`. A branch has neither problem.

1. In DocLang, when CI is green for the final commit:

   ```sh
   git fetch origin
   commit=$(git rev-parse origin/feat/add-cpp-backend)
   git push origin "$commit:refs/heads/earth-explorer/pin-1"
   echo "$commit"
   ```

2. In Earth Explorer, in `src/backend/pyproject.toml`, with the full commit and not the name of the branch:

   ```toml
   [project]
   dependencies = [
     "doclang>=0.12,<0.13",
     # and the others, unchanged
   ]

   [tool.uv.sources]
   # Temporary: the native engine of doclang-project/doclang#189, compiled by setup. The commit is kept by the
   # branch earth-explorer/pin-1. Use the released version when there is one with wheels.
   doclang = { git = "https://github.com/doclang-project/doclang", rev = "<full commit>" }
   ```

   ```sh
   uv lock --project src/backend --upgrade-package doclang --upgrade-package docling-core
   ```

3. Check the build with an empty cache, on a copy of the project files, so that the app's own environment stays as it is. Run it in the root of Earth Explorer:

   ```sh
   work=$(mktemp -d)
   cp src/backend/{pyproject.toml,uv.lock,.python-version} "$work"
   (cd "$work" && UV_CACHE_DIR="$work/cache" uv sync --locked)
   (cd "$work" && .venv/bin/python -c 'import doclang._native
   from importlib.metadata import distribution
   print(distribution("doclang").read_text("direct_url.json"))')
   ```

   The last command must print the pinned commit. An `ImportError` means that the package without the native engine was installed.

**Work**

- [ ] Make the branch `earth-explorer/pin-1`, and never move or delete it while a version of Earth Explorer uses it. For a later commit, make `pin-2`.
- [ ] Keep the build from the source tree working without the checkout's development tools, as `source-archive` in CI does.

**Later.** With the first release that has wheels, replace the pinned commit by that version.

**Done when** `uv sync --locked` builds the pinned commit from an empty cache.

## 5. Headings inside pictures don't change the outline

**Problem.** `headings()` returns a heading inside a picture as if it were in the running text, whatever options are given. It also becomes the parent of what follows, and gets into the TOC. There are 18 such headings in 8 of the 123 library files.

```python
from doclang import DoclangDocument

doc = DoclangDocument(
    '<doclang version="0.12"><heading level="2">A</heading>'
    '<picture><heading level="1">In picture</heading></picture>'
    '<heading level="3">B</heading></doclang>'
)
for heading in doc.document_index().headings():
    print(heading.label, heading.depth, heading.parent_xpath)
# B is now under /doclang[1]/picture[1]/heading[1]. Expected: /doclang[1]/heading[1].
```

**Proposal.** This is an SDK convention, as the specification does not say which headings a TOC must have.

- [ ] In `src/doclang/navigation.h`, leave out headings inside a picture, table or other block by default. Keep those in transparent containers such as `group`.
- [ ] Add an option, such as `with_nested`, that returns them without making them the parent of body headings.
- [ ] Use the same rule in `create_toc()`. Describe it in the API guides and the conformance register, in all four languages.

**Without this** the app filters on `index.at(path).container_xpath` and computes the parents itself.

## Checked, and no change needed

- **Undo** only works on the open document, not after saving and reopening. The guide says so. The app makes its own inverse.
- **Versions such as `0.11.0`** are refused by the index and the editor. The specification asks for `MAJOR.MINOR`. No library file has one.
- **A newline at the end of a code block** is kept. That is right for literal `<content>`. The app trims it.
- **Limits** default to 1 GiB unpacked and 10,000 parts. `ArchiveLimits` can raise them to what the app allows.
- **Originals, untouched parts, page numbers, levels and spans** agreed with the app in the files checked.

## Order and handover

1. Changes 1 and 2, in either order. Then 5, if accepted.
2. Change 3, if accepted, then the branch of change 4 last, so that it contains the others.
3. Hand over the full commit and the name of the branch. Earth Explorer then repeats its comparison on the 123 files and its backend tests.

- [ ] CI is green on Linux, macOS and Windows for the pinned commit.
