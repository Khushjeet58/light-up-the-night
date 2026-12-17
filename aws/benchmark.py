import copy
import json
import random
import time

try:
    from .solver import (AVERAGE_SPEED_MPS, SERVICE_MINUTES, URGENT_DEADLINES_MINUTES,
                         _capacity, _distance_metres, _priority, solve)
except ImportError:
    from solver import (AVERAGE_SPEED_MPS, SERVICE_MINUTES, URGENT_DEADLINES_MINUTES,
                        _capacity, _distance_metres, _priority, solve)

ITEMS = ("blanket", "sweater", "socks", "jacket")
CENTRES = (
    {"id": "c1", "lat": 26.286, "lng": 73.012},
    {"id": "c2", "lat": 26.270, "lng": 73.040},
    {"id": "c3", "lat": 26.260, "lng": 72.999},
)


def make_scenario(seed=2026):
    randomizer = random.Random(seed)
    needs = []
    for index in range(50):
        needs.append({
            "id": f"storm-{index + 1}",
            "lat": 26.280 + randomizer.uniform(-0.022, 0.022),
            "lng": 73.020 + randomizer.uniform(-0.030, 0.030),
            "item": randomizer.choice(ITEMS),
            "qty": randomizer.randint(3, 10),
            "priority": 5 if index < 15 else 2,
            "status": "open",
            "volunteer_id": None,
        })

    centres = []
    for centre in CENTRES:
        centres.append({**centre, "stock": {item: 500 for item in ITEMS}})

    volunteers = []
    for index in range(8):
        volunteers.append({
            "id": f"v{index + 1}",
            "name": f"Volunteer {index + 1}",
            "lat": 26.280 + randomizer.uniform(-0.018, 0.018),
            "lng": 73.020 + randomizer.uniform(-0.024, 0.024),
            "capacities": {item: 24 for item in ITEMS},
            "max_route_minutes": 480,
            "available": True,
        })
    return {"needs": needs, "volunteers": volunteers, "donation_centres": centres,
            "declined": [], "routes": [], "completed_stops": []}


def nearest_person_metrics(state):
    """Greedy baseline: send the nearest feasible volunteer on one pickup/drop trip."""
    inventory = {centre["id"]: dict(centre.get("stock", {}))
                 for centre in state["donation_centres"]}
    people = []
    for volunteer in state["volunteers"]:
        people.append({"volunteer": volunteer,
                       "location": {"lat": volunteer["lat"], "lng": volunteer["lng"]},
                       "distance_metres": 0, "elapsed_seconds": 0, "waits": [],
                       "urgent_waits": []})

    served = set()
    needs = sorted(state["needs"], key=lambda need: (-_priority(need), need["id"]))
    for need in needs:
        if need.get("status") not in ("open", "assigned"):
            continue
        qty, item = int(need["qty"]), need["item"]
        candidates = sorted(people, key=lambda person: _distance_metres(person["location"], need))
        for person in candidates:
            volunteer = person["volunteer"]
            if not volunteer.get("available", True):
                continue
            capacity = volunteer.get("capacities", {}).get(item, 100)
            if qty > capacity:
                continue
            centres = [centre for centre in state["donation_centres"]
                       if inventory[centre["id"]].get(item, 0) >= qty]
            centres.sort(key=lambda centre: (
                _distance_metres(person["location"], centre)
                + _distance_metres(centre, need)))
            for centre in centres:
                trip_distance = (_distance_metres(person["location"], centre)
                                 + _distance_metres(centre, need))
                trip_seconds = int(trip_distance / AVERAGE_SPEED_MPS) + SERVICE_MINUTES * 120
                route_limit = int(volunteer.get("max_route_minutes", 480)) * 60
                if person["elapsed_seconds"] + trip_seconds > route_limit:
                    continue
                inventory[centre["id"]][item] -= qty
                person["location"] = {"lat": need["lat"], "lng": need["lng"]}
                person["distance_metres"] += trip_distance
                person["elapsed_seconds"] += trip_seconds
                wait = person["elapsed_seconds"] / 60
                person["waits"].append(wait)
                if _priority(need) >= 4:
                    person["urgent_waits"].append(wait)
                served.add(need["id"])
                break
            if need["id"] in served:
                break

    waits = [wait for person in people for wait in person["waits"]]
    urgent_waits = [wait for person in people for wait in person["urgent_waits"]]
    return {
        "served": len(served),
        "unserved": len(state["needs"]) - len(served),
        "urgent_served": sum(need["id"] in served and _priority(need) >= 4
                              for need in state["needs"]),
        "urgent_average_wait_minutes": round(
            sum(urgent_waits) / max(1, len(urgent_waits)), 1),
        "distance_km": round(sum(p["distance_metres"] for p in people) / 1000, 2),
        "average_wait_minutes": round(sum(waits) / max(1, len(waits)), 1),
    }


def run_benchmark(time_limit_seconds=5):
    state = make_scenario()
    baseline = nearest_person_metrics(state)
    started = time.perf_counter()
    solve(state, time_limit_seconds=time_limit_seconds)
    elapsed_seconds = time.perf_counter() - started
    validate_plan(state)
    optimized = state["route_metrics"]
    optimized_result = {
        "served": optimized["served"],
        "unserved": optimized["unserved"],
        "urgent_served": sum(n["status"] == "assigned" and _priority(n) >= 4
                              for n in state["needs"]),
        "urgent_average_wait_minutes": optimized["urgent_average_wait_minutes"],
        "urgent_on_time": optimized["urgent_on_time"],
        "distance_km": round(optimized["distance_metres"] / 1000, 2),
        "average_wait_minutes": optimized["average_wait_minutes"],
        "solver_seconds": round(elapsed_seconds, 2),
    }

    replan_state = copy.deepcopy(state)
    completed = [need for need in replan_state["needs"] if need["status"] == "assigned"][:3]
    for need in completed:
        need["status"] = "delivered"
    active_assignments = [need for need in replan_state["needs"]
                          if need["status"] == "assigned"]
    workload = {}
    for need in active_assignments:
        workload[need["volunteer_id"]] = workload.get(need["volunteer_id"], 0) + 1
    dropped_id = max(workload, key=workload.get) if workload else None
    old_assignments = {need["id"]: need["volunteer_id"] for need in active_assignments}
    if dropped_id:
        next(v for v in replan_state["volunteers"] if v["id"] == dropped_id)["available"] = False
        solve(replan_state, time_limit_seconds=time_limit_seconds)
        validate_plan(replan_state)
    fixed_deliveries = sum(
        need["status"] == "delivered"
        and any(need["id"] == done["id"]
                and need["volunteer_id"] == done["volunteer_id"] for done in completed)
        for need in replan_state["needs"])
    reassigned = sum(
        need["status"] == "assigned"
        and need["id"] in old_assignments
        and need["volunteer_id"] != old_assignments[need["id"]]
        for need in replan_state["needs"])
    dropout_result = {
        "dropped_volunteer": dropped_id,
        "fixed_deliveries_preserved": fixed_deliveries,
        "remaining_served": replan_state.get("route_metrics", {}).get("served", 0),
        "reassigned_needs": reassigned,
        "unserved": replan_state.get("route_metrics", {}).get("unserved", 0),
    }
    return {
        "scenario": {"needs": 50, "urgent_needs": 15, "volunteers": 8, "centres": 3},
        "nearest_person": baseline,
        "routing_optimizer": optimized_result,
        "dropout_replan": dropout_result,
        "distance_comparable": baseline["served"] == optimized_result["served"],
        "distance_reduction_percent": (round(
            100 * (baseline["distance_km"] - optimized_result["distance_km"])
            / max(0.01, baseline["distance_km"]), 1)
            if baseline["served"] == optimized_result["served"] else None),
        "average_wait_change_minutes": round(
            optimized_result["average_wait_minutes"] - baseline["average_wait_minutes"], 1),
        "urgent_average_wait_change_minutes": round(
            optimized_result["urgent_average_wait_minutes"]
            - baseline["urgent_average_wait_minutes"], 1),
    }


def validate_plan(state):
    volunteers = {v["id"]: v for v in state["volunteers"]}
    centres = {c["id"]: c for c in state["donation_centres"]}
    picked = {}
    dropped = {}
    stock_used = {}
    for route in state["routes"]:
        volunteer = volunteers[route["volunteer_id"]]
        if not volunteer.get("available", True):
            raise AssertionError("unavailable volunteer has an active route")
        if route["duration_minutes"] > volunteer.get("max_route_minutes", 480):
            raise AssertionError("route exceeds its time limit")
        load = {}
        last_arrival = 0
        for stop in route["stops"]:
            if stop["arrival_minute"] < last_arrival:
                raise AssertionError("route stop times are not ordered")
            last_arrival = stop["arrival_minute"]
            if stop["type"] == "pickup":
                key = (route["volunteer_id"], stop["need_id"])
                picked[key] = picked.get(key, 0) + 1
                load[stop["item"]] = load.get(stop["item"], 0) + stop["qty"]
                if load[stop["item"]] > _capacity(volunteer, stop["item"]):
                    raise AssertionError("route exceeds item capacity")
                stock_key = (stop["centre_id"], stop["item"])
                stock_used[stock_key] = stock_used.get(stock_key, 0) + stop["qty"]
            elif stop["type"] == "drop":
                key = (route["volunteer_id"], stop["need_id"])
                dropped[key] = dropped.get(key, 0) + 1
                if load.get(stop["item"], 0) < stop["qty"]:
                    raise AssertionError("drop occurs before sufficient pickup")
                load[stop["item"]] -= stop["qty"]
                if stop["priority"] >= 4 and stop["arrival_minute"] > URGENT_DEADLINES_MINUTES[
                        stop["priority"]]:
                    raise AssertionError("urgent request missed its deadline")
    for need in state["needs"]:
        if need["status"] == "assigned":
            key = (need["volunteer_id"], need["id"])
            if picked.get(key) != 1 or dropped.get(key) != 1:
                raise AssertionError("assigned need must have one pickup and one drop")
    for (centre_id, item), qty in stock_used.items():
        if qty > centres[centre_id]["stock"].get(item, 0):
            raise AssertionError("route plan exceeds donation-centre inventory")


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))