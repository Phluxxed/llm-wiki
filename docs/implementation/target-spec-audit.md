# Audit against bfe0340

| Package | Already in place | Different | Missing at baseline |
| --- | --- | --- | --- |
| WP1 | Local retrieval, adapter fingerprints, receipt rollback | Graph enabled by default, wiki-local maintenance scripts | Packaged maintenance commands and structural-only eval |
| WP2 | OKF event reader, source reference validation, template headings | Legacy field names and open records, trust eligibility | Version-aware closed schemas, stamp, prefix migration, scaffold at 0.3 |
| WP3 | Stdio server, project matching, structured errors | Project scope used for reads | Opt-in, caller discovery, ownership, transactional write pipeline and tools |
| WP4 | MCP SDK v2 | Existing tools have no approval flow | Ledger, terminal grant, protocol-specific user dialog and host guard integration |
| WP5 | Built-in link graph | Edges represent body links and mentions | Vocabulary, growth checks, typed edges, coverage, resolution and relation writes |
| WP6 | Single-file reader, graph and page views | Metadata calculated at generation | View-time staleness, safe embeds, ontology views, matching 2D/3D interaction |
| WP7 | Compiler, project context, content enumeration | Existing eval measures page structure and judge scores | Labelled recall scoring and ranker registry |
| WP8 | Temporal revision records | These model claim history rather than a separate store | Optional bitemporal store. Omitted because no target feature consumes it |
| WP9 | Runtime adapter migration with receipts and rollback | The migration only handles runtime config and scripts | Corpus inventory, record migration, rehearsal, verifiable backups and deployment |

Package order follows dependencies. Package the maintenance commands first. Recall evaluation can use the compiler independently. Record schemas precede stamping, migration and writes. Write access depends on the common pipeline. Ontology reads can precede writes, and the relation renderer needs the canonical read model. The 0.3-only rollout supersedes the spec’s 0.2 runtime support. Keep legacy parsing within the
migration workflow. Deploy the branch against an existing wiki after its
OKF 0.3 migration verifies.
