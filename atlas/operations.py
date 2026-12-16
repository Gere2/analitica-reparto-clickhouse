"""Contracts for synthetic delivery snapshots and GPS telemetry."""
import math
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from uuid import UUID

STATUSES = {'created', 'preparing', 'picked_up', 'en_route', 'delivered', 'cancelled'}
COMMON = {'schema_version','event_id','simulation_run_id','event_time','city_id',
          'courier_id','order_id','source','source_kind'}
FIELDS = {
    'courier_positions': COMMON | {'latitude','longitude','speed_kmh','accuracy_m'},
    'order_events': COMMON | {'restaurant_id','status','amount_minor','currency',
        'pickup_lat','pickup_lon','dropoff_lat','dropoff_lon','order_created_at','promised_delivery_at'},
}

def timestamp(value, allow_future=False):
    if not isinstance(value,str):
        raise ValueError('Date must be a string with a time zone.')
    at = datetime.fromisoformat(value.replace('Z','+00:00'))
    if at.tzinfo is None:
        raise ValueError('Date must include a time zone.')
    at=at.astimezone(timezone.utc)
    ceiling=datetime.now(timezone.utc)+timedelta(days=1 if allow_future else 0,minutes=5)
    if not datetime(2000,1,1,tzinfo=timezone.utc)<=at<=ceiling:
        raise ValueError('Date outside the allowed range.')
    return at.isoformat(timespec='milliseconds')

def _uuid(value):
    return str(UUID(value))


def validate_operations(kind, events):
    # Each order has multiple states. Share successful conversions only within
    # this request, and keep the future-date policy in the timestamp cache key.
    shared_uuid = lru_cache(maxsize=256)(_uuid)
    shared_time = lru_cache(maxsize=64)(timestamp)
    return [_validate(kind, event, shared_uuid, shared_time) for event in events]


def validate_operation(kind, event):
    return _validate(kind, event, _uuid, timestamp)


def _validate(kind, event, shared_uuid, parse_time):
    if kind not in FIELDS or not isinstance(event,dict) or set(event)!=FIELDS[kind]:
        raise ValueError('Wrong telemetry type or fields.')
    out=dict(event)
    if type(out['schema_version']) is not int or out['schema_version']!=1:
        raise ValueError('schema_version must be 1.')
    for key in ('event_id','simulation_run_id','courier_id','order_id'):
        if not isinstance(out[key],str):
            raise ValueError(key+': UUID required.')
        out[key] = _uuid(out[key]) if key == 'event_id' else shared_uuid(out[key])
    for key in ('city_id','source') + (('restaurant_id',) if kind=='order_events' else ()):
        if not isinstance(out[key],str) or not 0<len(out[key])<=160 or '\x00' in out[key]:
            raise ValueError(key+': required string of up to 160 characters.')
    if out['source_kind']!='synthetic':
        raise ValueError('This classroom telemetry must be labelled synthetic.')
    out['event_time']=parse_time(out['event_time'])
    coords = [('latitude',90),('longitude',180)] if kind=='courier_positions' else [
        ('pickup_lat',90),('pickup_lon',180),('dropoff_lat',90),('dropoff_lon',180)]
    for key,limit in coords:
        if type(out[key]) not in (int,float) or not math.isfinite(out[key]) or not -limit<=out[key]<=limit:
            raise ValueError(key+': coordinate out of range.')
        out[key]=float(out[key])
    if kind=='courier_positions':
        for key,limit in [('speed_kmh',150),('accuracy_m',10000)]:
            if type(out[key]) not in (int,float) or not math.isfinite(out[key]) or not 0<=out[key]<=limit:
                raise ValueError(key+': value out of range.')
            out[key]=float(out[key])
    else:
        if out['status'] not in STATUSES or out['currency']!='EUR':
            raise ValueError('Wrong status or currency.')
        if type(out['amount_minor']) is not int or not 0<=out['amount_minor']<=1000000:
            raise ValueError('amount_minor must be integer cents between 0 and 1000000.')
        out['order_created_at']=parse_time(out['order_created_at'])
        out['promised_delivery_at']=parse_time(out['promised_delivery_at'],allow_future=True)
        if out['order_created_at']>out['event_time'] or out['promised_delivery_at']<out['order_created_at']:
            raise ValueError('Inconsistent order times.')
    # Internal routing participates in the immutable digest but is removed on INSERT.
    out['_stream']=kind
    return out
