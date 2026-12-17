import json, math
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

with open("state.json") as f:
    state = json.load(f)
declined = set()  # (need_id, volunteer_id)

def solve():
    """Give each open need to the least busy, then nearest, volunteer."""
    for need in state["needs"]:
        if need["status"] != "open":
            continue
        options = [v for v in state["volunteers"] if (need["id"], v["id"]) not in declined]
        if not options:
            continue
        def cost(v):
            load = sum(n["status"] == "assigned" and n["volunteer_id"] == v["id"]
                       for n in state["needs"])
            return load, math.dist((v["lat"], v["lng"]), (need["lat"], need["lng"]))
        need.update(status="assigned", volunteer_id=min(options, key=cost)["id"])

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
