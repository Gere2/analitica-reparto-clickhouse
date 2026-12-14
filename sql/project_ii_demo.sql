-- Pass the run ID with clickhouse-client --param_run.
SELECT
    count() AS physical_rows,
    uniqExact(event_id) AS distinct_events,
    physical_rows - distinct_events AS physical_duplicates
FROM delivery_atlas.app_events
WHERE simulation_run_id = {run:UUID} AND source_kind = 'synthetic';

-- Where and when did browsing and checkout activity happen?
SELECT
    toStartOfInterval(event_time, INTERVAL 10 SECOND) AS time_bucket,
    city_id,
    uniqExact(event_id) AS events,
    uniqExactIf(event_id, event_type = 'order_submitted') AS checkout_events
FROM delivery_atlas.app_events
WHERE simulation_run_id = {run:UUID} AND source_kind = 'synthetic'
GROUP BY time_bucket, city_id
ORDER BY time_bucket, city_id;

-- How many synthetic sessions reached each stage in each city?
SELECT
    city_id,
    uniqExactIf(session_id, event_type = 'search') AS searched_sessions,
    uniqExactIf(session_id, event_type = 'product_opened') AS product_sessions,
    uniqExactIf(session_id, event_type = 'cart_added') AS cart_sessions,
    uniqExactIf(session_id, event_type = 'order_submitted') AS checkout_sessions
FROM delivery_atlas.app_events
WHERE simulation_run_id = {run:UUID} AND source_kind = 'synthetic'
GROUP BY city_id
ORDER BY city_id;
