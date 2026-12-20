import base64, json, os
import boto3
from solver import record_completed_stop, solve, storm

table = boto3.resource("dynamodb").Table(os.environ["TABLE"])

def load():
    item = table.get_item(Key={"pk": "state"}, ConsistentRead=True).get("Item")
    with open("state.json") as f:
        defaults = json.load(f)
    if item:
        state, version = json.loads(item["body"]), int(item["version"])
        needs_route_migration = "routes" not in state
        state.setdefault("donation_centres", defaults.get("donation_centres", []))
        default_volunteers = {v["id"]: v for v in defaults.get("volunteers", [])}
        for volunteer in state.get("volunteers", []):
            default = default_volunteers.get(volunteer["id"], {})
            volunteer.setdefault("capacities", default.get("capacities", {}))
            volunteer.setdefault("available", True)
        state.setdefault("routes", [])
        state.setdefault("completed_stops", [])
        state.setdefault("declined", [])
        if needs_route_migration:
            solve(state)
        return state, version
    state = defaults
    state["declined"] = []
    solve(state)
    return state, 0

def save(state, version):
    # Fails if someone else saved first, so two taps cannot overwrite each other.
    table.put_item(
        Item={"pk": "state", "body": json.dumps(state), "version": version + 1},
        ConditionExpression="attribute_not_exists(pk) OR version = :v",
        ExpressionAttributeValues={":v": version})

def reply(code, data):
    return {"statusCode": code, "headers": {"Content-Type": "application/json"},
            "body": json.dumps(data)}

def change(state, parts, event):
    needs = {n["id"]: n for n in state["needs"]}
    if parts == ["needs"]:
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw)
        data = json.loads(raw)
        item, qty = str(data["item"]).strip()[:30], int(data["qty"])
        priority = int(data.get("priority", 2))
        lat, lng = float(data["lat"]), float(data["lng"])
        if (not item or not 0 < qty <= 500 or not 1 <= priority <= 5
                or not -90 <= lat <= 90 or not -180 <= lng <= 180 or len(needs) >= 100):
            raise ValueError
        state["needs"].append({"id": f"n{len(needs) + 1}", "lat": lat, "lng": lng,
            "item": item, "qty": qty, "priority": priority,
            "reported_by": str(data.get("reported_by", "")).strip()[:60],
            "notes": str(data.get("notes", "")).strip()[:240],
            "status": "open", "volunteer_id": None})
    elif len(parts) == 3 and parts[0] == "volunteers" and parts[2] in ("dropout", "available"):
        volunteer = next((v for v in state["volunteers"] if v["id"] == parts[1]), None)
        if not volunteer:
            raise KeyError(parts[1])
        volunteer["available"] = parts[2] == "available"
    elif len(parts) == 3 and parts[0] == "needs" and parts[2] == "deliver":
        need = needs[parts[1]]
        need["status"] = "delivered"
        record_completed_stop(state, need)
    elif len(parts) == 3 and parts[0] == "assignments" and parts[2] == "cancel":
        need = needs[parts[1]]
        if need["status"] != "assigned":
            raise ValueError
        state["declined"].append([need["id"], need["volunteer_id"]])
        need.update(status="open", volunteer_id=None)
    elif parts == ["storm"]:
        storm(state)
    elif parts == ["reset"]:
        with open("state.json") as f:
            fresh = json.load(f)
        state.clear()
        state.update(fresh)
    elif parts != ["solve"]:
        raise KeyError
    if parts[-1] != "deliver":
        solve(state)

def handler(event, context):
    method = event["requestContext"]["http"]["method"]
    parts = event["rawPath"].strip("/").split("/")
    state, version = load()
    if method == "POST":
        try:
            change(state, parts, event)
        except (KeyError, TypeError, ValueError):
            return reply(400, {"error": "bad request"})
        try:
            save(state, version)
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            return reply(409, {"error": "try again"})
    return reply(200, state)
