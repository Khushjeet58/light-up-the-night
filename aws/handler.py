import base64, copy, json, os
import boto3
from solver import (WorkflowConflict, record_completed_stop, record_need_status,
                    solve)

table = boto3.resource("dynamodb").Table(os.environ["TABLE"])


class AuthorizationError(Exception):
    pass


def _identity(event):
    claims = (event.get("requestContext", {}).get("authorizer", {})
              .get("jwt", {}).get("claims", {}))
    groups = claims.get("cognito:groups", [])
    if isinstance(groups, str):
        try:
            parsed_groups = json.loads(groups)
        except ValueError:
            parsed_groups = groups
        groups = parsed_groups if isinstance(parsed_groups, list) else [parsed_groups]
    roles = set(groups or []).intersection({"Shelter", "NGO", "Volunteer"})
    subject = claims.get("sub")
    if len(roles) != 1 or not subject:
        raise AuthorizationError("an approved account role is required")
    role = roles.pop()
    volunteer_id = claims.get("custom:volunteer_id")
    if role == "Volunteer" and not volunteer_id:
        raise AuthorizationError("volunteer account is missing its approved volunteer ID")
    return {"role": role, "sub": subject, "volunteer_id": volunteer_id,
            "actor": f"{role.lower()}-{subject[-6:]}"}


def _require_role(identity, *roles):
    if identity["role"] not in roles:
        raise AuthorizationError("this account cannot perform that action")


def _scoped_state(state, identity):
    role = identity["role"]
    if role == "NGO":
        return state
    scoped = copy.deepcopy(state)
    if role == "Shelter":
        scoped["needs"] = [need for need in state["needs"]
                           if need.get("created_by") == identity["sub"]]
        own_ids = {need["id"] for need in scoped["needs"]}
        scoped["routes"] = []
        scoped["volunteers"] = []
        scoped["donation_centres"] = []
        scoped["completed_stops"] = [stop for stop in state.get("completed_stops", [])
                                      if stop.get("need_id") in own_ids]
        scoped["declined"] = []
        scoped["route_metrics"] = {
            "served": sum(need.get("status") in ("assigned", "accepted", "en_route", "delivered")
                          for need in scoped["needs"]),
            "unserved": sum(need.get("status") in ("reported", "open")
                            for need in scoped["needs"]),
            "distance_metres": 0,
        }
        return scoped

    volunteer_id = identity["volunteer_id"]
    scoped["needs"] = [need for need in state["needs"]
                       if need.get("volunteer_id") == volunteer_id]
    scoped["routes"] = [route for route in state.get("routes", [])
                        if route.get("volunteer_id") == volunteer_id]
    scoped["volunteers"] = [volunteer for volunteer in state.get("volunteers", [])
                            if volunteer.get("id") == volunteer_id]
    centre_ids = {stop.get("centre_id") for route in scoped["routes"]
                  for stop in route.get("stops", []) if stop.get("type") == "pickup"}
    scoped["donation_centres"] = [centre for centre in state.get("donation_centres", [])
                                  if centre.get("id") in centre_ids]
    scoped["completed_stops"] = [stop for stop in state.get("completed_stops", [])
                                  if stop.get("volunteer_id") == volunteer_id]
    scoped["declined"] = []
    scoped["route_metrics"] = {
        "served": sum(need.get("status") in ("assigned", "accepted", "en_route")
                      for need in scoped["needs"]),
        "unserved": 0,
        "distance_metres": sum(route.get("distance_metres", 0) for route in scoped["routes"]),
    }
    return scoped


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
    try:
        save(state, 0)
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        return load()
    return state, 1

def save(state, version):
    # Fails if someone else saved first, so two taps cannot overwrite each other.
    table.put_item(
        Item={"pk": "state", "body": json.dumps(state), "version": version + 1},
        ConditionExpression="attribute_not_exists(pk) OR version = :v",
        ExpressionAttributeValues={":v": version})

def reply(code, data, headers=None):
    response_headers = {"Content-Type": "application/json"}
    response_headers.update(headers or {})
    return {"statusCode": code, "headers": response_headers,
            "body": json.dumps(data)}


def _body(event):
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw)
    return json.loads(raw) if raw else {}


def change(state, parts, event, identity):
    needs = {n["id"]: n for n in state["needs"]}
    replan = True
    if parts == ["needs"]:
        _require_role(identity, "Shelter")
        data = _body(event)
        item, qty = str(data["item"]).strip()[:30], int(data["qty"])
        priority = int(data.get("priority", 2))
        lat, lng = float(data["lat"]), float(data["lng"])
        if (not item or not 0 < qty <= 500 or not 1 <= priority <= 5
                or not -90 <= lat <= 90 or not -180 <= lng <= 180 or len(needs) >= 100):
            raise ValueError
        need = {"id": f"n{len(needs) + 1}", "lat": lat, "lng": lng,
            "item": item, "qty": qty, "priority": priority,
            "reported_by": str(data.get("reported_by", "")).strip()[:60],
            "notes": str(data.get("notes", "")).strip()[:240],
            "created_by": identity["sub"],
            "status": "reported", "volunteer_id": None}
        record_need_status(need, "reported", identity["actor"])
        state["needs"].append(need)
        replan = False
    elif len(parts) == 3 and parts[0] == "volunteers" and parts[2] in ("dropout", "available"):
        _require_role(identity, "NGO", "Volunteer")
        if (identity["role"] == "Volunteer"
            and parts[1] != identity["volunteer_id"]):
            raise AuthorizationError("volunteers can only update their own shift")
        volunteer = next((v for v in state["volunteers"] if v["id"] == parts[1]), None)
        if not volunteer:
            raise KeyError(parts[1])
        volunteer["available"] = parts[2] == "available"
    elif len(parts) == 3 and parts[0] == "needs" and parts[1] in needs:
        need = needs[parts[1]]
        action = parts[2]
        data = _body(event)
        if action in ("verify", "reject", "reopen"):
            _require_role(identity, "NGO")
        elif action in ("accept", "start", "deliver"):
            _require_role(identity, "Volunteer")
        else:
            raise WorkflowConflict("invalid report transition")
        if action == "verify" and need["status"] == "reported":
            record_need_status(need, "open", identity["actor"])
        elif action == "reject" and need["status"] in ("reported", "open", "assigned"):
            reason = str(data.get("reason", "")).strip()[:240]
            if len(reason) < 3:
                raise ValueError("a rejection reason is required")
            record_need_status(need, "rejected", identity["actor"], reason)
            need["close_reason"] = reason
            need["volunteer_id"] = None
            need.pop("route_id", None)
            need.pop("route_order", None)
        elif action == "reopen" and need["status"] == "rejected":
            need.pop("close_reason", None)
            record_need_status(need, "open", identity["actor"], "Reopened for response")
        elif action in ("accept", "start", "deliver"):
            volunteer_id = identity["volunteer_id"]
            expected = {"accept": "assigned", "start": "accepted", "deliver": "en_route"}[action]
            target = {"accept": "accepted", "start": "en_route", "deliver": "delivered"}[action]
            if need["status"] != expected or need.get("volunteer_id") != volunteer_id:
                raise WorkflowConflict("assignment state changed")
            record_need_status(need, target, identity["actor"])
            if action == "deliver":
                record_completed_stop(state, need)
            replan = False
        else:
            raise WorkflowConflict("invalid report transition")
    elif len(parts) == 3 and parts[0] == "assignments" and parts[1] in needs and parts[2] == "cancel":
        _require_role(identity, "NGO")
        need = needs[parts[1]]
        if need["status"] not in ("assigned", "accepted"):
            raise WorkflowConflict("only unstarted assignments can be cancelled")
        state["declined"].append([need["id"], need["volunteer_id"]])
        record_need_status(need, "open", identity["actor"], "Assignment cancelled")
        need["volunteer_id"] = None
        need.pop("route_id", None)
        need.pop("route_order", None)
    elif parts != ["solve"]:
        raise KeyError
    elif parts == ["solve"]:
        _require_role(identity, "NGO")
    if replan:
        solve(state)

def handler(event, context):
    method = event["requestContext"]["http"]["method"]
    parts = event["rawPath"].strip("/").split("/")
    try:
        identity = _identity(event)
    except AuthorizationError as error:
        return reply(403, {"error": str(error)})
    state, version = load()
    etag = f'"{version}"'
    request_headers = {key.lower(): value for key, value in (event.get("headers") or {}).items()}
    response_headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if method == "GET":
        if request_headers.get("if-none-match") == etag:
            return {"statusCode": 304, "headers": response_headers, "body": ""}
        return reply(200, _scoped_state(state, identity), response_headers)
    if method == "POST":
        try:
            change(state, parts, event, identity)
        except AuthorizationError as error:
            return reply(403, {"error": str(error)})
        except WorkflowConflict as error:
            return reply(409, {"error": str(error)})
        except (KeyError, TypeError, ValueError):
            return reply(400, {"error": "bad request"})
        try:
            save(state, version)
        except table.meta.client.exceptions.ConditionalCheckFailedException:
            return reply(409, {"error": "try again"})
        version += 1
        response_headers["ETag"] = f'"{version}"'
    return reply(200, _scoped_state(state, identity), response_headers)
