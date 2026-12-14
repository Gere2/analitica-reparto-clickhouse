# Delivery Atlas live demo

Start the local Kafka and ClickHouse stack using the [setup instructions](../README.md#start-from-a-clean-machine). Keep the simulator paused and wait for pending events to drain before preparing the trace. The [presentation timings](PRESENTATION.md) show each handoff.

## Trace one GPS update

Run from the checkout on the demo host. On Windows use `python`.

```bash
python3 scripts/trace_gps_event.py
```

1. The script starts a fresh one-courier run, waits for a position and pauses the simulator so the baseline stays visible. Open the map URL it prints. The URL uses `tour=off` to open the existing dashboard directly. The new simulation becomes the run shown on that dashboard.
2. On slide 6, Geremi points out the courier and its initial position, then presses Enter in the terminal. The script sends one synthetic GPS update to `/api/operations` and retries with the same event ID and content. Show HTTP 202 after Kafka commits and HTTP 200 on the retry.
3. On slide 7, Geremi switches back to the map and points to the same courier, coordinates and event time. The dashboard refreshes automatically. If the demo stalls, Geremi uses the recorded coordinate pair on slide 7.
4. At **7:30**, after Geremi shows the map, Juanro explains the exact ClickHouse count. The rehearsal returned one physical row and one distinct ID for the GPS event.

The isolated rehearsal used courier `08e7467c` and event `640ac6c9`. The map moved from **40.408387, −3.708129** to **40.411387, −3.705129**. The identical retry returned 200. The SQL result contained one physical row and one distinct ID, and the dashboard showed the same new coordinates.
