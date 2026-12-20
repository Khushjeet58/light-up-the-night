import json
import math
import os
from functools import lru_cache
from datetime import datetime, timezone
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from ortools.constraint_solver import pywrapcp, routing_enums_pb2

DEFAULT_CAPACITY = 100
DEFAULT_ROUTE_LIMIT_MINUTES = 480
AVERAGE_SPEED_MPS = 8.33
SERVICE_MINUTES = 5
REASSIGNMENT_PENALTY_METRES = 5_000
DISTANCE_COST_SCALE = 1
URGENT_DEADLINES_MINUTES = {4: 150, 5: 90}
ROUTING_URL = os.environ.get("OSRM_BASE_URL", "https://router.project-osrm.org").rstrip("/")


class WorkflowConflict(Exception):
    pass


def _distance_metres(first, second):
    lat1, lon1 = math.radians(first["lat"]), math.radians(first["lng"])
    lat2, lon2 = math.radians(second["lat"]), math.radians(second["lng"])
    delta_lat, delta_lon = lat2 - lat1, lon2 - lon1
    haversine = (math.sin(delta_lat / 2) ** 2
                 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2)
    return int(6_371_000 * 2 * math.asin(math.sqrt(haversine)))


@lru_cache(maxsize=8)
def _road_table_cached(coordinates):
    locations = [{"lng": lng, "lat": lat} for lng, lat in coordinates]
    count = len(locations)
    distances = [[None] * count for _ in range(count)]
    durations = [[None] * count for _ in range(count)]
    chunk_size = 50
    try:
        for source_start in range(0, count, chunk_size):
            sources = list(range(source_start, min(source_start + chunk_size, count)))
            for destination_start in range(0, count, chunk_size):
                destinations = list(range(destination_start,
                                          min(destination_start + chunk_size, count)))
                coordinates = [locations[index] for index in sources + destinations]
                coordinate_text = ";".join(
                    f'{point["lng"]:.6f},{point["lat"]:.6f}' for point in coordinates)
                query = urlencode({
                    "annotations": "distance,duration",
                    "sources": ";".join(map(str, range(len(sources)))),
                    "destinations": ";".join(
                        str(index) for index in range(len(sources), len(coordinates))),
                })
                url = f"{ROUTING_URL}/table/v1/driving/{coordinate_text}?{query}"
                with urlopen(url, timeout=8) as response:
                    table = json.load(response)
                for row_index, source in enumerate(sources):
                    for column_index, destination in enumerate(destinations):
                        distances[source][destination] = table["distances"][row_index][column_index]
                        durations[source][destination] = table["durations"][row_index][column_index]
    except (OSError, URLError, KeyError, TypeError, ValueError):
        return None, None
    return distances, durations


def _road_table(locations):
    unique = []
    indexes = []
    coordinate_indexes = {}
    for point in locations:
        coordinate = (round(point["lng"], 6), round(point["lat"], 6))
        if coordinate not in coordinate_indexes:
            coordinate_indexes[coordinate] = len(unique)
            unique.append(coordinate)
        indexes.append(coordinate_indexes[coordinate])
    distances, durations = _road_table_cached(tuple(unique))
    return distances, durations, indexes


@lru_cache(maxsize=128)
def _road_geometry_cached(coordinates):
    coordinate_text = ";".join(f"{lng:.6f},{lat:.6f}" for lng, lat in coordinates)
    url = (f"{ROUTING_URL}/route/v1/driving/{coordinate_text}?"
           "overview=full&geometries=geojson&steps=false")
    try:
        with urlopen(url, timeout=8) as response:
            result = json.load(response)
        return result["routes"][0]["geometry"]["coordinates"]
    except (OSError, URLError, IndexError, KeyError, TypeError, ValueError):
        return None


def _road_geometry(stops):
    coordinates = tuple((round(stop["lng"], 6), round(stop["lat"], 6))
                        for stop in stops)
    return _road_geometry_cached(coordinates)


def _priority(need):
    value = need.get("priority", 2)
    if isinstance(value, str):
        value = {"low": 1, "normal": 2, "high": 3, "urgent": 4, "critical": 5}.get(
            value.lower(), 1)
    return max(1, min(5, int(value)))


def _capacity(volunteer, item):
    capacities = volunteer.get("capacities", volunteer.get("capacity", {}))
    if isinstance(capacities, dict):
        return int(capacities.get(item, capacities.get("default", DEFAULT_CAPACITY)))
    return int(DEFAULT_CAPACITY if capacities is None else capacities)


def _centres(state, needs):
    centres = state.get("donation_centres", state.get("donation_centers", []))
    if centres:
        return centres
    totals = {}
    for need in needs:
        totals[need["item"]] = totals.get(need["item"], 0) + int(need["qty"])
    return [{"id": f"legacy-{volunteer['id']}", "lat": volunteer["lat"],
             "lng": volunteer["lng"], "stock": totals}
            for volunteer in state["volunteers"]]


def _stock(centre, item, totals):
    stock = centre.get("stock")
    if stock is None:
        return totals.get(item, 0)
    return int(stock.get(item, 0))


def record_need_status(need, status, actor, note=None):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    need["status"] = status
    need["updated_at"] = timestamp
    need[f"{status}_at"] = timestamp
    event = {"status": status, "at": timestamp, "actor": actor}
    if note:
        event["note"] = note
    need.setdefault("activity", []).append(event)


def record_completed_stop(state, need):
    completed = None
    for route in state.get("routes", []):
        for stop in route.get("stops", []):
            if stop.get("type") == "drop" and stop.get("need_id") == need["id"]:
                stop["status"] = "completed"
                completed = {**stop, "volunteer_id": route["volunteer_id"],
                             "status": "completed"}
                break
        if completed:
            break
    if completed is None and need.get("route_id"):
        completed = {"type": "drop", "need_id": need["id"], "lat": need["lat"],
                     "lng": need["lng"], "volunteer_id": need["volunteer_id"],
                     "status": "completed", "order": need.get("route_order")}
    if completed:
        stops = state.setdefault("completed_stops", [])
        stops[:] = [stop for stop in stops if stop.get("need_id") != need["id"]]
        stops.append(completed)


def solve(state, time_limit_seconds=5):
    """Plan capacity- and time-bounded routes; mutate and return the shared state."""
    volunteers = state.get("volunteers", [])
    pending = [n for n in state.get("needs", [])
               if n.get("status") in ("open", "assigned", "accepted", "en_route")]
    if not volunteers:
        for need in pending:
            need.update(status="open", volunteer_id=None)
        state["routes"] = []
        state["route_metrics"] = {"served": 0, "unserved": len(pending),
                                  "distance_metres": 0, "average_wait_minutes": 0}
        return state

    old_assignments = {n["id"]: n.get("volunteer_id") for n in pending}
    old_statuses = {n["id"]: n.get("status") for n in pending}
    delivered = {n["id"]: n for n in state.get("needs", [])
                 if n.get("status") == "delivered"}
    completed_stops = {stop["need_id"]: stop for stop in state.get("completed_stops", [])}
    for route in state.get("routes", []):
        for stop in route.get("stops", []):
            if stop.get("type") == "drop" and stop.get("need_id") in delivered:
                completed_stops[stop["need_id"]] = {
                    **stop, "volunteer_id": route["volunteer_id"], "status": "completed"}
    for need in delivered.values():
        if need["id"] not in completed_stops and need.get("route_id"):
            completed_stops[need["id"]] = {
                "type": "drop", "need_id": need["id"], "lat": need["lat"],
                "lng": need["lng"], "volunteer_id": need["volunteer_id"],
                "status": "completed", "order": need.get("route_order"),
            }
    state["completed_stops"] = list(completed_stops.values())
    state.setdefault("declined", [])
    declined = {tuple(pair) for pair in state["declined"]}
    totals = {}
    for need in pending:
        totals[need["item"]] = totals.get(need["item"], 0) + int(need["qty"])
    centres = _centres(state, pending)

    locations = [{"lat": v["lat"], "lng": v["lng"]} for v in volunteers]
    node_data = {}
    pairs_by_need = {n["id"]: [] for n in pending}
    pairs_by_centre_item = {}
    for need in pending:
        qty = int(need["qty"])
        item = need["item"]
        for centre in centres:
            if _stock(centre, item, totals) < qty:
                continue
            pickup_node = len(locations)
            locations.append({"lat": centre["lat"], "lng": centre["lng"]})
            drop_node = len(locations)
            locations.append({"lat": need["lat"], "lng": need["lng"]})
            node_data[pickup_node] = {"type": "pickup", "centre_id": centre["id"],
                                      "need_id": need["id"], "item": item, "qty": qty}
            node_data[drop_node] = {"type": "drop", "need_id": need["id"],
                                    "item": item, "qty": qty, "priority": _priority(need)}
            pairs_by_need[need["id"]].append((pickup_node, drop_node))
            pairs_by_centre_item.setdefault((centre["id"], item), []).append(pickup_node)

    starts = list(range(len(volunteers)))
    road_distances, road_durations, road_indexes = _road_table(locations)
    manager = pywrapcp.RoutingIndexManager(len(locations), len(volunteers), starts, starts)
    routing = pywrapcp.RoutingModel(manager)
    routing_solver = routing.solver()
    vehicle_ids = [v["id"] for v in volunteers]

    def node_distance(from_index, to_index):
        if routing.IsEnd(to_index):
            return 0
        first_node = manager.IndexToNode(from_index)
        second_node = manager.IndexToNode(to_index)
        road_from, road_to = road_indexes[first_node], road_indexes[second_node]
        if road_distances and road_distances[road_from][road_to] is not None:
            return int(road_distances[road_from][road_to])
        return _distance_metres(locations[first_node], locations[second_node])

    def node_duration(from_index, to_index):
        if routing.IsEnd(to_index):
            return 0
        first_node = manager.IndexToNode(from_index)
        second_node = manager.IndexToNode(to_index)
        road_from, road_to = road_indexes[first_node], road_indexes[second_node]
        if road_durations and road_durations[road_from][road_to] is not None:
            return int(road_durations[road_from][road_to])
        return int(node_distance(from_index, to_index) / AVERAGE_SPEED_MPS)

    for vehicle_index, volunteer in enumerate(volunteers):
        volunteer_id = volunteer["id"]

        def distance_callback(from_index, to_index, volunteer_id=volunteer_id):
            distance = node_distance(from_index, to_index) * DISTANCE_COST_SCALE
            destination = node_data.get(manager.IndexToNode(to_index), {})
            if (destination.get("type") == "drop"
                    and old_assignments.get(destination["need_id"])
                    and old_assignments[destination["need_id"]] != volunteer_id):
                distance += REASSIGNMENT_PENALTY_METRES * DISTANCE_COST_SCALE
            return distance

        callback_index = routing.RegisterTransitCallback(distance_callback)
        routing.SetArcCostEvaluatorOfVehicle(callback_index, vehicle_index)

    time_callback_index = routing.RegisterTransitCallback(
        lambda from_index, to_index: node_duration(from_index, to_index)
        + (SERVICE_MINUTES * 60 if manager.IndexToNode(from_index) in node_data else 0))
    route_limits = [int(v.get("max_route_minutes", DEFAULT_ROUTE_LIMIT_MINUTES)) * 60
                    for v in volunteers]
    routing.AddDimensionWithVehicleCapacity(time_callback_index, 0, route_limits, True, "Time")
    time_dimension = routing.GetDimensionOrDie("Time")

    distance_callback_index = routing.RegisterTransitCallback(node_distance)
    routing.AddDimension(distance_callback_index, 0, 1_000_000_000, True, "Distance")
    distance_dimension = routing.GetDimensionOrDie("Distance")

    items = sorted({n["item"] for n in pending})
    for item in items:
        def demand_callback(index, item=item):
            data = node_data.get(manager.IndexToNode(index), {})
            if data.get("item") != item:
                return 0
            return data["qty"] if data["type"] == "pickup" else -data["qty"]

        demand_index = routing.RegisterUnaryTransitCallback(demand_callback)
        capacities = [max(0, _capacity(v, item)) for v in volunteers]
        routing.AddDimensionWithVehicleCapacity(demand_index, 0, capacities, True,
                                               f"Load_{item}")

    max_priority_penalty = len(pending) + 1
    for need in pending:
        options = pairs_by_need[need["id"]]
        if not options:
            continue
        priority = _priority(need)
        penalty = max_priority_penalty ** priority * 100_000
        drop_indices = []
        previous_volunteer = old_assignments.get(need["id"])
        previous_index = vehicle_ids.index(previous_volunteer) if previous_volunteer in vehicle_ids else None
        if (previous_index is not None and volunteers[previous_index].get("available", True)
                and (need["id"], previous_volunteer) not in declined):
            allowed_vehicles = [previous_index]
        else:
            allowed_vehicles = [index for index, volunteer_id in enumerate(vehicle_ids)
                                if volunteers[index].get("available", True)
                                and (need["id"], volunteer_id) not in declined]
        for pickup_node, drop_node in options:
            pickup_index = manager.NodeToIndex(pickup_node)
            drop_index = manager.NodeToIndex(drop_node)
            if not allowed_vehicles:
                routing.AddDisjunction([pickup_index], 0)
                routing.AddDisjunction([drop_index], 0)
                continue
            routing.VehicleVar(pickup_index).SetValues([-1, *allowed_vehicles])
            routing.VehicleVar(drop_index).SetValues([-1, *allowed_vehicles])
            routing.AddDisjunction([pickup_index], 0)
            routing.AddPickupAndDelivery(pickup_index, drop_index)
            routing_solver.Add(routing.VehicleVar(pickup_index)
                               == routing.VehicleVar(drop_index))
            routing_solver.Add(routing.ActiveVar(pickup_index)
                               == routing.ActiveVar(drop_index))
            routing_solver.Add(time_dimension.CumulVar(pickup_index)
                               <= time_dimension.CumulVar(drop_index))
            if priority >= 4:
                time_dimension.CumulVar(drop_index).SetMax(
                    URGENT_DEADLINES_MINUTES[priority] * 60)
            drop_indices.append(drop_index)
        if drop_indices:
            routing.AddDisjunction(drop_indices, penalty, 1)

    for (centre_id, item), pickup_nodes in pairs_by_centre_item.items():
        centre = next(c for c in centres if c["id"] == centre_id)
        stock = _stock(centre, item, totals)
        routing_solver.Add(sum(routing.ActiveVar(manager.NodeToIndex(node))
                               * node_data[node]["qty"] for node in pickup_nodes) <= stock)

    parameters = pywrapcp.DefaultRoutingSearchParameters()
    parameters.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    parameters.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    parameters.time_limit.seconds = max(1, int(time_limit_seconds))
    solution = routing.SolveWithParameters(parameters)
    for need in pending:
        need.update(status="open", volunteer_id=None)
        need.pop("route_id", None)
        need.pop("route_order", None)

    if solution is None:
        state["routes"] = []
        state["route_metrics"] = {"served": 0, "unserved": len(pending),
                                  "distance_metres": 0, "average_wait_minutes": 0}
        return state

    routes = []
    for vehicle_index, volunteer in enumerate(volunteers):
        index = routing.Start(vehicle_index)
        stops = [{"type": "start", "lat": volunteer["lat"], "lng": volunteer["lng"],
                  "arrival_minute": 0}]
        order = 0
        while not routing.IsEnd(index):
            node = manager.IndexToNode(index)
            data = node_data.get(node)
            if data:
                order += 1
                arrival = solution.Value(time_dimension.CumulVar(index)) // 60
                stop = {**data, "lat": locations[node]["lat"], "lng": locations[node]["lng"],
                        "arrival_minute": arrival, "order": order}
                stops.append(stop)
                if data["type"] == "drop":
                    need = next(n for n in pending if n["id"] == data["need_id"])
                    previous_status = old_statuses[need["id"]]
                    previous_volunteer = old_assignments.get(need["id"])
                    if (previous_status in ("accepted", "en_route")
                            and previous_volunteer == volunteer["id"]):
                        status = previous_status
                    else:
                        status = "assigned"
                        if previous_volunteer != volunteer["id"]:
                            note = (f"Reassigned from {previous_volunteer} to {volunteer['id']}"
                                    if previous_volunteer else f"Assigned to {volunteer['id']}")
                            record_need_status(need, status, "dispatch", note)
                    need.update(status=status, volunteer_id=volunteer["id"],
                                route_id=volunteer["id"], route_order=order)
            index = solution.Value(routing.NextVar(index))
        if order:
            end_index = routing.End(vehicle_index)
            distance_metres = solution.Value(distance_dimension.CumulVar(end_index))
            duration_seconds = solution.Value(time_dimension.CumulVar(end_index))
            geometry = _road_geometry(stops)
            routes.append({"volunteer_id": volunteer["id"], "stops": stops,
                           "geometry": geometry,
                           "distance_metres": distance_metres,
                           "duration_minutes": round(duration_seconds / 60, 1)})

    state["routes"] = routes
    drop_stops = [stop for route in routes for stop in route["stops"]
                  if stop["type"] == "drop"]
    urgent_stops = [stop for stop in drop_stops if stop["priority"] >= 4]
    state["route_metrics"] = {
        "served": sum(n["status"] == "assigned" for n in pending),
        "unserved": sum(n["status"] == "open" for n in pending),
        "distance_metres": sum(route["distance_metres"] for route in routes),
        "average_wait_minutes": round(
            sum(stop["arrival_minute"] for stop in drop_stops) / max(1, len(drop_stops)), 1),
        "urgent_average_wait_minutes": round(
            sum(stop["arrival_minute"] for stop in urgent_stops) / max(1, len(urgent_stops)), 1),
        "urgent_on_time": sum(
            stop["arrival_minute"] <= URGENT_DEADLINES_MINUTES[stop["priority"]]
            for stop in urgent_stops),
    }
    return state


def storm(state):
    """Add 15 urgent sample requests and call in backup volunteers."""
    import random
    if len(state["needs"]) + 15 > 100:
        raise ValueError("too many needs")
    def point():
        return {"lat": 26.278 + random.uniform(-0.018, 0.018),
                "lng": 73.018 + random.uniform(-0.022, 0.022)}
    known = {v["id"] for v in state["volunteers"]}
    for i in range(1, 5):
        if f"s{i}" not in known:
            state["volunteers"].append({"id": f"s{i}", "name": f"Sample backup {i}",
                **point(), "capacities": {"default": 50}, "available": True})
    for i in range(15):
        state["needs"].append({"id": f"n{len(state['needs']) + 1}", **point(),
            "item": random.choice(["blanket", "sweater", "socks", "jacket"]),
            "qty": random.randint(3, 8), "priority": 5 if i < 4 else 4,
            "status": "open", "volunteer_id": None})
