# ADR 014. Resolve ownership inside the stdio server

Use the server process working directory and Git remotes with the existing ProjectIndex. Calls cannot supply the writer identity. The host sets LLM_WIKI_ACTOR_PREFIX and passes the model for each write. Start one server in each workspace. Content writes are opt-in per wiki.

Hold one wiki lock across permission checks, page and catalogue changes, lint comparison and render. Restore the original bytes on failure. A verification updates verification history and expiry independently of generated. The host owns Git commits.
