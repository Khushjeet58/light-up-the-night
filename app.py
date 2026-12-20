import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from aws.solver import record_completed_stop, solve as solve_routes, storm

with open("state.json") as f:
    state = json.load(f)
state.setdefault("declined", [])

def solve():
    solve_routes(state)

class Handler(SimpleHTTPRequestHandler):
    def send_state(self):
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/state":
            return self.send_state()
        super().do_GET()

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        needs = {n["id"]: n for n in state["needs"]}
        if parts == ["needs"]:
            try:
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                item, qty = str(data["item"]).strip()[:30], int(data["qty"])
                priority = int(data.get("priority", 2))
                lat, lng = float(data["lat"]), float(data["lng"])
                if (not item or not 0 < qty <= 500 or not 1 <= priority <= 5
                        or not -90 <= lat <= 90 or not -180 <= lng <= 180):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                return self.send_error(400)
            state["needs"].append({"id": f"n{len(needs) + 1}", "lat": lat, "lng": lng,
                "item": item, "qty": qty, "priority": priority,
                "reported_by": str(data.get("reported_by", "")).strip()[:60],
                "notes": str(data.get("notes", "")).strip()[:240],
                "status": "open", "volunteer_id": None})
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
        elif len(parts) == 3 and parts[1] in needs:
            need = needs[parts[1]]
            if parts[::2] == ["needs", "deliver"]:
                need["status"] = "delivered"
                record_completed_stop(state, need)
            elif parts[::2] == ["assignments", "cancel"] and need["status"] == "assigned":
                state["declined"].append([need["id"], need["volunteer_id"]])
                need.update(status="open", volunteer_id=None)
                solve()
            else:
                return self.send_error(400)
        else:
            return self.send_error(404)
        self.send_state()

solve()
print("Open http://localhost:8000")
ThreadingHTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
