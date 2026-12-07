# ADR 012. Calculate expiry when the reader opens

Embed the deadline and validity flag so a saved reader can show a page becoming stale without a rebuild. Escape script-sensitive characters when serialising page data. Preserve the existing single-file reader and its navigation.
