"""Deterministic synthetic checkouts for a local Kafka throughput benchmark."""
from datetime import datetime
from uuid import UUID

from atlas.commerce import CommerceEngine
from atlas.contract import validate
from atlas.operations import timestamp

MAX_ORDERS_PER_BATCH = 1500
SOURCE = 'atlas-order-benchmark'


def order_batch(payload, catalog):
    if not isinstance(payload, dict) or set(payload) != {'run_id', 'offset', 'count', 'event_time'}:
        raise ValueError('Send run_id, offset, count and event_time.')
    run, offset, count = (payload[key] for key in ('run_id', 'offset', 'count'))
    if (not isinstance(run, str) or type(offset) is not int or offset < 0
            or type(count) is not int or not 1 <= count <= MAX_ORDERS_PER_BATCH):
        raise ValueError(f'Use a UUID, a nonnegative offset and 1 to {MAX_ORDERS_PER_BATCH} orders.')
    run = str(UUID(run))
    event_time = timestamp(payload['event_time'])
    at = datetime.fromisoformat(event_time)
    engine = CommerceEngine(run, at, 0, 0, 0, catalog, 'benchmark')
    products = sorted(engine.products.values(), key=lambda product: product['product_id'])
    rows = []
    for index in range(offset, offset + count):
        product = products[index % len(products)]
        shop = engine.shops[product['restaurant_id']]
        amount = product['price_minor']
        order_id = engine.uid('benchmark-order', index)
        customer_id = engine.uid('benchmark-customer', index)
        session_id = engine.uid('benchmark-session', index)
        click = validate({
            'schema_version': 1, 'event_id': engine.uid('benchmark-checkout', index),
            'session_id': session_id, 'user_id': customer_id, 'event_time': event_time,
            'event_type': 'order_submitted', 'section': 'checkout', 'city_id': shop['city_id'],
            'restaurant_id': shop['restaurant_id'], 'order_id': order_id,
            'source': SOURCE, 'source_kind': 'synthetic', 'simulation_run_id': run
        })
        purchase = {
            '_stream': 'customer_orders', 'schema_version': 1,
            'event_id': engine.uid('purchase', order_id), 'simulation_run_id': run,
            'order_id': order_id, 'customer_id': customer_id, 'session_id': session_id,
            'checkout_event_id': click['event_id'], 'event_time': event_time,
            'restaurant_id': shop['restaurant_id'],
            'items': [[product['product_id'], 1, amount]], 'amount_minor': amount,
            'currency': 'EUR', 'decision_mode': 'benchmark', 'source_kind': 'synthetic'
        }
        coordinates = (shop['latitude'], shop['longitude'])
        order = {
            'id': order_id, 'restaurant_id': shop['restaurant_id'], 'amount': amount,
            'status': 'created', 'courier_id': None, 'created': at,
            'pickup': coordinates, 'dropoff': coordinates, 'sequence': 0
        }
        rows.extend((click, purchase, engine.order_event(order, at, source=SOURCE)))
    return rows
