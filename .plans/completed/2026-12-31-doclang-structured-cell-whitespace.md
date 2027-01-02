# DocLang PR #189 — whitespace between independent text blocks

31 December 2026 · Planned for [doclang-project/doclang#189](https://github.com/doclang-project/doclang/pull/189) · Reproduced at [f139380](https://github.com/doclang-project/doclang/commit/f13938024ea3b4a0a9c5d831809479916d61ffc9)

**Goal.** Reformatting the XML *between independent text blocks* must leave their reading unchanged. Preserve meaningful whitespace *inside* a text block, including a virtual one. Fix the shared C++ reader so consumers can call `DocumentIndex.item_text()` directly for cells, list items and transcript turns.

The list-marker fix in `f139380` already handles indentation and comments around `<marker>`. Keep it and its tests. This plan covers a separate problem in the body that follows the delimiter. All source paths below refer to the DocLang repository unless labelled otherwise.

## 1. Reproduce the 11 cell mismatches

A read-only comparison of 123 DCLX versions found 11 differing cell readings out of 234,898, across four tables in three versions. Each affected cell contained three sibling `<text>` elements and one hyperlink. Nine had a linked label between square brackets. The other two had longer fragments. Each gained exactly two spaces. Removing the link from a synthetic example reproduces the problem.

```xml
<doclang version="0.12">
  <table>
    <fcel/>
    <text>[</text>
    <text><href uri="https://example.org/"/>Map</text>
    <text>]</text>
    <nl/>
  </table>
</doclang>
```

Compare this with the same three siblings written next to each other. Both documents validate. With a single cell, the table reading isolates the same issue as the item lookup.

| Reading at `f139380` | Adjacent siblings | Indented siblings | Intended result for both |
| --- | --- | --- | --- |
| `index.item_text(cell.xpath)` | `[Map]` | `[ Map ]` | `[Map]` |
| `doc.at(xpath=table, mode="text")` | `[Map]` | `[ Map ]` | `[Map]` |
| `index.at(cell.xpath, is_virtual=True).text` | `""` | `""` | `""` |
| `index.table_at(table).cell_at(0, 0).text` | `"[\nMap\n]"` | `"[\nMap\n]"` | `"[\nMap\n]"` |
| Docling Core deserialized cell text | `[Map]` | `[Map]` | `[Map]` |

### Executable regression test

Add this test to `tests/test_native_index.py`. Run against the installed native extension at the baseline to see the failure, then against the patched build. The final three assertions protect existing behaviour.

```python
import pytest
from doclang import DoclangDocument


@pytest.mark.parametrize("version", ["0.11", "0.12"])
@pytest.mark.parametrize(
    "gap", ["", " ", "\t", "\n", "\r\n    ", "\n<!--x-->\n", "\n<?note x?>\n"]
)
def test_structured_cell_whitespace(version, gap):
    parts = [
        "<text>[</text>",
        '<text><href uri="https://example.org/"/>Map</text>',
        "<text>]</text>",
    ]
    doc = DoclangDocument(
        f'<doclang version="{version}"><table><fcel/>{gap.join(parts)}'
        "<nl/></table></doclang>"
    )
    assert doc.validate().ok()
    index = doc.document_index()
    table = "/doclang[1]/table[1]"
    cell = index.table_at(table).cell_at(0, 0)

    assert index.item_text(cell.xpath) == "[Map]"
    assert doc.at(xpath=table, mode="text") == "[Map]"
    assert index.at(cell.xpath, is_virtual=True).text == ""
    assert [index.at(p).text for p in cell.components] == ["[", "Map", "]"]
    assert cell.text == "[\nMap\n]"
```

## 2. Separate specification rules from SDK joining conventions

The [whitespace rules](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/spec.md#L233-L262), [virtual text definition](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/spec.md#L2283-L2301) and [table content model](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/spec.md#L2427-L2445) establish the following distinction.

- **Structured cell.** In `<fcel/><text>A</text> <text>B</text><nl/>`, each sibling body is an independent text block. Ignore the XML whitespace between them. Apply edge trimming separately to each block.
- **Virtual text.** In `<fcel/><bold>A</bold> <italic>B</italic><nl/>`, the formatting elements belong to one virtual text block. Keep the interior space. A run spanning formatting elements collapses to one space owned by its first contributor.
- **Literal content.** Preserve the decoded characters within `<content>`, even at block boundaries. Outside it, only space, tab, CR and LF count as XML whitespace. Ignore comments, processing instructions and nested element heads when reading the enclosing block.

**Proposed SDK convention.** Concatenate separately read block strings without adding a separator for the complete item reading. This matches the existing downstream reading and compact XML behaviour. Keep the documented [table view](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/docs/api/native-py-api.md#L596) with a newline between nonempty blocks. For two independent paragraphs `North` and `Sea`, these yield `NorthSea` and `North\nSea` respectively. The specification governs the reading of each block. The SDK chooses how to present several blocks as one string. Document that choice explicitly and keep component paths available to callers.

## 3. Fix the shared C++ reader for cells, list items and transcript turns

### Where the spaces enter

1. [`read_virtual()`](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/reading.h#L370-L391) creates one `block_reader` for the range after a delimiter. It skips the marker and hands the remaining range to `consume()`.
2. [`block_reader::consume()` and `characters()`](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/reading.h#L297-L341) share pending whitespace across recursion. With `inline_only=false`, the first `<text>` emits `[`. The following indentation creates a pending space, emitted just before `Map`. The same happens before `]`. Even with no indentation, `<text>A </text><text> B</text>` leaks an edge space across the boundary.
3. [`index_source.h`](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/index_source.h#L478-L488) calls this reader for the complete item. [`semantic_text()`](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/reading.h#L423-L452) and [list traversal](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/traversal.h#L235-L264) also consume it. [`index_table.h`](https://github.com/doclang-project/doclang/blob/f13938024ea3b4a0a9c5d831809479916d61ffc9/src/doclang/index_table.h#L160-L188) constructs the separate grid view.

### Implementation sequence

- [ ] Land failing fixtures first. Include a case without a hyperlink, a non-punctuation case and at least two consecutive cells. Record both the complete item and individual component readings.
- [ ] Keep the existing delimiter ranges. Skip list markers, turn attribution, cue prefixes and head properties according to their context. Preserve the legacy path for content inside `ldiv`. Prevent whitespace or property state leaking across adjacent items, `nl` or the end of the host.
- [ ] Within each range identify independent semantic blocks and unwrapped text using the versioned content model. A whitespace-only node between sibling blocks cannot start a virtual block. Check for meaningful raw text and text-level elements across the relevant segment before deciding whether a leading `formula` or `code` is inline. Compare [Docling Core's classification and traversal](https://github.com/docling-project/docling-core/blob/56ed7b785473649d3a4e666c48eb27a49224445c/docling_core/transforms/serializer/_doclang_utils.py#L1130-L1232) against the specification.
- [ ] Start a fresh reading for each independent block and finish it before the next. Discard its pending ordinary edge whitespace. Share the pending run across inline descendants of one block, preserving ownership and literal `content`. Apply this distinction at the item boundary. Resetting at every child tag would break valid inline content.
- [ ] Assemble the complete item in source order, preserving inline formulas and code. Leave nested tables, images and head metadata independently addressable. Keep the current own-text records, byte ranges, run offsets, revision lifetime and index memory limits. Avoid a second DOM or a full-document traversal for every cell.
- [ ] Use the shared result in `item_text()`, `at(mode="text")` and applicable iterators. Retain their documented separators *between* distinct items. Avoid punctuation rules, removal of all whitespace-only nodes, final string trimming or changes to writer indentation as fixes for this reader issue.
- [ ] Update the native API guides, conformance register and changelog. If a specification clarification is useful, illustrate the two cell forms and identify the joining policy as an SDK choice.

## 4. Verify reading order, literal spaces, formatting and offsets

The cases below are cell bodies between `<fcel/>` and `<nl/>`. Use actual characters in tests. Here `␠` marks one space and `↵` a line break. Expected values are for `item_text()`.

| Body | Baseline | Expected |
| --- | --- | --- |
| `<text>A</text><text>B</text>` | `AB` | `AB` |
| `<text>A</text>↵␠␠<text>B</text>` | `A␠B` | `AB` |
| `<text>A␠</text><text>␠B</text>` | `A␠B` | `AB` |
| `<text>A</text>␠<!--x-->␠<?p x?>␠<text>B</text>` | `A␠B` | `AB` |
| `<text>A<content>␠␠</content></text>↵<text>B</text>` | `A␠␠␠B` | `A␠␠B` |
| `<bold>A</bold><italic>B</italic>` | `AB` | `AB` |
| `<bold>A</bold>↵␠<italic>B</italic>` | `A␠B` | `A␠B` |
| `A<content>␠␠</content>B` | `A␠␠B` | `A␠␠B` |
| `Rate␠<formula>x</formula>␠today` | `Rate␠x␠today` | `Rate␠x␠today` |
| `A<formula>n</formula>B` | `AnB` | `AnB` |

Add explicit checks for the following behaviours.

- In `<bold>A </bold> <italic> B</italic>`, the single resulting space belongs to the bold run. Non-breaking spaces, combining marks and literal CDATA inside `content` survive.
- In `See <formula>x<superscript>2</superscript></formula> now`, the complete reading is `See x2 now`. The virtual record still reads `See now`, with `now` at the half-open code-point interval `[4, 7)`. The formula has its own path and offsets. Never apply own-text offsets directly to the flattened string.
- Test an empty block, a metadata-only cell, multiple adjacent delimiters, a page break and a nested table or picture. Check a heading-level edit elsewhere, DCLG and DCLX save/reopen, then exact Undo. Readings must remain stable and the original XML bytes must return after the inverse.

## 5. Run cross-language tests and downstream compatibility checks

**Upstream regression suite**

- [ ] Exercise both 0.11 and 0.12. The indentation issue was reproduced in `table`, `index` and chart `tabular` cells, `list` items and `track` turns. Include `fcel`, header cells, `ldiv`, `bdiv` and `voice`. Test compact, indented, CRLF, comment and processing-instruction variants.
- [ ] Extend `tests/conformance/items.dclg` or add a dedicated paired fixture. Use independent expected strings. Check the same fixtures through `tests/c/test_conformance.c`, `tests/cpp/test_reading.cpp`, `tests/cpp/test_sdk_conformance.cpp`, `tests/test_native_index.py`, `tests/test_native_tables.py` and `rust/doclang/tests/conformance.rs`. Retain the marker-padding tests in `tests/test_native_document.py`.
- [ ] From outside the source checkout, run the focused Python tests against a freshly built wheel. Confirm `DocumentIndex.item_text` is present and record the loaded extension path. Run the native and binding suites on the same revision. Compare index construction time and peak memory on a large table.

**Downstream acceptance**

- [ ] Run both readers on the same immutable archive bytes. Resolve each cell by its original physical delimiter path. Compare exact strings, including punctuation, literal whitespace and Unicode. Log counts and synthetic reproductions without copying private documents into the upstream fixtures.
- [ ] On the original sample, require 234,898 of 234,898 matching cell readings and 24,249 of 24,249 matching list items across 123 versions. Review the 11 previous differences individually. Check all cell paths, anchors, spans and header roles remain stable.
- [ ] Reopen saved evidence for an affected cell and for another cell in the same table. The downstream digest includes every cell's text. A two-space change in one cell can invalidate evidence elsewhere in that table. Preserve existing evidence and indexes until compatibility is verified.
- [ ] Archive and editor integration can proceed in parallel. Switch downstream cell extraction to `item_text()` once the comparison passes. Keep the richer grid view available for presentation.
