---
name: prepare-search-query
version: 0.1.0
description: Validate a task-supplied search query without adding private context.
owner: android.sequence.prepare_search_query
---

# Prepare Search Query

Accept only the declared query and optional result limit. Remove surrounding
whitespace from the query without expanding, rewriting, or appending any text.
Require a nonblank query of at most 512 characters. Use a limit of 5 when none
is supplied; an explicit limit must be an integer from 1 through 10.

Return only query and limit. Do not read files, identity, images, conversation
history, runtime-private fields, or credentials. Do not perform network work,
discover services, launch processes, or generate an answer. The trusted owner
executes this fixed procedure; Markdown is not executable code or authority.
