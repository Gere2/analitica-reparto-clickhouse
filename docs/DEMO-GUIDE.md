# Rehearsal and live demo guide

Use the [December presentation](../presentaciones/final-2026-12-13/Delivery-Atlas.html) and its [English script](../presentaciones/final-2026-12-13/SCRIPT-EN.md). [PRESENTATION.md](PRESENTATION.md) has the four-speaker allocation and 15-minute timing.

Install first with [ATLAS-INSTALL.md](ATLAS-INSTALL.md). Anuar's computer is the **host**: ClickHouse, API, queue, simulation and authenticated gateway run there. Vercel hosts the shared frontend and authenticated proxy. The Classroom extension adds one bounded checkout route; all other shared operations remain read-only. See [CLASSROOM-ACTIVATION.md](CLASSROOM-ACTIVATION.md) for its host setup. Rebuilding Vercel cannot add routes to an old API or gateway.

## Presentation route

The [rehearsal clock](PRESENTATION.md) puts Geremi at **0:15–1:00** for the project's origins and **4:50–7:30** for the continuous live demo on slides 6–7. Juanro explains the exact ClickHouse count after Geremi shows the map. The measured PostgreSQL comparison closes the talk. There is **1:15** of margin for transitions.

The scale result on slide 9 comes from the earlier synthetic app-event run, which reached 20 million distinct IDs in 79:41. The stage demonstration traces a single GPS update. The [full benchmark command](KAFKA.md#measuring-20-million-events-in-15-minutes) is available for a separate timed run.

## One day before: update the host without losing its runs

Use the **existing checkout and Compose project serving the demo**. Another clone/project can select new empty volumes. Do not remove volumes or recreate the manually started second API with a different queue path.

1. Pause every watchdog before stopping runs. In Git Bash, from that checkout:

   ```bash
   mkdir -p data/runs
   touch data/runs/WATCHDOG-PAUSE
   ```

   Stop the watchdog process too if you are updating its script. A manual pause stops automation; it does not stop an already running simulation.
2. Stop each simulation from its own dashboard: ports **8001 and 18001** if both are active. Keep Docker, ClickHouse and the publisher alive. Record each `run_id` from `/api/simulation`, and wait for **pending: 0 on both `/api/status` endpoints**. If a queue fails to drain, investigate; do not restart/rebuild yet.
3. Export each stopped run with `python3 scripts/export_run.py RUN_UUID`. Use `python` on Windows. Each completed archive is verified for gzip CRC, CSV record count, run identity and source counts; new archives also contain SHA-256. Failed staging folders remain separate and do not count as saved runs. Never treat a folder name as evidence of success.
4. Check local changes and update main:

   ```bash
   git status --short
   git fetch origin main
   git switch main
   git merge --ff-only origin/main
   git rev-parse HEAD
   ```

   If the checkout has local changes or cannot fast-forward, preserve them and resolve the issue. Do not use `reset --hard` or delete data to make the command work.
5. Rebuild the existing Atlas stack, preserving its named volumes:

   ```bash
   docker compose -f compose.yaml --profile atlas --profile ai up -d --build --wait
   ```

   This does not update a manually created second API container. Leave it stopped during rehearsal; update its image and existing queue-volume mapping separately before resuming long-run generation.
6. Rebuild the authenticated gateway if sharing is used:

   ```bash
   docker compose -f compose.yaml -f compose.share.yaml --profile atlas up -d --build --no-deps share-gateway
   ```

   Wait for its health check. Preserve the existing token files; never print or email their values. If the Quick Tunnel is running, rebuilding the gateway alone need not replace its address. If the tunnel was stopped/recreated, start it, take its **current** HTTPS address from its logs and follow [SHARING-VERCEL.md](SHARING-VERCEL.md) to validate and publish that origin. A Vercel deployment being READY alone does not prove the host connection works.
7. Check all three pages on the host: `/`, `/analytics.html`, `/delivery.html`. Check `/api/status`, `/api/journey`, `/api/performance`, and the read-only shared equivalents. A 404 means old API/gateway code; a 503 on the public site can mean the tunnel or host is unavailable. The public proxy rejects control writes; the Classroom extension permits only its bounded order checkout. [The dated host record](HOST-STATUS-2026-11-15.md) records the local update and the later validated public reconnection.
8. Confirm Criteo and Glovo are loaded. OTTO, REES46 and Ele.me are not required on Anuar's host. Missing datasets must remain labelled missing; do not download large files during the talk.
9. Rehearse all twelve slides with a clock, on the host and actual projector/browser if available. Keep the original recorded captures as fallback and label them as recorded.

The `WATCHDOG-PAUSE` flag stays present during rehearsal and benchmarks. A `.reserve-pending` marker means the reserve-triggered stop/export is incomplete and will be retried; keep Docker and the APIs available. Only clear maintenance flags after checking stopped runs, archive integrity, free disk and which generators should resume. A stale `.export-lock` is never removed automatically: confirm no exporter is running before removing that lock directory alone. Failed `.partial-*` directories are excluded from run reports.

## 30 minutes before

1. Start Docker and the local Atlas stack with Kafka and ClickHouse. Keep other producers and the watchdog paused and wait for pending events to drain.
2. Open the offline presentation and a terminal on the Atlas host. The trace script uses the local ClickHouse connection settings already used by the benchmark.
3. Rehearse the trace below. For the talk, prepare a fresh one-courier run and leave the script waiting at its Enter prompt.

## Trace one GPS update

Run from the checkout on the demo host. On Windows use `python`.

```bash
python3 scripts/trace_gps_event.py
```

1. The script starts a fresh one-courier run, waits for a position and pauses the simulator so the baseline stays visible. Open the map URL it prints. Keep the full URL. It opens the dashboard with `tour=off` and uses `trace` to identify the paused one-courier run. The new simulation becomes the run shown on that dashboard.
2. On slide 6, Geremi points out the courier and its initial position, then presses Enter in the terminal. The script sends one synthetic GPS update to `/api/operations` and retries with the same event ID and content. Show HTTP 202 after Kafka commits and HTTP 200 on the retry.
3. On slide 7, Geremi switches back to the map and points to the same courier, coordinates and UTC event time, including the date and milliseconds. Both screens use UTC. The dashboard refreshes automatically. If the demo stalls, Geremi uses the recorded coordinate pair on slide 7.
4. At **7:30**, after Geremi shows the map, Juanro explains the exact ClickHouse count. The rehearsal returned one physical row and one distinct ID for the GPS event.

The trace checks the run, city, courier, UTC timestamp and coordinates returned by the operations API. The SQL query verifies one physical row for that event ID and matches the stored time and position. The local trace checks the publication counter every 250 ms between ordinary two-second refreshes. When the publisher commits, the paused one-courier view refreshes even if its cached answer has time left. Other views keep their normal polling schedule. Avoid running a bulk load during the demo.

The isolated rehearsal used courier `08e7467c` and event `640ac6c9`. The map moved from **40.408387, −3.708129** to **40.411387, −3.705129**. The identical retry returned 200. The SQL result contained one physical row and one distinct ID, and the dashboard showed the same new coordinates.

## Slides 10–12 — Database comparison

Use the [recorded head-to-head tests](../benchmarks/gps/CROSS-DATABASE.md). The tests used the same one million GPS positions, and each engine had two CPUs and 1 GiB of RAM on the same Mac. PostgreSQL used a B-tree for latest positions. Both engines processed the history for the count grouped by hour and courier. The charts report client p95 at two concurrent readers.

## Dashboard and CRUD additions

- **Customer Journey:** open `/analytics.html?panel=journey`, filter one run/cohort, expand its ClickHouse SQL and read statistics. Explain unique sessions, `FINAL` and ordered `windowFunnel` steps. Empty AI cohorts are valid for traffic-only runs.
- **Performance:** during questions, show metadata/query history rather than starting a benchmark under active generation. Open the performance panel, show engines/sort keys and `system.parts`, then query families from `system.query_log`. For **Compare fixed queries**, stop generators and wait for pending 0. Both answers must match before a ratio is shown. A general detail/aggregate comparison is not the separate GPS boundary experiment.
- **One order:** on the host mini-app place an order while a customer simulation is active, then follow its ID on the dashboard. A 202 response means queued, not yet visible in ClickHouse. Switch to the prepared order after 15 seconds rather than waiting through a delivery.
- **CRUD:** keep the one-minute `python3 scripts/crud_demo.py` example available for questions. Its row changes use `delivery.demo_events`; it also temporarily stops merges on three existing large legacy tables and restarts them in `finally`. Rehearse outside the GPS benchmark, explain insert/read versus mutations, and keep credentials out of the projector.

### Optional SQL on the local host

For a stable latest-position comparison, set the **same frozen run UUID** in both queries. Do not discover the latest run by scanning the history inside only one timed path.

```sql
SELECT courier_id,
       argMax((latitude, longitude, event_time), (event_time, event_id)) AS latest
FROM delivery_atlas.courier_positions
WHERE simulation_run_id = toUUID('4f297d43-7255-4c72-8b4d-0dc108280f6c')
  AND city_id = 'madrid'
GROUP BY courier_id
ORDER BY courier_id;

SELECT courier_id, (latitude, longitude, event_time) AS latest
FROM delivery_atlas.courier_latest
WHERE simulation_run_id = toUUID('4f297d43-7255-4c72-8b4d-0dc108280f6c')
  AND city_id = 'madrid'
ORDER BY courier_id;
```

Use a run present in that local instance; the benchmark lab and demo have independent volumes. The runner compares full position tuples, validates every answer and collects query IDs; these short illustrative SQL statements do not replace that experiment.

## Fallback and shutdown

| Symptom | Action |
|---|---|
| Local analytics page is 404 | Rebuild Atlas from current main; refresh the gateway too for shared routes |
| Public data routes are 503 | Check host, authenticated gateway and current tunnel address; use the host demo |
| Map empty/stale | Check run state, queue and the displayed position age; use the recorded capture if necessary |
| Queue grows | Wait or reduce the workload; pending data is not a proof of permanent loss or successful publication |
| A query stalls beyond 15 s | Switch to the prepared screenshot/output, clearly marked recorded |
| A public dataset is missing | Skip it or show its missing state; never present simulation as that dataset |

Live street tiles still need network access even on the local host. If tiles or the host are unavailable, use the embedded recorded map capture and identify it as recorded. The presentation's static resources work offline.

After rehearsal, stop the fresh run, wait for pending 0 and keep its archive. Restore long-run generation only intentionally; never delete ClickHouse or queue volumes to reset the demo. To stop services while keeping data, use `docker compose -f compose.yaml --profile atlas --profile ai stop`.
