# ADR 013. Refuse ambiguous corpus migrations

Share the existing hash-checked operation, backup, verification and rollback machinery. A prefix migration changes YAML keys without serialising the page again. A record migration can update shape and catalogue history but must block on missing authorship, ambiguous field types and legacy sources requiring changes. An owner or review date supplies no evidence about who generated content. Keep the deployed version gate off until all active wikis meet the contract.
