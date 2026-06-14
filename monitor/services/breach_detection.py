import statistics
from datetime import timedelta
from django.utils import timezone
from monitor.models import TemperatureRecord, BreachEvent


TEMP_UPPER = 8.0
TEMP_LOWER = 2.0
WINDOW_MINUTES = 5
MEDIAN_FILTER_SIZE = 5


def median_filter(values, kernel_size=MEDIAN_FILTER_SIZE):
    """Apply median filter to remove short spikes (door open/close noise)."""
    if len(values) < kernel_size:
        return values
    filtered = []
    half = kernel_size // 2
    for i in range(len(values)):
        start = max(0, i - half)
        end = min(len(values), i + half + 1)
        filtered.append(statistics.median(values[start:end]))
    return filtered


def detect_breaches(vehicle, lookback_hours=24):
    """
    Sliding window breach detection:
    - Apply median filter to denoise door open/close spikes
    - Detect consecutive N minutes above/below threshold
    - Calculate cumulative over-threshold duration and max deviation per event
    """
    since = timezone.now() - timedelta(hours=lookback_hours)
    records = list(
        TemperatureRecord.objects.filter(vehicle=vehicle, timestamp__gte=since)
        .order_by('timestamp')
        .values_list('temperature', 'timestamp')
    )
    if not records:
        return []

    temps = [r[0] for r in records]
    timestamps = [r[1] for r in records]
    filtered_temps = median_filter(temps)

    events = []
    current_event = None

    for i, (temp, ts) in enumerate(zip(filtered_temps, timestamps)):
        breach_type = None
        deviation = 0

        if temp > TEMP_UPPER:
            breach_type = 'upper'
            deviation = temp - TEMP_UPPER
        elif temp < TEMP_LOWER:
            breach_type = 'lower'
            deviation = TEMP_LOWER - temp

        if breach_type:
            if current_event is None:
                current_event = {
                    'start_time': ts,
                    'end_time': ts,
                    'type': breach_type,
                    'max_deviation': deviation,
                    'readings': 1,
                }
            else:
                current_event['end_time'] = ts
                current_event['max_deviation'] = max(current_event['max_deviation'], deviation)
                current_event['readings'] += 1
        else:
            if current_event is not None:
                duration = (current_event['end_time'] - current_event['start_time']).total_seconds() / 60
                if duration >= WINDOW_MINUTES:
                    events.append({
                        'start_time': current_event['start_time'],
                        'end_time': current_event['end_time'],
                        'duration_minutes': round(duration, 1),
                        'max_deviation': round(current_event['max_deviation'], 2),
                        'threshold_violated': current_event['type'],
                    })
                current_event = None

    if current_event is not None:
        duration = (current_event['end_time'] - current_event['start_time']).total_seconds() / 60
        if duration >= WINDOW_MINUTES:
            events.append({
                'start_time': current_event['start_time'],
                'end_time': current_event['end_time'],
                'duration_minutes': round(duration, 1),
                'max_deviation': round(current_event['max_deviation'], 2),
                'threshold_violated': current_event['type'],
            })

    return events


def save_breach_events(vehicle, events):
    """Persist detected breaches to the database."""
    new_events = []
    for ev in events:
        exists = BreachEvent.objects.filter(
            vehicle=vehicle,
            start_time=ev['start_time'],
        ).exists()
        if not exists:
            new_events.append(BreachEvent(
                vehicle=vehicle,
                start_time=ev['start_time'],
                end_time=ev['end_time'],
                duration_minutes=ev['duration_minutes'],
                max_deviation=ev['max_deviation'],
                threshold_violated=ev['threshold_violated'],
                is_active=False,
            ))
    if new_events:
        BreachEvent.objects.bulk_create(new_events)
    return new_events
