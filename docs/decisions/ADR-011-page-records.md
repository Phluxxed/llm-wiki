# ADR 011. Read records directly and validate additive schemas

Use the existing YAML reader and OKF time interpretation. A date alone starts at midnight UTC. A shared schema parser checks the packaged base plus fields declared for the page type. Compare type declarations against Git to identify changes that would invalidate old records.

Keep verification distinct from a content edit. Hand-edit stamping uses the file modification time, keeps the body and verification records, and serialises with runtime writes. Leave the global version cutover pending until the active wiki inventory is complete.
