"""
VRP solver with dual constraints: fuel autonomy + thermal feasibility.

Pipeline:
1. Clarke-Wright savings construction
2. Time window feasibility enforcement (insertion-based repair)
3. Thermally-aware 2-opt (checks both distance AND thermal feasibility per swap)
4. Dual-trigger cold storage insertion (fuel OR thermal breach)
5. Post-insertion re-optimization (2-opt again on the augmented route)
6. Final simulation and validation
"""
import math
from monitor.models import ColdStoragePoint, RoutePoint
from monitor.services.thermal_model import simulate_segment, TEMP_UPPER, TEMP_LOWER, SAFETY_MARGIN


TARGET_TEMP = 5.0
SPEED_KMH = 60


def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def travel_time_minutes(dist_km, speed_kmh=SPEED_KMH):
    if dist_km <= 0:
        return 0.0
    return (dist_km / speed_kmh) * 60


def _pos(item, points):
    """Extract lat/lon from a route item (index or dict)."""
    if isinstance(item, dict):
        return item
    return points[item]


# ---------------------------------------------------------------------------
# Clarke-Wright Savings Construction
# ---------------------------------------------------------------------------

def _clarke_wright_route(depot, points):
    """
    Clarke-Wright savings algorithm.
    Returns ordered list of indices into `points`.
    """
    n = len(points)
    if n <= 1:
        return list(range(n))
    if n == 2:
        d01 = haversine_km(depot['lat'], depot['lon'], points[0]['lat'], points[0]['lon'])
        d02 = haversine_km(depot['lat'], depot['lon'], points[1]['lat'], points[1]['lon'])
        d12 = haversine_km(points[0]['lat'], points[0]['lon'], points[1]['lat'], points[1]['lon'])
        if d01 + d12 < d02 + d12:
            return [0, 1]
        return [1, 0]

    # Distance from depot to each point, and between all pairs
    all_nodes = [depot] + points
    n_all = len(all_nodes)
    dist = [[0.0] * n_all for _ in range(n_all)]
    for i in range(n_all):
        for j in range(i + 1, n_all):
            d = haversine_km(
                all_nodes[i]['lat'], all_nodes[i]['lon'],
                all_nodes[j]['lat'], all_nodes[j]['lon'],
            )
            dist[i][j] = d
            dist[j][i] = d

    # Savings: s(i,j) = d(0,i) + d(0,j) - d(i,j)
    savings = []
    for i in range(1, n_all):
        for j in range(i + 1, n_all):
            s = dist[0][i] + dist[0][j] - dist[i][j]
            savings.append((s, i - 1, j - 1))
    savings.sort(reverse=True)

    route_of = list(range(n))
    routes = {i: [i] for i in range(n)}

    for s, i, j in savings:
        ri, rj = route_of[i], route_of[j]
        if ri == rj:
            continue
        route_i = routes[ri]
        route_j = routes[rj]
        if route_i[-1] == i and route_j[0] == j:
            merged = route_i + route_j
        elif route_i[0] == i and route_j[-1] == j:
            merged = route_j + route_i
        elif route_i[-1] == i and route_j[-1] == j:
            merged = route_i + route_j[::-1]
        elif route_i[0] == i and route_j[0] == j:
            merged = route_i[::-1] + route_j
        else:
            continue

        new_id = ri
        routes[new_id] = merged
        if rj in routes:
            del routes[rj]
        for idx in merged:
            route_of[idx] = new_id

    return max(routes.values(), key=len)


# ---------------------------------------------------------------------------
# Time Window Enforcement
# ---------------------------------------------------------------------------

def _evaluate_time_windows(route, depot, points):
    """
    Evaluate time window violations for a route.
    Returns (total_violation_minutes, arrivals, violations_list).
    violations_list: [(position_in_route, overshoot_minutes), ...]
    """
    current = depot
    elapsed = 0.0
    arrivals = []
    violations = []
    total_violation = 0.0

    for pos, item in enumerate(route):
        p = _pos(item, points)
        dist = haversine_km(current['lat'], current['lon'], p['lat'], p['lon'])
        elapsed += travel_time_minutes(dist)
        arrivals.append(elapsed)

        tw_start = p.get('tw_start')
        if tw_start is not None and elapsed < tw_start:
            elapsed = tw_start

        tw_end = p.get('tw_end')
        if tw_end is not None and elapsed > tw_end:
            overshoot = elapsed - tw_end
            violations.append((pos, overshoot))
            total_violation += overshoot

        current = p

    return total_violation, arrivals, violations


def _repair_time_windows(order, depot, points):
    """
    Repair time window violations using cheapest-insertion.
    Build the route incrementally: insert each point in the position
    that minimizes time window violation while keeping total travel reasonable.
    """
    n = len(order)
    if n <= 1:
        return order

    # Sort by urgency: tightest tw_end first, unconstrained last
    def urgency(idx):
        tw = points[idx].get('tw_end')
        return tw if tw is not None else float('inf')

    sorted_by_urgency = sorted(order, key=urgency)

    # Build route by inserting one point at a time in best position
    built = [sorted_by_urgency[0]]
    for idx in sorted_by_urgency[1:]:
        best_pos = len(built)  # default: append at end
        best_cost = float('inf')

        for insert_pos in range(len(built) + 1):
            candidate = built[:insert_pos] + [idx] + built[insert_pos:]
            violation, _, _ = _evaluate_time_windows(candidate, depot, points)
            cost = _route_distance(candidate, depot, points) + violation * 10  # penalize violations
            if cost < best_cost:
                best_cost = cost
                best_pos = insert_pos

        built.insert(best_pos, idx)

    return built


def _route_distance(route, depot, points):
    """Total distance of a route (items can be indices or dicts)."""
    cost = 0.0
    current = depot
    for item in route:
        p = _pos(item, points)
        cost += haversine_km(current['lat'], current['lon'], p['lat'], p['lon'])
        current = p
    return cost


# ---------------------------------------------------------------------------
# Thermal + Fuel Simulation
# ---------------------------------------------------------------------------

def _simulate_full(route, depot, points, vehicle):
    """
    Full simulation along a route: thermal state + fuel consumption.
    Returns list of per-stop results and overall feasibility flags.
    """
    ua = vehicle.ua
    capacity = vehicle.thermal_capacity
    power = vehicle.refrigeration_power
    ambient = vehicle.ambient_temp
    max_fuel_minutes = vehicle.max_fuel_hours * 60

    current_temp = vehicle.cabin_temp
    current_pos = depot
    elapsed = 0.0
    fuel_used = 0.0
    results = []

    for item in route:
        p = _pos(item, points)
        dist = haversine_km(current_pos['lat'], current_pos['lon'], p['lat'], p['lon'])
        travel_min = travel_time_minutes(dist)
        elapsed += travel_min
        fuel_used += travel_min

        seg_ambient = p.get('ambient_temp', ambient)
        final_t, max_t, min_t, thermal_breach = simulate_segment(
            current_temp, seg_ambient, ua, capacity, power,
            travel_min, step_minutes=1, refrigeration_on=True,
        )

        # Cold storage reset
        is_cs = isinstance(item, dict) and item.get('is_cold_storage')
        if is_cs:
            final_t = item.get('_reset_temp', TARGET_TEMP)
            thermal_breach = False
            fuel_used = 0.0  # refueled at cold storage

        fuel_breach = fuel_used > max_fuel_minutes

        results.append({
            'item': item,
            'arrival_temp': round(final_t, 2),
            'max_temp': round(max_t, 2),
            'min_temp': round(min_t, 2),
            'thermal_breach': thermal_breach,
            'fuel_breach': fuel_breach,
            'fuel_used_minutes': round(fuel_used, 1),
            'travel_minutes': round(travel_min, 1),
            'elapsed_minutes': round(elapsed, 1),
        })
        current_temp = final_t
        current_pos = p

    return results


def _route_is_feasible(sim_results):
    """Check if a simulation result has no breaches."""
    return not any(r['thermal_breach'] or r['fuel_breach'] for r in sim_results)


# ---------------------------------------------------------------------------
# Thermally-Aware 2-opt
# ---------------------------------------------------------------------------

def _two_opt_thermal(route, depot, points, vehicle, max_iterations=50):
    """
    2-opt improvement that validates both distance and thermal/fuel feasibility.
    A swap is accepted only if:
      1. It reduces total route distance
      2. The resulting route remains thermally + fuel feasible
    """
    n = len(route)
    if n < 3:
        return route

    best = list(route)
    best_dist = _route_distance(best, depot, points)
    best_sim = _simulate_full(best, depot, points, vehicle)
    best_feasible = _route_is_feasible(best_sim)

    improved = True
    iterations = 0

    while improved and iterations < max_iterations:
        improved = False
        iterations += 1
        for i in range(n - 1):
            for j in range(i + 2, n):
                # Only swap delivery points, not cold storage insertions
                if isinstance(best[i], dict) or isinstance(best[j], dict):
                    continue
                # Can't reverse a segment containing cold storage
                segment = best[i:j + 1]
                if any(isinstance(x, dict) for x in segment):
                    continue

                candidate = best[:i] + segment[::-1] + best[j + 1:]
                cand_dist = _route_distance(candidate, depot, points)

                # Must improve distance
                if cand_dist >= best_dist - 1e-9:
                    continue

                # Must remain feasible (thermal + fuel)
                cand_sim = _simulate_full(candidate, depot, points, vehicle)
                cand_feasible = _route_is_feasible(cand_sim)

                # Accept if: improves feasibility, OR stays feasible and shorter
                if cand_feasible and (not best_feasible or cand_dist < best_dist - 1e-9):
                    best = candidate
                    best_dist = cand_dist
                    best_sim = cand_sim
                    best_feasible = cand_feasible
                    improved = True
                elif not best_feasible and cand_feasible:
                    # Swap that fixes feasibility, accept even if longer
                    best = candidate
                    best_dist = cand_dist
                    best_sim = cand_sim
                    best_feasible = cand_feasible
                    improved = True

    return best


# ---------------------------------------------------------------------------
# Dual-Trigger Cold Storage Insertion
# ---------------------------------------------------------------------------

def _insert_cold_storages(route, depot, points, vehicle, cold_storages):
    """
    Scan the route for both fuel exhaustion and thermal breach.
    Insert cold storage points where either constraint is violated.

    Cold storage provides:
    - Temperature reset to TARGET_TEMP (full re-cooling)
    - Fuel reset (refuel/recharge)
    """
    if not cold_storages:
        return route, False

    max_iterations = 10  # prevent infinite loops
    inserted_any = False

    for _ in range(max_iterations):
        sim = _simulate_full(route, depot, points, vehicle)

        # Find first violation (fuel or thermal)
        violation_pos = None
        violation_type = None
        for i, r in enumerate(sim):
            if r['thermal_breach']:
                violation_pos = i
                violation_type = 'thermal'
                break
            if r['fuel_breach']:
                violation_pos = i
                violation_type = 'fuel'
                break

        if violation_pos is None:
            break  # no violations, done

        # Determine insertion point: before the violating segment
        # Find the source position for inserting cold storage
        if violation_pos == 0:
            source_pos = depot
        else:
            source_pos = _pos(route[violation_pos - 1], points)

        # Find best cold storage: nearest to source that's on the way to target
        target_pos = _pos(route[violation_pos], points)
        best_cs = _select_cold_storage(source_pos, target_pos, cold_storages)
        if best_cs is None:
            break  # no available cold storage

        cs_point = {
            'lat': best_cs.latitude,
            'lon': best_cs.longitude,
            'name': f"[补冷] {best_cs.name}",
            'is_cold_storage': True,
            '_reset_temp': TARGET_TEMP,
            '_reason': violation_type,
        }
        route = route[:violation_pos] + [cs_point] + route[violation_pos:]
        inserted_any = True

    return route, inserted_any


def _select_cold_storage(source, target, cold_storages):
    """
    Select the best cold storage point to insert between source and target.
    Prefer the one that minimizes detour distance (source→cs→target vs source→target).
    """
    direct_dist = haversine_km(source['lat'], source['lon'], target['lat'], target['lon'])
    best = None
    best_detour = float('inf')

    for cs in cold_storages:
        d_to_cs = haversine_km(source['lat'], source['lon'], cs.latitude, cs.longitude)
        d_cs_to_target = haversine_km(cs.latitude, cs.longitude, target['lat'], target['lon'])
        detour = (d_to_cs + d_cs_to_target) - direct_dist
        if detour < best_detour:
            best_detour = detour
            best = cs

    return best


# ---------------------------------------------------------------------------
# Post-Insertion Re-optimization
# ---------------------------------------------------------------------------

def _reoptimize_with_cold_storages(route, depot, points, vehicle, max_iterations=30):
    """
    After cold storage insertion, re-run 2-opt on delivery point ordering
    while keeping cold storage positions adaptive.

    Strategy: for each pair of adjacent delivery points, check if removing
    the cold storage between them is now feasible (because reordering made
    the segment shorter). Also try relocating cold storages to better positions.
    """
    # First: try removing unnecessary cold storages
    route = _prune_cold_storages(route, depot, points, vehicle)

    # Then: 2-opt on the full route (skipping cold storage swaps)
    route = _two_opt_thermal(route, depot, points, vehicle, max_iterations=max_iterations)

    # Finally: verify and re-insert if 2-opt broke something
    sim = _simulate_full(route, depot, points, vehicle)
    if not _route_is_feasible(sim):
        cold_storages = list(ColdStoragePoint.objects.filter(available=True))
        route, _ = _insert_cold_storages(route, depot, points, vehicle, cold_storages)

    return route


def _prune_cold_storages(route, depot, points, vehicle):
    """Remove cold storage points that are no longer needed."""
    pruned = True
    while pruned:
        pruned = False
        for i in range(len(route)):
            if isinstance(route[i], dict) and route[i].get('is_cold_storage'):
                candidate = route[:i] + route[i + 1:]
                sim = _simulate_full(candidate, depot, points, vehicle)
                if _route_is_feasible(sim):
                    route = candidate
                    pruned = True
                    break
    return route


# ---------------------------------------------------------------------------
# Time Window Aware Insertion with Feasibility
# ---------------------------------------------------------------------------

def _enforce_time_windows(route, depot, points, vehicle):
    """
    Strict time window enforcement using or-opt moves.

    For each violated point:
    1. Remove it from current position
    2. Try inserting at every earlier position
    3. Pick the position that satisfies its time window with minimal total cost
    4. If no position satisfies, keep the best (least violation) position

    Repeat until no improvement or max iterations.
    """
    max_passes = 20

    for _ in range(max_passes):
        violation, arrivals, violations = _evaluate_time_windows(route, depot, points)
        if not violations:
            break

        moved = False
        # Process worst violation first
        violations.sort(key=lambda x: -x[1])
        for viol_pos, overshoot in violations:
            item = route[viol_pos]
            if isinstance(item, dict):
                continue  # don't move cold storage points

            # Try relocating this point to an earlier position
            route_without = route[:viol_pos] + route[viol_pos + 1:]
            best_insert = viol_pos
            best_score = float('inf')

            for insert_pos in range(len(route_without) + 1):
                candidate = route_without[:insert_pos] + [item] + route_without[insert_pos:]
                tw_viol, cand_arrivals, _ = _evaluate_time_windows(candidate, depot, points)
                # Score: time window violation + distance penalty
                dist = _route_distance(candidate, depot, points)
                score = tw_viol * 100 + dist  # heavily penalize violations

                # Also check thermal feasibility
                sim = _simulate_full(candidate, depot, points, vehicle)
                if not _route_is_feasible(sim):
                    score += 10000  # strong penalty for thermal/fuel breach

                if score < best_score:
                    best_score = score
                    best_insert = insert_pos

            new_route = route_without[:best_insert] + [item] + route_without[best_insert:]
            if new_route != route:
                route = new_route
                moved = True
                break  # restart evaluation after each move

        if not moved:
            break

    return route


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def plan_route(vehicle, delivery_points):
    """
    Full thermal-aware VRP pipeline with dual constraints:

    1. Clarke-Wright savings construction
    2. Time window enforcement (insertion-based)
    3. Thermally-aware 2-opt (validates thermal + fuel per swap)
    4. Dual-trigger cold storage insertion (fuel exhaustion OR thermal breach)
    5. Post-insertion re-optimization (2-opt + pruning)
    6. Final time window re-check
    7. Simulation and output
    """
    if not delivery_points:
        return {'route': [], 'thermal_profile': [], 'breach_risk_segments': [], 'cold_storage_inserted': False}

    depot = {'lat': vehicle.latitude, 'lon': vehicle.longitude}
    points = list(delivery_points)
    cold_storages = list(ColdStoragePoint.objects.filter(available=True))

    # Step 1: Initial route construction
    order = _clarke_wright_route(depot, points)

    # Step 2: Time window enforcement
    violation, _, violations = _evaluate_time_windows(order, depot, points)
    if violations:
        order = _repair_time_windows(order, depot, points)

    # Step 3: Thermally-aware 2-opt (checks feasibility per swap)
    order = _two_opt_thermal(order, depot, points, vehicle)

    # Step 4: Dual-trigger cold storage insertion
    route, cold_storage_inserted = _insert_cold_storages(
        order, depot, points, vehicle, cold_storages
    )

    # Step 5: Post-insertion re-optimization
    if cold_storage_inserted:
        route = _reoptimize_with_cold_storages(route, depot, points, vehicle)

    # Step 6: Final time window enforcement on augmented route
    route = _enforce_time_windows(route, depot, points, vehicle)

    # Step 7: Final simulation
    final_sim = _simulate_full(route, depot, points, vehicle)

    # Build response
    result_route = []
    thermal_profile = []
    breach_risk_segments = []

    for i, (item, sim) in enumerate(zip(route, final_sim)):
        if isinstance(item, dict):
            result_route.append({
                'lat': item['lat'],
                'lon': item['lon'],
                'name': item['name'],
                'is_cold_storage': True,
                'arrival_minutes': sim['elapsed_minutes'],
                'predicted_temp': sim['arrival_temp'],
                'insertion_reason': item.get('_reason', 'thermal'),
            })
        else:
            p = points[item]
            result_route.append({
                'lat': p['lat'],
                'lon': p['lon'],
                'name': p.get('name', f"配送点{i + 1}"),
                'is_cold_storage': False,
                'arrival_minutes': sim['elapsed_minutes'],
                'predicted_temp': sim['arrival_temp'],
            })

        has_breach = sim['thermal_breach'] or sim['fuel_breach']
        thermal_profile.append({
            'stop_index': i,
            'arrival_minutes': sim['elapsed_minutes'],
            'predicted_temp': sim['arrival_temp'],
            'max_temp': sim['max_temp'],
            'fuel_used_minutes': sim['fuel_used_minutes'],
            'warning': sim['arrival_temp'] > TEMP_UPPER - SAFETY_MARGIN or sim['arrival_temp'] < TEMP_LOWER + SAFETY_MARGIN,
            'breach': has_breach,
            'breach_type': ('thermal' if sim['thermal_breach'] else 'fuel') if has_breach else None,
        })
        if has_breach:
            breach_risk_segments.append(i)

    return {
        'route': result_route,
        'thermal_profile': thermal_profile,
        'breach_risk_segments': breach_risk_segments,
        'cold_storage_inserted': cold_storage_inserted,
    }


def save_route(vehicle, route_data):
    """Persist computed route to database."""
    RoutePoint.objects.filter(vehicle=vehicle).delete()
    route = route_data['route'] if isinstance(route_data, dict) else route_data
    rp_objects = []
    for i, r in enumerate(route):
        rp_objects.append(RoutePoint(
            vehicle=vehicle,
            latitude=r['lat'],
            longitude=r['lon'],
            order=i,
            is_cold_storage=r.get('is_cold_storage', False),
            arrival_minutes=r.get('arrival_minutes', 0),
            predicted_temp=r.get('predicted_temp'),
        ))
    RoutePoint.objects.bulk_create(rp_objects)
