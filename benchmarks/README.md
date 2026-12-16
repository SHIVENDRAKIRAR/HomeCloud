# Local transfer measurements

Run `python -m benchmarks.run` from the repository root using the project environment. Allow at least 300 MiB of free space on the temporary drive. The script starts its own Uvicorn server on an ephemeral loopback port and uses a temporary SQLite database, synthetic account and disposable files. It requires no running HomeCloud instance.

## Recorded run

Windows, Python 3.13.17, FastAPI 0.136.3, Uvicorn 0.49.0. One client and one server thread in the same Python process communicate over HTTP on 127.0.0.1. Each request opens a new connection. The test uses the application SQLite settings and 4 MiB chunks without clearing filesystem caches. These rates include local disk and application work. They do not predict Wi-Fi, HTTPS or Tailscale performance.

Five distinct 16 MiB files were uploaded sequentially and downloaded immediately. Upload timing covers creation, chunk acknowledgements, SHA-256 hashing and completion. Download timing ends after receiving the body, before the client verifies its hash. Login and payload generation are outside the timed intervals.

| MiB/s | 1 | 2 | 3 | 4 | 5 | Median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Upload | 76.35 | 72.85 | 72.88 | 70.93 | 74.47 | **72.88** |
| Download | 161.70 | 175.37 | 149.29 | 168.96 | 152.08 | **161.70** |

## Recovery and resource use

- **Restart** — After the first 4 MiB of a 12 MiB file, the server shut down cleanly. A new Uvicorn instance in the same process read the committed offset from SQLite. The client sent the remaining 8 MiB and verified the downloaded SHA-256. This exercises a graceful restart, not power loss.
- **Deduplication** — Four identical 8 MiB files in one account produced four download IDs and 8 MiB of additional blob data. That saves 24 MiB (75%) for this duplicate-only batch. The calculation sums file lengths and excludes metadata, filesystem overhead and temporary copies.
- **Concurrency** — Four client threads uploaded different 5 MiB files under the same filename. All four downloads matched their source SHA-256 hashes. This is a correctness check, not a concurrency limit.
- **Memory** — For separate 8 and 32 MiB uploads, peak traced allocations were 8.90 and 9.33 MiB respectively. Python's `tracemalloc` ran only during these uploads and covered both client and server, excluding the preallocated payloads. These are single observations, not total process memory or a memory bound.
