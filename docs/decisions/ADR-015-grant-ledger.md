# ADR 015. User-only grants with a terminal fallback

Verify the hash chain and independently stored head under a shared file lock. Append and fsync events under the exclusive lock. Verify before using any grant. Base ownership remains independent of ledger integrity.

Use SDK 2.3 form resolution for both supported protocols. The server defaults to a terminal grant. Set LLM_WIKI_USER_ONLY_ELICITATION=1 only after the host operator has verified that the dialog is private to the user. The host must protect the ledger files and restrict the grant command. The runtime does not install host-specific guards. Set LLM_WIKI_SESSION_ID_ENV to the name of the host's session variable for non-interactive revocation.
