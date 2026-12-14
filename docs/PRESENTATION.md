# Delivery Atlas final presentation

The 15-minute presentation follows one simulated GPS update from Kafka to ClickHouse and onto the map. The opening explains the project's origins in one minute. Yago presents batches and the team closes with the measured PostgreSQL comparison.

[Team PDF with slides 1–12 and script on pages 13–15](../presentaciones/final-2026-12-13/Delivery-Atlas-Presentation.pdf) · [Open the interactive slides](../presentaciones/final-2026-12-13/Delivery-Atlas.html) · [English script](../presentaciones/final-2026-12-13/SCRIPT-EN.md) · [Live demo guide](DEMO-GUIDE.md)

Use the PDF that opens with “Follow one GPS event from Kafka to the map”. Older 14-slide attachments have a different speaking order. Open the self-contained HTML in a browser. Use arrows to advance, **N** for notes, **O** for the slide index and **F** for fullscreen.

| Clock | Slides | Speaker | Subject |
|---|---:|---|---|
| 0:00–0:15 | 1 | Yago | Introduce the event we will follow |
| 0:15–1:00 | 2 | Geremi | Public data, the mixed workload and the SQLite outbox |
| 1:00–2:15 | 3 | Anuar | The Kafka, ClickHouse and dashboard checkpoints |
| 2:15–4:50 | 4–5 | Yago | Batches of 5,000, two requests in flight and measured throughput |
| 4:50–6:35 | 6 | Geremi | Live trace, send a GPS update and retry the same payload |
| 6:35–7:30 | 7 | Geremi | Show the same courier, new point and event time on the map |
| 7:30–8:20 | 7 | Juanro | Explain the exact ClickHouse count after the live demo |
| 8:20–9:30 | 8 | Juanro | MergeTree history and prepared courier state |
| 9:30–10:30 | 9 | Anuar | The verified 20-million-event run and the 15-minute target |
| 10:30–11:25 | 10 | Anuar | Same-data database comparison |
| 11:25–12:30 | 11 | Juanro | PostgreSQL for latest-position reads |
| 12:30–13:45 | 12 | Yago | ClickHouse for historical aggregation, then closing |
| 13:45–15:00 | — | Team | Margin for transitions throughout the talk |

## Evidence

- [Trace command and rehearsal](DEMO-GUIDE.md#trace-one-gps-update) follow one event ID through Kafka and ClickHouse, then match the coordinates and UTC timestamp on the dashboard for the same courier.
- The [full run](../benchmarks/kafka/live-20m-2026-12-13.json) reached 20 million synthetic app events in 79:41 with 20 million distinct IDs and zero pending. The Windows report kept a failed receipt check after retries. Its HTTP counts include 19,980,000 newly accepted events and 20,000 already seen. The SQL count verifies the stored IDs. The [optimized local disk run](../benchmarks/kafka/ingestion-speed-2026-12-13.json) reached 28,232 events/s over 240,000 events. The full 15-minute target requires about 22,222 events/s and a separate timed verification.
- The [head-to-head GPS tests](../benchmarks/gps/CROSS-DATABASE.md) used the same million positions. With two readers, PostgreSQL served the latest-position query faster, and ClickHouse served the count by hour and courier faster. The tests measured reads.
