# Card-first search

Ingest source text before querying. Each card has version 1, a SHA-256 of the exact source bytes, topic and entity arrays, and claims and sections with a label and validated half-open UTF-8 byte ranges. Supply a JSON card (the JSON subset of YAML), or omit it for deterministic extractive metadata. The built-in extractor uses line labels, term frequencies and capitalization. A supplied card can contain richer annotations.

```sh
jev-engine demo.db ingest --scope notes --id a --source note.txt
echo '{"op":"explain","scope":"notes","query":"inventory","predicate":"is supported by"}' | jev-engine demo.db
echo '{"op":"search","scope":"notes","query":"inventory","predicate":"is supported by","max_docs":4,"max_routes":4,"max_passages":2}' | jev-engine demo.db
```

The shortlist uses SQLite FTS5 over card metadata. A routing decision opens at most one cited passage, and verification reads those source bytes. Results carry source hashes and byte offsets. Warm requests use the same limits and decision identities. Model calls occur only on misses. Supply scope, mode `exhaustive` and `max_exact_docs` for the explicit reference path. Older databases need `backfill_card` per scope and document ID; derived cards can be replaced with authored ones. Interactive serving, contention, and retrieval quality on real user cards still require validation.

Set `"bypass":true` on a card search to score without reading or populating
the decision cache. Each distinct label for a source range can use a route
until one succeeds. Identical labels for that range are deduplicated, and the
source passage is opened at most once per search.
For a bounded card search, set `reply_deadline_ms` and `validation_reserve_ms` in the JSON request. The CLI writes and flushes one JSON line; read that line to receive the response, then reap the process separately. Waiting for EOF includes drain time. The reserve covers client-side validation and launch/scheduling overhead and should be tested on the deployment host. The engine clock starts at CLI entry. A partial response contains only verified passages observed before the cutoff, with coverage and outstanding-scorer status. An already admitted call can continue after the line is delivered. Partial result sets are never cached as complete.
