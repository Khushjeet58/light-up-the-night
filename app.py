import json, math
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from ortools.sat.python import cp_model

with open("state.json") as f:
    state = json.load(f)
declined = set()  # (need_id, volunteer_id)

MAX_JOBS = 3  # active jobs per volunteer

def solve():
    """Assign as many open needs as possible, keeping total distance low."""
    open_needs = [n for n in state["needs"] if n["status"] == "open"]
    model, pick = cp_model.CpModel(), {}
    for n in open_needs:
        for v in state["volunteers"]:
            if (n["id"], v["id"]) not in declined:
                pick[n["id"], v["id"]] = model.new_bool_var(f"{n['id']}_{v['id']}")
        model.add_at_most_one(x for (nid, _), x in pick.items() if nid == n["id"])
    for v in state["volunteers"]:
        busy = sum(n["status"] == "assigned" and n["volunteer_id"] == v["id"]
                   for n in state["needs"])
        model.add(sum(x for (_, vid), x in pick.items() if vid == v["id"])
                  <= max(0, MAX_JOBS - busy))
    needs = {n["id"]: n for n in open_needs}
    people = {v["id"]: v for v in state["volunteers"]}
    def metres(nid, vid):
        n, v = needs[nid], people[vid]
        return int(111_000 * math.dist((n["lat"], n["lng"]), (v["lat"], v["lng"])))
    # Each assignment is worth far more than any trip inside the city costs.
    model.maximize(sum((1_000_000 - metres(*key)) * x for key, x in pick.items()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 5
    if solver.solve(model) in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for (nid, vid), x in pick.items():
            if solver.value(x):
                needs[nid].update(status="assigned", volunteer_id=vid)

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
                lat, lng = float(data["lat"]), float(data["lng"])
                if not item or not 0 < qty <= 500:
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                return self.send_error(400)
            state["needs"].append({"id": f"n{len(needs) + 1}", "lat": lat, "lng": lng,
                "item": item, "qty": qty, "status": "open", "volunteer_id": None})
            solve()
        elif parts == ["solve"]:
            solve()
        elif len(parts) == 3 and parts[1] in needs:
            need = needs[parts[1]]
            if parts[::2] == ["needs", "deliver"]:
                need["status"] = "delivered"
            elif parts[::2] == ["assignments", "cancel"] and need["status"] == "assigned":
                declined.add((need["id"], need["volunteer_id"]))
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
