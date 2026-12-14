# Delivery Atlas · Final presentation script

The slot is **15:00**. Yago opens for 15 seconds and Geremi explains how the project started from **0:15 to 1:00**. Geremi runs the live demo from **4:50 to 7:30**. Juanro takes over after the map to explain the ClickHouse result. We keep **1:15** for transitions or delays. Before the talk, run the trace script and leave it waiting at its Enter prompt with the initial courier visible on the map.

## 1. Follow one GPS event

Yago · 0:15

Good morning. We are Yago, Geremi, Anuar and Juanro. Today we will follow one courier position from Kafka to the map.

## 2. How Delivery Atlas started

Geremi · 0:45

We started with public delivery data. Glovo gave us a real product catalogue. To show a full delivery journey in Madrid, we also needed linked clicks, orders and courier positions. We built a simulator for that journey and kept public data for separate analyses. ClickHouse stored the history and answered our SQL queries. A local SQLite outbox held the initial live events. We moved that queue to Kafka so ingestion and publication could run independently.

## 3. Where the GPS event goes

Anuar · 1:15

Here is the route we will demo. The API validates the position and checks its event ID. The Kafka broker runs in KRaft mode. The service commits the batch on the Atlas topic, then returns HTTP 202. That is our acknowledgement point.

A consumer reads committed records, inserts the GPS rows into ClickHouse and saves its offset after the insert succeeds. The row can then be read by SQL. The map polls a prepared latest-position view. In the demo we will match the exact event ID in the history and the same courier, timestamp and coordinates on the map.

## 4. A batch groups 5,000 events

Yago · 1:35

A batch groups many events in one request. Imagine the first five thousand events together. Atlas still validates each of them. It encodes the new events as JSON lines in one Kafka record and commits one transaction. Each event keeps its own ID and becomes its own row in ClickHouse.

The next request can go out while the first one waits for an acknowledgement. These are two HTTP requests in flight. We still have one ordered Kafka partition and one transactional writer, and the record key tracks the total number of accepted events.

At five thousand events per batch, twenty million events take four thousand batches. In the demo Geremi will follow one GPS update. The batch lets us use the same path for many events.

## 5. We measured which batch size worked best

Yago · 1:00

We tested different request sizes with two HTTP workers and storage on disk. In matched tests with eighty thousand events, reusing the encoded JSON lifted the rate for five thousand events per batch from 23,227 to 27,935 events per second. That's about a twenty percent gain. Requests of ten thousand and twenty thousand were slower in these short disk tests. The main cost we measured was in the API admission step. ClickHouse kept publishing. We chose five thousand events and two requests in flight for the next full run.

*[Evidence.]* [Batch sizes, throughput and profile](../../benchmarks/kafka/ingestion-speed-2026-12-13.json)

## 6. Demo · Kafka accepts the GPS update

Geremi · 1:45

*[Before this slide. Run `python3 scripts/trace_gps_event.py` from the checkout with Atlas and ClickHouse running locally. On Windows use `python`. The script starts and freezes a fresh one-courier simulation. Leave it at the Enter prompt and open the map URL it prints.]*

Here is a simulated courier on the Madrid map. Look at the courier ID and its initial coordinates. I will send one update for this same courier. *[Press Enter in the terminal. Point to the event ID and new coordinates, then the HTTP 202 receipt.]* This acknowledgement follows the Kafka transaction. We also sent the exact same request again. HTTP 200 confirms that Atlas recognised the same event, so the retry admitted zero additional events.

## 7. Demo · The same position appears on the map

Geremi · 0:55

*[Switch back to the same courier on the map. Show the latitude, longitude and event time.]*

Look at the same courier we selected before sending the event. The latitude and longitude now match the new coordinates from the terminal. The event time matches the update too. The map now shows the position we sent. Juanro will explain how we checked the event in ClickHouse.

*[If a step stalls. Show the illustrated path and explain what the prepared commands check. Keep to the demo time.]*

Juanro · 0:50

*[After Geremi finishes at the map, show the printed SQL result or use the recorded count on the slide.]*

The terminal checked the GPS history for the event ID Geremi just sent. A physical row count of one tells us how many copies ClickHouse stored. The distinct ID count of one confirms it was the same update. In the rehearsal, those were the results even after we retried the same request. The map can then read the newest position for that courier.

## 8. The map reads prepared courier state

Juanro · 1:10

The GPS history keeps each received sample. Under MergeTree, inserts create parts, and ClickHouse can combine them in the background. An incremental materialized view maintains a state for the newest sample per courier. The dashboard reads that prepared result through the API. In our demo, the retry was recognised by the API. If the consumer later replays an insert after a lost acknowledgement, the history can contain physical copies. ReplacingMergeTree and the read query's FINAL are tools for handling those copies.

## 9. What the 20-million-event run proved

Anuar · 1:00

The Windows load test used synthetic app events. ClickHouse could already see 19.955 million while more batches were still arriving. It finished with twenty million physical rows, twenty million distinct IDs and zero pending events in 79 minutes and 41 seconds.

The fifteen-minute target needs about 22,222 events per second from producer to verified SQL count. The optimized local disk test reached 28,232 over 240,000 events. That clears the target rate over a short run. We still need a timed run of all twenty million with the optimized settings.

*[Evidence.]* [Full run](../../benchmarks/kafka/live-20m-2026-12-13.json) · [Speed trials](../../benchmarks/kafka/ingestion-speed-2026-12-13.json)

## 10. PostgreSQL and ClickHouse on the same data

Anuar · 0:55

We ran both engines on the same Mac, with the same million GPS positions for 150 couriers. Each engine had two CPUs and one gibibyte of memory. We checked the answers in every timed request. The next results show the median client p95 across three repetitions, with two readers. The first query asks for the latest position. The second counts every position by hour and courier.

## 11. PostgreSQL found the latest position faster

Juanro · 1:05

PostgreSQL made one B-tree lookup per courier and returned the latest positions in 2.08 milliseconds at p95. ClickHouse grouped the GPS history and took 384.17 milliseconds. With a prepared snapshot, PostgreSQL reached 0.66 milliseconds and ClickHouse reached 4.41. PostgreSQL won both ways of asking for the latest position. This explains why a read pattern like the live map can favour a database with an index designed for that lookup.

*[Evidence.]* [Latest-position benchmark](../../benchmarks/gps/clickhouse-vs-postgresql-1m-2026-12-13.json)

## 12. ClickHouse fits the historical workload

Yago · 1:15

The second query counted all GPS positions by hour and courier. Both engines processed the full history. ClickHouse reached 51.57 milliseconds at p95, and PostgreSQL reached 337.80. We chose ClickHouse because Delivery Atlas repeatedly groups and counts event history. The map uses prepared courier state. The benchmark covers warm reads, and the work of maintaining that state during ingestion is a separate measurement.

The event you saw is one example of how we keep the whole history for analysis while serving one current position on the map. Thank you.

*[Evidence.]* [Hourly-count benchmark](../../benchmarks/gps/clickhouse-vs-postgresql-hourly-1m-2026-12-13.json)
