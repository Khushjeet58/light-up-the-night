import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from aws.solver import (record_completed_stop, record_need_status,
                        solve as solve_routes, storm)

with open("state.json") as f:
    state = json.load(f)
state.setdefault("declined", [])
revision = 0

def solve():
    solve_routes(state)

class Handler(SimpleHTTPRequestHandler):
    def read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length)) if length else {}

    def send_state(self):
        etag = f'"{revision}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/state":
            return self.send_state()
        super().do_GET()

    def do_POST(self):
        global revision
        parts = self.path.strip("/").split("/")
        needs = {n["id"]: n for n in state["needs"]}
        replan = True
        if parts == ["needs"]:
            try:
                data = self.read_json_body()
                item, qty = str(data["item"]).strip()[:30], int(data["qty"])
                priority = int(data.get("priority", 2))
                lat, lng = float(data["lat"]), float(data["lng"])
                if (not item or not 0 < qty <= 500 or not 1 <= priority <= 5
                        or not -90 <= lat <= 90 or not -180 <= lng <= 180
                        or len(needs) >= 100):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                return self.send_error(400)
            need = {"id": f"n{len(needs) + 1}", "lat": lat, "lng": lng,
                "item": item, "qty": qty, "priority": priority,
                "reported_by": str(data.get("reported_by", "")).strip()[:60],
                "notes": str(data.get("notes", "")).strip()[:240],
                "status": "reported", "volunteer_id": None}
            record_need_status(need, "reported", need["reported_by"] or "shelter")
            state["needs"].append(need)
            replan = False
            solve()
        elif parts == ["storm"]:
            try:
                storm(state)
            except ValueError:
                return self.send_error(400)
            solve()
        elif parts == ["reset"]:
            with open("state.json") as f:
                fresh = json.load(f)
            state.clear()
            state.update(fresh, declined=[])
            solve()
        elif parts == ["solve"]:
            solve()
        elif len(parts) == 3 and parts[0] == "volunteers":
            volunteer = next((v for v in state["volunteers"] if v["id"] == parts[1]), None)
            if not volunteer or parts[2] not in ("dropout", "available"):
                return self.send_error(404)
            volunteer["available"] = parts[2] == "available"
            solve()
        elif len(parts) == 3 and parts[0] == "needs" and parts[1] in needs:
            need = needs[parts[1]]
            action = parts[2]
            try:
                data = self.read_json_body()
            except (TypeError, ValueError):
                return self.send_error(400)
            if action == "verify" and need["status"] == "reported":
                record_need_status(need, "open", "ngo")
            elif action == "reject" and need["status"] in ("reported", "open", "assigned"):
                reason = str(data.get("reason", "")).strip()[:240]
                if len(reason) < 3:
                    return self.send_error(400, "A rejection reason is required")
                record_need_status(need, "rejected", "ngo", reason)
                need["close_reason"] = reason
                need["volunteer_id"] = None
                need.pop("route_id", None)
                need.pop("route_order", None)
            elif action == "reopen" and need["status"] == "rejected":
                need.pop("close_reason", None)
                record_need_status(need, "open", "ngo", "Reopened for response")
            elif action in ("accept", "start", "deliver"):
                volunteer_id = str(data.get("volunteer_id", ""))
                expected = {"accept": "assigned", "start": "accepted", "deliver": "en_route"}[action]
                target = {"accept": "accepted", "start": "en_route", "deliver": "delivered"}[action]
                if need["status"] != expected or need.get("volunteer_id") != volunteer_id:
                    return self.send_error(409, "Assignment state changed")
                record_need_status(need, target, volunteer_id)
                if action == "deliver":
                    record_completed_stop(state, need)
                replan = False
            else:
                return self.send_error(409, "Invalid report transition")
        elif len(parts) == 3 and parts[0] == "assignments" and parts[1] in needs and parts[2] == "cancel":
            need = needs[parts[1]]
            if need["status"] not in ("assigned", "accepted"):
                return self.send_error(409, "Only unstarted assignments can be cancelled")
            state["declined"].append([need["id"], need["volunteer_id"]])
            record_need_status(need, "open", "ngo", "Assignment cancelled")
            need["volunteer_id"] = None
            need.pop("route_id", None)
            need.pop("route_order", None)
        else:
            return self.send_error(404)
        if replan:
            solve()
        revision += 1
        return self.send_state()

if __name__ == "__main__":
    solve()
    port = int(os.environ.get("PORT", "8000"))
    print(f"Open http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
