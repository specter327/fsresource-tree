# Design: Extension-based semantic file taxonomy

**Status:** Design proposal; runtime implementation is tracked in the stacked implementation PR.  
**Scope:** Phase 8.5 — in-memory format classification and filtering  
**Related:** `docs/design/in-memory-resource-queries.md`, `fsresourcetree/query.py`

## 1. Contract

The built-in registry assigns each recognized modeled file extension exactly one primary semantic category:

- `document`
- `image`
- `audio`
- `video`
- `archive`
- `code`

There is no `text` primary category and no category alias or umbrella expansion. Plain-text formats are part of `document`, alongside PDF, office documents, rich-text formats and e-books.

Classification uses only the modeled `File.extension`. The query engine does not open a file, inspect a header, read bytes, call a MIME detector or verify that physical content matches the extension. An absent or unrecognized extension evaluates as UNKNOWN for the `format` field.

## 2. Goals and boundaries

1. Provide useful, stable categories for common file searches without requiring callers to maintain extension lists.
2. Keep audio and video distinct.
3. Preserve deterministic, case-insensitive extension normalization.
4. Preserve three-valued query semantics for unknown or inapplicable formats.
5. Keep classification model-only and independent of providers, physical inspection and file contents.
6. Keep the public query expression finite, typed and safe; no arbitrary callbacks, regex engine, dynamic imports or executable rules.

This is an extension-based semantic classification, not a MIME-type abstraction or content-validation mechanism.

## 3. Primary categories and initial extension coverage

Each extension belongs to exactly one category.

| Category | Scope | Initial extensions |
|---|---|---|
| `document` | Plain text, structured text documents, office documents, PDF, rich text and e-books | `txt`, `md`, `markdown`, `rst`, `csv`, `tsv`, `log`, `nfo`, `tex`, `org`, `pdf`, `doc`, `docx`, `odt`, `rtf`, `xls`, `xlsx`, `ods`, `ppt`, `pptx`, `odp`, `epub`, `mobi` |
| `image` | Raster, vector and common still-image formats | `png`, `jpg`, `jpeg`, `gif`, `webp`, `bmp`, `svg`, `tif`, `tiff`, `ico`, `heic`, `heif`, `avif` |
| `audio` | Audio-only and audio-sequence formats | `mp3`, `wav`, `ogg`, `flac`, `m4a`, `aac`, `opus`, `wma`, `aiff`, `aif`, `mid`, `midi`, `amr` |
| `video` | Video/container formats commonly used for moving pictures | `mp4`, `mkv`, `mov`, `avi`, `webm`, `wmv`, `m4v`, `mpg`, `mpeg`, `3gp`, `ogv`, `m2ts` |
| `archive` | Compressed archives and common archive containers | `zip`, `tar`, `gz`, `bz2`, `xz`, `7z`, `rar`, `zst`, `tgz`, `tbz2`, `txz` |
| `code` | Source code, scripts, markup, configuration and structured text used as code/data interchange | `py`, `pyi`, `js`, `ts`, `jsx`, `tsx`, `java`, `c`, `h`, `cpp`, `hpp`, `rs`, `go`, `sh`, `bash`, `html`, `css`, `json`, `yaml`, `yml`, `toml`, `xml`, `sql`, `php`, `rb`, `swift`, `kt`, `kts`, `cs`, `scala`, `pl`, `ex`, `exs`, `hs`, `lua` |

The extension assignment is curated and singular. Ambiguous extensions must retain one documented category or remain unknown until a stable useful assignment is justified. In particular, `.ts` is TypeScript source and belongs to `code`; `.m2ts` is used for MPEG transport-stream video.

`PROGRAM` is not a category in this taxonomy increment. Executable and package classification would require a separate explicit contract and extension set.

## 4. Query semantics

The existing `FieldPredicate("format", operator, value)` API remains the public query mechanism.

- `eq` compares the primary category label directly.
- `ne` is the logical negation of that category comparison.
- `in` matches when the primary category belongs to the supplied finite set of categories.
- String operators (`contains`, `starts_with`, `ends_with`, `glob`) retain their normal direct comparison against the primary category label.
- Category values are validated against the six built-in categories. Unknown category names fail during predicate construction.
- An absent or unrecognized extension remains UNKNOWN, not FALSE.
- Existing `AllOf`, `AnyOf`, `IndeterminateMatch` and result ordering semantics remain unchanged.

## 5. Extension normalization and applicability

- Accept an optional leading dot in extension query operands.
- Normalize extensions case-insensitively using the existing `casefold()` behavior.
- Normalize only the modeled extension, not the physical path or file contents.
- Use the final modeled extension according to the existing `File.extension` contract; compound-extension inference is not added.
- Do not infer an extension from file content or inspect a symbolic-link target.
- Directories, symbolic links and special entries remain UNKNOWN for `format`.

## 6. Registry ownership

The built-in registry remains immutable and owned by the package. Application-supplied registries are not included in this increment. No mutable module-level registration function is added.

## 7. Compatibility and side effects

- This taxonomy intentionally changes the previous primary `text` category: its extensions are now classified as `document`.
- The six category labels are the complete built-in category set for this increment; there are no aliases.
- The `format` field remains a classification of the modeled extension, not an assertion about actual content.
- No existing `find()` behavior, traversal behavior, resource model, serialization schema or provider contract changes.
- No mandatory dependency is added.
- No scan, inspection, profile, provider, monitor or filesystem mutation is triggered by classification.

## 8. Acceptance tests

1. Every approved extension maps to exactly one of the six categories.
2. Plain-text extensions such as `.txt`, `.md` and `.csv` classify as `document`.
3. Office and PDF extensions such as `.pdf`, `.docx`, `.xlsx` and `.pptx` classify as `document`.
4. `.wav`, `.ogg` and `.mp3` classify as audio; `.mp4`, `.mkv` and `.webm` classify as video.
5. `.ts` remains code and `.m2ts` is video.
6. Extension normalization accepts upper/lowercase and optional leading dots.
7. Unknown and absent extensions produce UNKNOWN and preserve indeterminate-field reporting.
8. Unknown category names fail during predicate construction; no aliases are accepted.
9. `eq`, `ne` and `in` compare the six primary category labels directly, including in nested AND/OR expressions.
10. Query evaluation preserves deterministic traversal order and original resource identity.
11. Provider spies prove that format classification and query evaluation make no provider calls.
12. Tests prove no content reads, header inspection, MIME sniffing, filesystem mutation or cache updates occur.
13. Query, renderer-filtering and regression suites pass on supported platforms, including real Termux validation.

## 9. Explicit non-goals

- MIME type detection or content verification.
- File-content reads, hashes, streams or magic-byte inspection.
- Compound-extension inference.
- Multiple primary categories per extension.
- Category aliases or umbrella expansion.
- A `text` primary category.
- `PROGRAM` classification in this increment.
- User-defined executable predicates or regex matching.
- Mutable global registration or application-supplied registries.
- Changes to polling, monitoring, scanning, inspection or provider lifecycle.
