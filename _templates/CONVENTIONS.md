# {WIKI_NAME} conventions

{PRIMARY_TYPES_TABLE}

Use one folder for each primary type. Keep entity and concept pages in `entities/`. Keep immutable original material in `sources/`. Each page has a matching type template under `_templates/`. The template's level-two headings are required. The matching `.schema.yaml` file declares searchable fields, placement and the review window.

Use OKF 0.3 for new wikis. The root index declares the version, title and description. Catalogue each page under its category as `* [Title](./folder/page.md) - description`. The log has one date heading per day, newest first, and one bullet per change.

Each page declares type, title, description, tags, status, x-llmwiki-owner, x-llmwiki-category and generated. Status is draft, stable or deprecated. An actor uses scheme:id or tool/version. Use sources for resources that support a claim. Each footnote names a source id. Use x-llmwiki-mentioned_in for mentions. Accepted temporal decisions belong in x-llmwiki-temporal_claim_revisions. Type schemas may add fields. Preserve their committed indexes, field types and enum choices.

A content change updates generated and the type's stale_after deadline. Keep existing verified entries. Use wiki_confirm_page after checking live evidence. A verification predating the latest content change cannot establish trust. Run `llm-wiki stamp --wiki . --by <actor>` after hand edits. The host handles the end-of-session commit.

The write tools require an explicit wiki opt-in. Check wiki_write_scope before editing. For cross-project access, the user approves a grant through their host or terminal. A typed relation called replaced_by describes a relationship. The superseded_by field points readers from a retired page to its successor.

Install the shared runtime into the local environment with `uv venv && uv pip install -e /path/to/llm-wiki`. Run `.venv/bin/python3 scripts/lint.py --json` and `.venv/bin/python3 scripts/render.py` after writes. Use `.venv/bin/python3 scripts/eval.py --gate` for structural validation and `.venv/bin/python3 scripts/query.py --json` for page queries.
