# Delivery Atlas · Final presentation script

The **15:00** slot includes **13:45** of speaking time and **1:15** for transitions. Yago opens. **Anuar presents slide 2** and continues with slide 3. Geremi leads the GPS demo from **4:50 to 7:30** and the scale test from **9:30 to 10:30**. Juanro takes over at the SQL check.

On the Mac, press the right arrow on slide 6. In step 5, watch the GPS count grow, then choose Find our event. Leave the SQL visible for Juanro. Page 4 shows the controls. Pages 5–8 contain practice questions outside the timed talk.

## 1. Follow one GPS event

Yago · 0:15

Good morning. We are Yago, Geremi, Anuar and Juanro. Today we will follow one courier position from Kafka to the map.

## 2. How Delivery Atlas started

Anuar · 0:45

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

## 6. What if a GPS update arrives twice?

Geremi · 1:45

*[4:50. Open live GPS. At Step 1, point to the courier and the starting position.]*

Yago showed us a batch of five thousand events. Let’s follow just one. We’re live on this Mac, simulating a courier’s phone in Madrid. Here, the phone sends its GPS update through our API so we can handle retries. **Let’s send the update.**

*[5:20. Point to HTTP 202 and the event ID.]*

There’s our event ID. The API returned HTTP 202 because Kafka committed the update.

Now imagine the phone loses signal just before it gets that reply. We know the update went through. The phone doesn’t. So it sends the same ID, timestamp and coordinates again. **Let’s try again.**

*[6:00. Point to HTTP 200 and zero new events. At 7:00 open the fleet. At 7:12 choose Find our event.]*

HTTP 200. How many new events? Zero. The API recognised the retry. If the courier stays in the same place, the next reading can have the same coordinates and a new ID. Here we sent exactly the same event twice. **Let’s look at the map.**

## 7. Demo · The same position appears on the map

Geremi · 0:55

*[6:35. Show the two points and the UTC time.]*

The blue dot marks the starting position. The green marker shows the latest position ClickHouse returned. The courier ID stays the same. Look at the coordinates under “After” and the time of the update. Both match what the phone sent.

The marker tells us where the courier is now. But one marker could hide two copies of the event. How many times did ClickHouse actually store it? **Over to you, Juanro.**

*[7:30. Show the SQL result. The next click returns to slide 7, which shows a separate rehearsal with different IDs.]*

Juanro · 0:50

*[After Geremi finishes at the map, show the printed SQL result or use the recorded count on the slide.]*

The terminal checked the GPS history for the event ID Geremi just sent. A physical row count of one tells us how many copies ClickHouse stored. The distinct ID count of one confirms it was the same update. In the rehearsal, those were the results even after we retried the same request. The map can then read the newest position for that courier.

## 8. The map reads prepared courier state

Juanro · 1:10

The GPS history keeps each received sample. Under MergeTree, inserts create parts, and ClickHouse can combine them in the background. An incremental materialized view maintains a state for the newest sample per courier. The dashboard reads that prepared result through the API. In our demo, the retry was recognised by the API. If the consumer later replays an insert after a lost acknowledgement, the history can contain physical copies. ReplacingMergeTree and the read query's FINAL are tools for handling those copies.

## 9. Two routes to Kafka for 200 million events

Geremi · 1:00

*[9:30. Optional live run. Press B on the Mac for 50,000 new events.]*

Here’s a live sample of fifty thousand events. Our API handled the phone’s retries. Under heavy load, it became a bottleneck, so we split the traffic.

*[9:45. Point to the two routes. Press → before comparing the two earlier PC runs.]*

The API checks order updates. Our simulators send GPS and clicks straight to Kafka in batches of five thousand. **Back to the PC tests.** At fifteen minutes, version one led by over thirty-five million events. It stopped early.

*[10:05. Point to the two elapsed times and the duplicate count.]*

Version two finished. Eight million orders generated two hundred million events, all visible in 49 minutes and 20 seconds. By 55 minutes and 52 seconds, we’d checked every ID. **Zero duplicates.**

**Anuar will now compare** the two databases.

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


---

## Step 5 controls for the operator

At about 7:00, press Next from the two-point map. Watch the GPS count rise in batches of 5,000. The fleet shares the same session as the phone. Each dot represents a courier.

![Rehearsal of the fleet](Fleet.png)

At about 7:12, press Find our event or the right arrow. Match the gold ID with the phone receipt. Leave the count on screen for Juanro at 7:30. Press Slide 7 only after his explanation.

![Rehearsal of the lookup](Lookup.png)

Optional line for Geremi while the count rises. “Thousands of GPS updates are coming in. Can we still find the one we sent twice?”

These screenshots show one rehearsal. If the connection fails, describe the earlier rehearsal on slide 7.

## Questions for practice outside the timed presentation

### Yago · Batch size and throughput

**What exactly is a batch?**

*Distinguish a customer order from a transport unit.*

A batch carries many events together. On the Atlas API path, one request can carry 5,000 events in one Kafka record. Each event keeps its own ID and becomes a separate row in ClickHouse.

**Why did you choose 5,000 events?**

*Explain which sizes you actually measured.*

In our short disk tests with 80,000 events and two HTTP workers, batches of 5,000 beat 10,000 and 20,000. Reusing the encoded JSON raised throughput from 23,227 to 27,935 events per second at that size, about 20%. Other hardware could favour another size.

**Would a bigger batch always be faster?**

*Explain the cost of waiting and retrying.*

A bigger batch spreads request overhead across more events. It also takes longer to fill, uses more memory and makes each retry larger. For a phone update, waiting to fill a batch could make the map feel slow.

**Are two requests in flight the same as two Kafka writers?**

*Keep the experiments separate.*

Two HTTP requests can overlap while one transactional writer commits them in order. That was our batch experiment. The later PC test used two independent order writers. The number of in-flight requests alone tells us very little about Kafka partitioning.

**Why do slides 4 and 9 use different event totals?**

*Explain the arithmetic without mixing tests.*

Twenty million divided by 5,000 gives 4,000 batches. That example also matches a previous Mac run. Anuar’s PC completed a separate 200 million event run with 40,000 batches. The whole class demo lasts 15 minutes. The PC run took longer.

Evidence to review. Batch experiments in ingestion-speed-2026-12-13.json and the hourly GPS benchmark.

### Anuar · Architecture and test design

**Which data came from real customers?**

*Separate public source material from the simulation.*

Glovo supplied a real product catalogue. We generated the connected order histories, clicks and Madrid GPS positions. That gives us known IDs and expected event counts. The map shows synthetic couriers.

**What did Kafka replace?**

*Describe each component’s job.*

SQLite originally held pending events in a local outbox. Kafka took over the event queue. A producer can commit a batch while the consumer works through earlier records. ClickHouse still stores the history and serves the analytical queries.

**What does HTTP 202 prove?**

*Separate acknowledgement from visibility.*

In this API, a 202 means the Kafka transaction committed. The consumer still has to read and insert the data. We check ClickHouse separately to see when the event becomes queryable. The map can update a little later.

**What if ClickHouse goes offline?**

*Explain the backlog and the system’s limits.*

Kafka can hold committed events while the consumer waits. After recovery the consumer resumes from its saved offset. We monitor pending events and bound the queue. A prolonged outage can exhaust storage or make the API reject new work.

**Was the PostgreSQL comparison fair?**

*State the controls and the scope.*

We used the same million GPS rows for 150 couriers on the same Mac. Each engine had two CPUs and 1 GiB of memory. We checked every answer. The slides show warm reads with two readers and the median of three client p95 values. Maintaining the prepared state costs extra work.

Evidence to review. Atlas publisher and receipt logic, plus both one-million-row GPS benchmarks in Fuentes/benchmarks/gps.

### Geremi · The GPS search and the scale test

**Why does this GPS event go through the API?**

*Explain who produces each kind of event.*

The simulated phone needs a reply if it loses its connection and retries. The API checks the ID and payload. The classroom fleet generator runs inside Atlas. In the 200 million event test, trusted GPS and click producers sent batches directly to Kafka. Order changes still used the API.

**Where are all 50,002 GPS rows on the map?**

*Explain what the moving points represent.*

We keep the first two positions from our courier. Then 500 other couriers send ten readings each per batch. Ten batches add 50,000 rows. The counter covers the full session. A dot represents a courier and the trail shows up to ten recent positions. The search uses the full event ID within this run.

**Did you process 200 million orders in 15 minutes?**

*State the unit and the actual time.*

Eight million simulated orders produced 200 million events. Each order generated five status changes, five clicks and fifteen GPS updates. At minute 15, V2 had 88,415,000 visible events. All were visible at 49:20. The exact ID count finished at 55:52 from the same start.

**Why present V2 when V1 was faster?**

*Distinguish speed at a checkpoint from completion.*

V1 showed 123,905,000 events at minute 15, a lead of 35,490,000. It stopped before the full audit. V2 completed the run with 200 million physical rows and 200 million distinct IDs. We chose the result we could verify end to end.

**How close to real time was the PC run?**

*Separate individual delay from total duration.*

We sampled 40 visibility probes per stream. The measured p95 from submission to visibility was about 645 ms for orders, 530 ms for clicks and 1,074 ms for GPS. Those are sampled delays during V2. The 49:20 figure covers the entire load.

Evidence to review. GPS-Clase.json, PC-15-min.csv and the PC run’s resultado.json and exact.json in Fuentes/benchmarks.

### Juanro · Duplicates and database choice

**Why do we need both counts?**

*Explain what a duplicate would look like.*

For this event, count() tells us how many physical copies are visible. Two copies of the same event would give two rows and one distinct ID. We got one and one. The query also checks the courier, time and coordinates against the phone update.

**Does zero duplicates guarantee exactly-once delivery?**

*Explain a failure between the insert and the offset commit.*

The API recognised this identical retry. If a consumer crashes after inserting a batch but before saving its Kafka offset, it may read that batch again. The exact count describes the run we measured. We still need a replay strategy.

**Why leave FINAL out of the audit?**

*Explain what a read can hide.*

ReplacingMergeTree can combine versions with the same sorting key during merges. FINAL applies that logic when reading. We count the physical rows present at query time without FINAL. The PC audit grouped IDs across all three event tables. A later count alone cannot reconstruct every earlier insert.

**How does the dashboard get the latest position?**

*Explain the difference between state and history.*

A materialized view updates an aggregate state per courier. We choose the newest event time and use the ID to break ties. The dashboard reads that prepared state. In step 5 we deliberately query the session history so we can draw recent trails and check a specific ID.

**Why choose ClickHouse if PostgreSQL won?**

*Compare the two questions fairly.*

For the latest GPS reading, PostgreSQL took 2.08 ms against 384.17 ms for a ClickHouse history scan. Prepared reads took 0.66 and 4.41 ms respectively. Grouping by hour and courier took 51.57 ms in ClickHouse and 337.80 ms in PostgreSQL. That historical analysis is our main workload.

Evidence to review. The session lookup in GPS-Clase.json, the PC exact count and the two GPS comparison files.
