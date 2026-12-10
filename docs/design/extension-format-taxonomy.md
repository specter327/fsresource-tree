# Design: Extension-based semantic file taxonomy

**Status:** Design proposal; no runtime implementation is included in this change.  
**Scope:** Phase 8.5 — in-memory format classification and filtering  
**Related:** `docs/design/in-memory-resource-queries.md`, `fsresourcetree/query.py`

## 1. Current behavior

The query implementation already classifies a modeled `File` from its `extension` using a private immutable mapping. The existing primary categories are:

- `text`
- `document`
- `image`
- `audio`
- `video`
- `archive`
- `code`

Classification is based exclusively on the modeled extension. The query engine does not open a file, inspect a header, read bytes, call a MIME detector or verify that the physical content matches the extension. An absent or unrecognized extension evaluates as UNKNOWN for the `format` field.

This design expands and documents that existing contract; it does not introduce content inspection or a MIME-type abstraction.

## 2. Goals

1. Make extension-based categories useful for common searches without requiring callers to maintain extension lists.
2. Keep audio and video distinct and classify common formats consistently.
3. Support broad semantic labels without losing useful narrower categories.
4. Preserve deterministic, case-insensitive extension normalization.
5. Preserve three-valued query semantics for unknown or inapplicable formats.
6. Keep classification model-only and independent of providers, physical inspection and file contents.
7. Keep the public query expression finite, typed and safe; no arbitrary callbacks, regex engine, dynamic imports or executable rules.

## 3. Taxonomy model

### 3.1 Primary categories

The built-in registry assigns each recognized extension exactly one primary category:

| Primary category | Scope |
|---|---|
| `text` | Plain-text and text-oriented files such as TXT, Markdown, reStructuredText, CSV and logs |
| `document` | Office documents, PDF, rich-text documents and electronic-book formats |
| `image` | Raster, vector and common still-image formats |
| `audio` | Audio-only and audio-sequence formats |
| `video` | Video/container formats commonly used for moving pictures |
| `archive` | Compressed archives and common archive containers |
| `code` | Source code, scripts, markup, configuration and structured text used as code/data interchange |

Primary classification remains singular. For example, `.txt` remains `text`; `.docx` is `document`; `.wav` and `.ogg` are `audio`; `.mp4` is `video`.

### 3.2 Category aliases and umbrella labels

A query category may be an alias that expands to one or more primary categories. The initial umbrella alias is:

- `document` — matches both primary `document` and primary `text`.

This makes a broad document search include plain-text documents such as `.txt` without reclassifying them or removing the narrower `text` category. The primary `text` category remains independently queryable.

Alias expansion is explicit, finite and immutable. It is not transitive unless the registry definition explicitly declares the expansion. Unknown category names are rejected when constructing a format predicate. Existing primary category names remain valid.

The alias does not imply that every text file is a human-authored document; it is a practical search grouping, not a statement about content or intended use.

## 4. Initial extension coverage

The implementation should review and expand the built-in mapping using a curated, documented set. The following are candidate coverage, not a promise that every extension is already recognized.

| Category | Candidate extensions |
|---|---|
| text | `txt`, `md`, `markdown`, `rst`, `csv`, `tsv`, `log`, `nfo`, `tex`, `org` |
| document | `pdf`, `doc`, `docx`, `odt`, `rtf`, `xls`, `xlsx`, `ods`, `ppt`, `pptx`, `odp`, `epub`, `mobi` |
| image | `png`, `jpg`, `jpeg`, `gif`, `webp`, `bmp`, `svg`, `tif`, `tiff`, `ico`, `heic`, `heif`, `avif` |
| audio | `mp3`, `wav`, `ogg`, `flac`, `m4a`, `aac`, `opus`, `wma`, `aiff`, `aif`, `mid`, `midi`, `amr` |
| video | `mp4`, `mkv`, `mov`, `avi`, `webm`, `wmv`, `m4v`, `mpg`, `mpeg`, `3gp`, `ogv`, `m2ts` |
| archive | `zip`, `tar`, `gz`, `bz2`, `xz`, `7z`, `rar`, `zst`, `tgz`, `tbz2`, `txz` |
| code | Existing source/script/configuration extensions plus common additions such as `php`, `rb`, `swift`, `kt`, `kts`, `cs`, `scala`, `pl`, `ex`, `exs`, `hs`, `lua` |

Extension assignment must be reviewed rather than guessed from a MIME database. Ambiguous extensions must either retain one documented primary category or remain unknown until a stable useful assignment is justified. In particular, `.ts` is retained as TypeScript source in the `code` category and is not also assigned to MPEG transport-stream video; `.m2ts` is available for that video family. The implementation must not classify an extension into multiple primary categories.

## 5. Query semantics

The existing `FieldPredicate("format", operator, value)` API remains the public query mechanism.

- `eq` matches a primary category or a declared alias/umbrella category.
- `ne` is the logical negation of that same category match.
- `in` matches when the primary category belongs to the expansion of at least one requested category.
- Existing string-matching operators (`contains`, `starts_with`, `ends_with`, `glob`) retain their current behavior against the primary category label and do not expand aliases. Alias expansion is limited to `eq`, `ne` and `in`.
- A recognized extension always has one primary category.
- An absent or unrecognized extension remains UNKNOWN, not FALSE.
- Existing `AllOf`, `AnyOf`, `IndeterminateMatch` and result ordering semantics remain unchanged.

The implementation must validate category names against the immutable set of primary categories and aliases. Empty strings, unknown categories and invalid operand types fail during predicate construction.

The current public query result remains a tuple of original resource references. No cloned or filtered hierarchy is created.

## 6. Extension normalization

- Accept an optional leading dot in query operands.
- Normalize extensions case-insensitively using the existing `casefold()` behavior.
- Normalize only the modeled extension, not the physical path or file contents.
- Use the final modeled extension according to the existing `File.extension` contract; compound-extension inference is not added in this increment.
- Do not infer an extension from a file's content or inspect a symbolic-link target.
- Directories, symbolic links and special entries remain UNKNOWN for `format`.

## 7. Registry ownership and extensibility

The built-in registry remains immutable and owned by the package. Application-supplied registries are not included in the first implementation increment.

Reason: allowing custom categories changes predicate-construction validation, alias expansion, registry identity and reproducibility of query results. A future extension must define those contracts together rather than accepting an unvalidated mutable mapping or global registry mutation.

The implementation should keep the internal representation isolated enough that a later explicit immutable registry type can be introduced without exposing the private mapping. It must not add a mutable module-level registration function.

## 8. Compatibility

- Preserve all existing primary category names and existing extension assignments unless a separately documented correction is approved.
- The `format` field remains a classification of the modeled extension, not an actual content format.
- The new `document` umbrella intentionally broadens matches to include `text`; the narrower `text` predicate remains available.
- No existing `find()` behavior, traversal behavior, resource model, serialization schema or provider contract changes.
- No mandatory dependency is added.
- No scan, inspection, profile, provider, monitor or filesystem mutation is triggered by classification.

## 9. Acceptance tests

1. Every existing extension retains its current primary category.
2. The expanded registry covers each approved extension and rejects accidental duplicate assignments.
3. Extension normalization accepts upper/lowercase and optional leading dots.
4. `.wav`, `.ogg` and `.mp3` classify as audio; `.mp4`, `.mkv` and `.webm` classify as video.
5. `.txt` remains primary `text`, while the `document` umbrella query matches both `text` and `document`.
6. Narrow `text` queries do not match office-document primary categories.
7. Unknown and absent extensions produce UNKNOWN and preserve indeterminate-field reporting.
8. Invalid category aliases and malformed operands fail during predicate construction.
9. `eq`, `ne` and `in` use consistent alias expansion semantics within nested AND/OR expressions.
10. Query evaluation preserves deterministic traversal order and original resource identity.
11. Provider spies prove that format classification and query evaluation make no provider calls.
12. Tests prove no content reads, header inspection, MIME sniffing, filesystem mutation or cache updates occur.
13. Existing query, renderer-filtering, video example and complete regression suites pass on GNU/Linux, Windows and real Termux.

## 10. Explicit non-goals

- MIME type detection or content verification.
- File-content reads, hashes, streams or magic-byte inspection.
- Compound-extension inference.
- Multiple primary categories per extension.
- User-defined executable predicates or regex matching.
- Mutable global registration.
- Application-supplied registries in this increment.
- Changes to polling, monitoring, scanning, inspection or provider lifecycle.
