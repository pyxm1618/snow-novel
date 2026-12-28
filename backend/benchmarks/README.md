# Synthetic long-book check

This is a single-author engineering workload for macOS or Linux. It has no manuscript input, outside corpus, model calls or network client. Run with the backend's locked Python 3.14 environment and PostgreSQL 16 tools as a non-root user. Choose a **fresh, short, private path outside the checkout** for each run. Its parent must exist. Run sequentially to limit disk and CPU contention.

From the backend directory, with the virtual environment active, start with a smoke check.

```sh
scratch=$(mktemp -d /tmp/snow-run.XXXXXX)
pgbin=$(pg_config --bindir)
python -B -m benchmarks.scale "$scratch/smoke" --pg-bin "$pgbin" --size 20000 --route import
```

Check that the scratch filesystem has several GiB free and that the smoke check exited zero. For all six independent runs use the same version of the application and harness.

```sh
for size in 2000000 3000000 5000000
do
    for route in import append
    do
        python -B -m benchmarks.scale "$scratch/$size-$route" \
            --pg-bin "$pgbin" --size "$size" --route "$route" || exit 1
    done
done
```

Each invocation starts a new cluster with a private Unix socket and no TCP listener. It clears inherited service configuration, creates separate migration, application and queue roles, runs migrations and checks for schema drift. The app uses a signed-in author over HTTPX ASGI with the normal lifespan and secure cookie. Independent dispatcher and batch processes execute the normal outbox and local indexing paths. No test doubles are installed in the workload. A scoped read-only transaction compares worker receipts with the chapters obtained over HTTP. On normal completion or a Python exception, the launcher stops its own processes. The cluster, private original chunks, service logs and results remain in the designated directory. Keep all of these outside source control.

## What is measured

- Each baseline has three volumes of deterministic, templated synthetic prose. The seed equals the requested size. Count exactly 2,500 Unicode code points per chapter, including punctuation and whitespace, excluding titles and line breaks. Text includes non-BMP characters, combining marks, blank lines, a sentence resembling a chapter heading, and repeated chapter subtitles.
- Import uses a BOM and CRLF, sends chunks, checks receipt progress, then publishes into an empty catalog and compares the downloaded original byte for byte. Append starts from an empty book and creates each volume, chapter and first non-empty edition through the API. Revisions may supersede unfinished jobs normally. No local indexing work is manually marked complete.
- Check baseline TXT, append one additional 2,500-code-point chapter, read back **every** edition and inspect the index for current versions, paragraph fingerprints, code points and nonblank scenes. The daily event records how many chapters were pending before the append. A positive number confirms overlap with outstanding work, not a specific race or a human writing session.
- Read all eight-chapter pages at the same pair of manuscript and memory versions. Check returned quote anchors, the distinct decision maker and executor across volumes, the middle counterexample, a disputed alias, repeated mentions versus a paused goal, and an object-state conflict. Query twenty chapter panels and status views after indexing.
- The first twenty searches rotate four rare character names or aliases and one object. Four more searches bring the character-only sample to twenty. A frequent name checks the exact count and first page. One longer phrase exercises full-text matching. A natural-language request with model authorization off must return 403. Its duration measures refusal only.
- Reverse the decision in the middle and change a later assertion to reported deception. Undo the two edits in reverse order. On every change require HTTP 409 for the previous page versions, immutable historical text, a fresh projection, and the expected cross-volume evidence or its withdrawal on the first page. Verify TXT and ZIP against the restored text including the extra chapter. Check that only local refresh jobs were issued and all are complete or superseded.

## How to read the evidence

Inspect `results.jsonl` in each directory. A successful run exits zero and ends with `finished`. The checks stop on an unexpected status or failed invariant. Retain interrupted runs separately. For each size compare both `generated.sha256` and `exported.sha256` across routes. The separate `published.sha256` includes import line endings and the BOM. Compressed ZIP hashes are not comparable across different UUIDs.

- `elapsed_s` is wall time from startup. `ingested.seconds` spans initial population including request construction and, for import, original download. `indexed` is when complete local coverage was observed, including any intervening HTTP checks and polling delay. Progress conflicts are counted and retried at 250 ms intervals for up to two minutes per status check. A stale page is never accepted.
- `measurements.requests` records counts, medians, nearest-rank P95 and maxima for client request start through the received response. It excludes the client's subsequent JSON validation. Inspect single measurements as individual timings. `lookup` retains the original twenty mixed searches. `people` covers twenty character names and aliases. `first_page` covers five version changes, `next_page` the remaining pages of the initial projection. `checks` counts returned quote occurrences, including repeats.
- `api_client_peak_bytes` is peak resident memory of the combined ASGI app and test client, including verification buffers. Worker and database processes are separate. `database_bytes` comes from PostgreSQL and excludes the private files, WAL and other cluster databases.
- The workload measures neither a browser nor a deployed network, multi-user contention, editorial quality or reading by a model. It does not establish a maximum supported length. Human-author and authorized real-book tests are separate.
