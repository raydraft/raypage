# Capacity and deployment scope for 0.2

Raypage 0.2 targets personal archives and small, trusted teams on one application process with one background worker and PostgreSQL. Start with up to five simultaneously active people and evaluate your own archive before widening access. The measured profile below covers up to 5,000 documents per workspace; it is a reproducible test envelope, not a document quota or a service-level guarantee.

## Measured HTTP workload, 2026-12-08

Host: Apple silicon Mac17,2, 10 logical CPUs, 16 GiB RAM, macOS; native Python 3.14.10/Uvicorn process and PostgreSQL 19 in Docker Desktop on the same host. Other local services remained running. Use these measurements for comparisons on this host, not as hardware-independent response times.

Each fictional document has three one-page PDF versions and five text chunks per version, each with a matching fictional embedding. Every returned document must report a ready index; the test does not call an embedding provider. The larger fixture therefore has 15,000 files/versions and 75,000 chunks. Authenticated users share one workspace and repeatedly list it, download and hash-check an original, move their own selected document to trash and restore it. Ten rounds per user, without think time, exercise concurrent reads and writes. The final document count must match the initial count. No original documents, provider calls or external mail are involved.

Times below are client-observed seconds, nearest-rank p95, including JSON decoding/status assertions and file hashing. There were no failed requests and all final counts matched. These are short bursts, not a long-duration soak test; small sample counts have limited statistical precision.

| Documents | Users | Requests per operation | List p95 | File p95 | Trash p95 | Restore p95 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1 | 10 | 0.039 | 0.016 | 0.017 | 0.018 |
| 1,000 | 5 | 50 | 0.067 | 0.040 | 0.030 | 0.028 |
| 1,000 | 10 | 100 | 0.123 | 0.063 | 0.078 | 0.082 |
| 5,000 | 1 | 10 | 0.138 | 0.018 | 0.018 | 0.016 |
| 5,000 | 5 | 50 | 0.249 | 0.042 | 0.043 | 0.035 |
| 5,000 | 10 | 100 | 0.538 | 0.218 | 0.124 | 0.173 |

The initial implementation made extra database queries for each document. At 5,000 documents and ten users, list p95 was 7.033 seconds (50 requests). Batching embedding-status and capture checks reduced it to 0.453 seconds on the same missing-vector fixture (100 requests). The final, fully indexed fixture above reached 0.538 seconds (100 requests). Sample counts, vector completeness and background load differ; these observations are not a controlled statistical estimate. Workspace scoping, per-user capture state and stale-embedding handling remain regression-tested.

Reproduce against a **disposable** PostgreSQL database named `raypage_test`, using the project development environment:

```sh
export RAYPAGE_TEST_DATABASE_URL=postgresql://postgres:YOUR_TEST_PASSWORD@localhost:55439/raypage_test
uv run --frozen python scripts/benchmark_archive.py --documents 1000 5000 --users 1 5 10 --rounds 10 --output .work/capacity-new.json
```

The script creates and removes isolated schemas and temporary files, including its temporary server log; startup failures do not retain that log. Use a fresh output filename. Avoid other tests using the same PostgreSQL instance during measurements: application advisory locks are shared across schemas.

## Limits and checks before expanding use

- Uploads are limited to 25 MiB and 100 pages per file. At most four HTTP file transfers are parsed concurrently; further transfers can return 429.
- There is one processing worker. Each account can have up to 30 queued/running jobs; inbox jobs have a separate ten-job allowance within that limit. OCR-heavy imports therefore queue rather than becoming parallel processing capacity.
- The benchmark measures HTTP metadata/file access, not browser rendering, OCR throughput, answer quality, inference latency or disk pressure from large PDFs. See the [synthetic OCR report](OCR_BENCHMARK_2026-12-07.md) and [local OCR sample report](OCR_BENCHMARK_REAL_2026-12-07.md) for their narrower OCR evidence.
- Listing still returns the complete workspace. Archives beyond the measured size need their own latency and browser-memory checks; pagination is not part of this release.
- Start with a low-volume import, observe CPU/RAM, free disk space and queue completion, then test with representative users and documents. Provider latency/cost and SMTP delivery depend on the configured services.
- Use password authentication and workspace membership for this small-team deployment. SMTP recovery is optional; MFA and SSO are not included. Internet access requires the documented TLS/proxy configuration and external rate limits. See [security](../SECURITY.md).
- A successful backup checksum is only one part of recovery. Rehearse a restore, check original-file access and monitor backup status as described in [operations](OPERATIONS.md).
