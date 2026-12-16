# Delivery Atlas · 16 December 2026

[Team PDF](../presentaciones/final-2026-12-16/Delivery-Atlas-15-min.pdf) · [Script, controls and 20 questions](../presentaciones/final-2026-12-16/Fuentes/presentaciones/final/SCRIPT-EN.md) · [Mobile rehearsal](https://delivery-atlas-demo.vercel.app/ensayo)

The PDF contains 12 slides, the script on pages 13–15, controls on page 16 and questions on pages 17–20. Anuar speaks on slide 2 despite the original footer. Geremi presents slide 9.

| Clock | Slides | Speaker | Subject |
|---|---:|---|---|
| 0:00–0:15 | 1 | Yago | Introduce the event we will follow |
| 0:15–1:00 | 2 | Anuar | Public data, the mixed workload and the SQLite outbox |
| 1:00–2:15 | 3 | Anuar | The Kafka, ClickHouse and dashboard checkpoints |
| 2:15–4:50 | 4–5 | Yago | Batches of 5,000, two requests in flight and measured throughput |
| 4:50–6:35 | 6 | Geremi | Live trace, send a GPS update and retry the same payload |
| 6:35–7:30 | 7 | Geremi | Show the same courier, new point and event time on the map |
| 7:30–8:20 | 7 | Juanro | Explain the exact ClickHouse count after the live demo |
| 8:20–9:30 | 8 | Juanro | MergeTree history and prepared courier state |
| 9:30–10:30 | 9 | Geremi | Two Kafka routes, the 15-minute checkpoint and the audited PC result |
| 10:30–11:25 | 10 | Anuar | Same-data database comparison |
| 11:25–12:30 | 11 | Juanro | PostgreSQL for latest-position reads |
| 12:30–13:45 | 12 | Yago | ClickHouse for historical aggregation, then closing |
| 13:45–15:00 | — | Team | Margin for transitions throughout the talk |

## Rehearsal and live presentation

1. Start Docker with Compose and allow at least 2 GiB free disk space for the demonstrations after the images are built. Open **Abrir Atlas.command** on the Mac or run `./scripts/start_presentation.sh`. The first build needs internet access to obtain images and dependencies. Keep this stack running for the talk. No tunnel is needed.
2. Open [the local presentation](http://127.0.0.1:18416/plan-b.html). If the existing presentation app already owns this port, use that app or start an isolated rehearsal with `ATLAS_HTTP_PORT=18418 ./scripts/start_presentation.sh` and use the printed URL. The public slides advance without contacting the Mac.
3. At 4:50 press → on slide 6. Check the starting position. At 5:20 send one update. Read the actual Kafka receipt. At 6:00 repeat the same event, expecting HTTP 200 and zero new events. At 6:35 display the two points and UTC time.
4. At 7:00 advance to the fleet. Up to ten batches of 5,000 synthetic GPS positions enter through the local Atlas store. ClickHouse supplies the counts and the 501 couriers. At 7:12 choose **Find our event**. The query checks the full event ID within this run. The two initial positions bring the final count to 50,002. Leave the SQL for Juanro at 7:30. Slide 7 shows a different rehearsal, so its IDs differ. Close the SQL panel and advance.
5. At 9:30 the PC results are ready to explain. Only if on time, press **B** for a separate, bounded 50,000-event hybrid run. At 9:45 press → to return to the measured PC results. If skipping the sample, start with “The fleet you just saw used the API to handle retries. Under heavy load, it became a bottleneck, so we split the traffic.” In both cases hand off to Anuar at 10:30.
6. If the local stack is unavailable, use [the slides](https://delivery-atlas-demo.vercel.app/presentacion) or the PDF. Identify the example as a previous run. Stop the new stack after the talk with `./scripts/start_presentation.sh stop` using the same port setting. Volumes are preserved.

## Evidence

- [Two GPS sessions](../presentaciones/final-2026-12-16/Fuentes/benchmarks/GPS-Clase.json) show the same target once per run. A single lookup establishes only the target's multiplicity.
- [Same PC at 900 seconds](../presentaciones/final-2026-12-16/Fuentes/benchmarks/PC-15-min.csv) shows V1 at 123,905,000 and V2 at 88,415,000. V1 led by 35,490,000 but stopped before its final audit.
- [V2 delivery report](../presentaciones/final-2026-12-16/Fuentes/benchmarks/200M-PC-v2/resultado.json) covers 8 million simulated orders × 25 events. Two writers sent 40 million status changes via the API. Internal producers sent 40 million clicks and 120 million GPS positions directly to Kafka. The 40,000 batches each held 5,000 events. The last acknowledgement came at 2,955.15 s. ClickHouse showed all rows at 2,959.69 s. The difference is the remaining visibility delay after the last submission, not the latency of each event.
- [Exact audit](../presentaciones/final-2026-12-16/Fuentes/benchmarks/200M-PC-v2/exact.json) finished 3,352.19 s from the start. All 200 million IDs were distinct across the three histories. This is a measurement of one run, not a universal exactly-once guarantee.
- [Matched database tests](../benchmarks/gps/CROSS-DATABASE.md) use the same million positions. PostgreSQL won latest-position reads from history. ClickHouse won hourly grouping over the full history.

## Small Docker hosts

The presentation overlay limits the size of ClickHouse diagnostic files and stops collecting the high-volume internal traces and periodic metrics. The query log and warning and error files remain available. Existing tables and event history stay on the same volumes. The standard deployment and the original PC benchmark use their own configuration. Allow at least 2 GiB of free space inside Docker before starting the fleet.

On an existing Mac installation, the old system.metric_log parts may still merge after collection is turned off. On our 2 GiB host, merges of this 1,435-column table repeatedly failed with code 241. We limited merges on that historical diagnostics table alone to 128–256 KiB and retained all 87,220 entries. This migration is unnecessary on a new stack. Keep the ingestion tables on the standard merge settings.
