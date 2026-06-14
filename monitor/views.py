import json
from datetime import timedelta
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from monitor.models import Vehicle, TemperatureRecord, BreachEvent, ColdStoragePoint, RoutePoint
from monitor.services.breach_detection import detect_breaches, save_breach_events
from monitor.services.thermal_model import predict_temperature, predict_failure_scenario
from monitor.services.vrp_solver import plan_route, save_route


def dashboard(request):
    vehicles = Vehicle.objects.all()
    return render(request, 'dashboard.html', {'vehicles': vehicles})


def api_vehicles(request):
    vehicles = Vehicle.objects.all()
    data = []
    for v in vehicles:
        data.append({
            'id': v.id,
            'name': v.name,
            'plate': v.plate,
            'latitude': v.latitude,
            'longitude': v.longitude,
            'cabin_temp': v.cabin_temp,
            'ambient_temp': v.ambient_temp,
            'fuel_hours_remaining': v.fuel_hours_remaining,
            'ua': round(v.ua, 2),
            'thermal_capacity': round(v.thermal_capacity),
        })
    return JsonResponse({'vehicles': data})


def api_temperature_data(request, vehicle_id):
    hours = int(request.GET.get('hours', 24))
    since = timezone.now() - timedelta(hours=hours)
    records = TemperatureRecord.objects.filter(
        vehicle_id=vehicle_id, timestamp__gte=since
    ).order_by('timestamp')

    data = {
        'timestamps': [r.timestamp.strftime('%H:%M') for r in records],
        'temperatures': [r.temperature for r in records],
        'upper_threshold': [8.0] * len(records),
        'lower_threshold': [2.0] * len(records),
    }
    return JsonResponse(data)


def api_breach_events(request, vehicle_id):
    try:
        vehicle = Vehicle.objects.get(id=vehicle_id)
    except Vehicle.DoesNotExist:
        return JsonResponse({'error': 'Vehicle not found'}, status=404)

    events = detect_breaches(vehicle)
    save_breach_events(vehicle, events)

    stored = BreachEvent.objects.filter(vehicle=vehicle).order_by('-start_time')[:50]
    data = [{
        'id': e.id,
        'start_time': e.start_time.strftime('%Y-%m-%d %H:%M'),
        'end_time': e.end_time.strftime('%Y-%m-%d %H:%M') if e.end_time else None,
        'duration_minutes': e.duration_minutes,
        'max_deviation': e.max_deviation,
        'threshold_violated': e.get_threshold_violated_display(),
        'is_active': e.is_active,
    } for e in stored]
    return JsonResponse({'events': data})


def api_thermal_prediction(request, vehicle_id):
    try:
        vehicle = Vehicle.objects.get(id=vehicle_id)
    except Vehicle.DoesNotExist:
        return JsonResponse({'error': 'Vehicle not found'}, status=404)

    hours_ahead = int(request.GET.get('hours', 4))
    normal = predict_temperature(vehicle, hours_ahead=hours_ahead)
    failure = predict_failure_scenario(vehicle, hours_ahead=hours_ahead)
    return JsonResponse({
        'normal': normal,
        'failure_scenario': failure,
        'physics': {
            'ua': round(vehicle.ua, 2),
            'thermal_capacity': round(vehicle.thermal_capacity),
            'refrigeration_power': vehicle.refrigeration_power,
        },
    })


@csrf_exempt
def api_route_plan(request, vehicle_id):
    try:
        vehicle = Vehicle.objects.get(id=vehicle_id)
    except Vehicle.DoesNotExist:
        return JsonResponse({'error': 'Vehicle not found'}, status=404)

    if request.method == 'POST':
        body = json.loads(request.body)
        delivery_points = body.get('delivery_points', [])
        result = plan_route(vehicle, delivery_points)
        save_route(vehicle, result)
        return JsonResponse(result)

    # GET: return stored route with thermal profile
    points = RoutePoint.objects.filter(vehicle=vehicle).order_by('order')
    route = [{
        'lat': p.latitude,
        'lon': p.longitude,
        'is_cold_storage': p.is_cold_storage,
        'order': p.order,
        'arrival_minutes': p.arrival_minutes,
        'predicted_temp': p.predicted_temp,
    } for p in points]

    thermal_profile = [{
        'stop_index': i,
        'arrival_minutes': p.arrival_minutes,
        'predicted_temp': p.predicted_temp,
        'fuel_used_minutes': None,
        'warning': p.predicted_temp is not None and (p.predicted_temp > 7.0 or p.predicted_temp < 3.0),
        'breach': p.predicted_temp is not None and (p.predicted_temp > 8.0 or p.predicted_temp < 2.0),
    } for i, p in enumerate(points)]

    breach_risk = [i for i, tp in enumerate(thermal_profile) if tp['breach']]

    return JsonResponse({
        'route': route,
        'thermal_profile': thermal_profile,
        'breach_risk_segments': breach_risk,
    })


def api_cold_storages(request):
    storages = ColdStoragePoint.objects.filter(available=True)
    data = [{
        'id': s.id,
        'name': s.name,
        'latitude': s.latitude,
        'longitude': s.longitude,
    } for s in storages]
    return JsonResponse({'cold_storages': data})
