"""
Thermal model for refrigerated vehicle cabin temperature prediction.

Physical model (no magic coefficients):
    dT/dt = (Q_in - Q_out) / C

    Q_in  = UA × (T_ambient - T_cabin)    heat leak through insulation [W]
    Q_out = P_refrigeration                compressor cooling output [W]
    C     = m_cargo × c_cargo + m_cabin × c_cabin   total thermal capacity [J/K]

    UA = insulation_u [W/(m²·K)] × surface_area [m²]

Thermostat: hysteresis band around target temperature.
"""

TEMP_UPPER = 8.0
TEMP_LOWER = 2.0
TARGET_TEMP = 5.0
HYSTERESIS = 0.5
SAFETY_MARGIN = 1.0  # warn at threshold ± margin


def predict_temperature(vehicle, hours_ahead=4, step_minutes=1, refrigeration_on=True):
    """
    Predict future temperature curve using vehicle's real physical parameters.

    Uses Euler integration of the thermal ODE:
        dT/dt = (UA * (T_amb - T) - Q_ref) / C
    """
    ua = vehicle.ua  # W/K
    capacity = vehicle.thermal_capacity  # J/K
    power = vehicle.refrigeration_power  # W
    t_ambient = vehicle.ambient_temp

    dt_seconds = step_minutes * 60
    steps = int(hours_ahead * 60 / step_minutes)

    curve = []
    t = vehicle.cabin_temp
    compressor_on = refrigeration_on and (t > TARGET_TEMP - HYSTERESIS)
    alert_time = None

    for i in range(steps + 1):
        minutes = i * step_minutes
        is_breach = t > TEMP_UPPER or t < TEMP_LOWER
        curve.append({
            'minutes': minutes,
            'temperature': round(t, 2),
            'alert': is_breach,
        })
        if alert_time is None and is_breach:
            alert_time = minutes

        # Thermostat cycling
        if refrigeration_on:
            if t >= TARGET_TEMP + HYSTERESIS:
                compressor_on = True
            elif t <= TARGET_TEMP - HYSTERESIS:
                compressor_on = False

        q_in = ua * (t_ambient - t)
        q_out = power if compressor_on else 0.0
        dT = (q_in - q_out) / capacity * dt_seconds
        t += dT

    return {
        'curve': curve,
        'time_to_breach_minutes': alert_time,
        'final_temp': curve[-1]['temperature'] if curve else vehicle.cabin_temp,
        'refrigeration_on': refrigeration_on,
    }


def predict_failure_scenario(vehicle, hours_ahead=4, step_minutes=1):
    """Predict temperature trajectory if refrigeration fails now."""
    ua = vehicle.ua
    capacity = vehicle.thermal_capacity
    t_ambient = vehicle.ambient_temp
    dt_seconds = step_minutes * 60
    steps = int(hours_ahead * 60 / step_minutes)

    curve = []
    t = vehicle.cabin_temp
    alert_time = None

    for i in range(steps + 1):
        minutes = i * step_minutes
        is_breach = t > TEMP_UPPER or t < TEMP_LOWER
        curve.append({
            'minutes': minutes,
            'temperature': round(t, 2),
            'alert': is_breach,
        })
        if alert_time is None and is_breach:
            alert_time = minutes

        q_in = ua * (t_ambient - t)
        dT = q_in / capacity * dt_seconds
        t += dT

    return {
        'curve': curve,
        'time_to_breach_minutes': alert_time,
        'final_temp': curve[-1]['temperature'] if curve else vehicle.cabin_temp,
        'refrigeration_on': False,
    }


def simulate_segment(start_temp, ambient_temp, ua, capacity, refrigeration_power,
                     duration_minutes, step_minutes=1, refrigeration_on=True):
    """
    Simulate temperature over a single route segment.

    Returns (final_temp, max_temp, min_temp, breach_occurred).
    Used by VRP solver to evaluate thermal feasibility of each leg.
    """
    dt_seconds = step_minutes * 60
    steps = max(1, int(duration_minutes / step_minutes))
    t = start_temp
    max_t = t
    min_t = t
    breach = False
    compressor_on = refrigeration_on and (t > TARGET_TEMP - HYSTERESIS)

    for _ in range(steps):
        if refrigeration_on:
            if t >= TARGET_TEMP + HYSTERESIS:
                compressor_on = True
            elif t <= TARGET_TEMP - HYSTERESIS:
                compressor_on = False

        q_in = ua * (ambient_temp - t)
        q_out = refrigeration_power if compressor_on else 0.0
        dT = (q_in - q_out) / capacity * dt_seconds
        t += dT
        max_t = max(max_t, t)
        min_t = min(min_t, t)
        if t > TEMP_UPPER or t < TEMP_LOWER:
            breach = True

    return t, max_t, min_t, breach


def simulate_route_thermal(vehicle, route_segments, refrigeration_on=True):
    """
    Simulate temperature along an entire route.

    Args:
        vehicle: Vehicle instance with physical parameters
        route_segments: list of dicts with 'travel_minutes' and optional 'ambient_temp'

    Returns:
        list of dicts with 'arrival_temp', 'max_temp', 'min_temp', 'breach' for each segment
    """
    ua = vehicle.ua
    capacity = vehicle.thermal_capacity
    power = vehicle.refrigeration_power
    default_ambient = vehicle.ambient_temp

    current_temp = vehicle.cabin_temp
    results = []

    for seg in route_segments:
        travel_min = seg['travel_minutes']
        ambient = seg.get('ambient_temp', default_ambient)

        final_t, max_t, min_t, breach = simulate_segment(
            current_temp, ambient, ua, capacity, power,
            travel_min, step_minutes=1, refrigeration_on=refrigeration_on,
        )
        results.append({
            'arrival_temp': round(final_t, 2),
            'max_temp': round(max_t, 2),
            'min_temp': round(min_t, 2),
            'breach': breach,
        })
        current_temp = final_t

    return results
