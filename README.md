# Light Up the Night

Route planning for winter donation drives, shown on a live map of Jodhpur. Volunteers collect blankets and warm clothes from donation centres and deliver them where they are needed. When someone drops out, the plan is rebuilt.

**Live demo:** https://light-up-the-night-o9vtnk.amplify.app

This is a prototype. All requests, volunteers and centres are sample data.

## What it does

- Plans pickups and deliveries across several volunteers and donation centres
- Respects carrying capacity, centre stock, route time limits and urgent deadlines
- Replans when a volunteer drops out, keeping completed deliveries on record
- **Storm** adds 15 urgent requests and 4 backup volunteers at once
- Shelter workspace: pin a need, set its priority and include shelter or landmark details
- NGO workspace: review open reports, routes and volunteer availability, then rebuild dispatch
- Volunteer workspace: select a volunteer, follow their route and confirm deliveries
- The role switch is a prototype workflow selector, not sign-in or access control

## Architecture

```mermaid
flowchart LR
  U[Browser: MapLibre + deck.gl] --> A[AWS Amplify: static page]
  U -->|HTTPS| G[API Gateway]
  G --> L[Lambda: Python + OR-Tools]
  L --> D[(DynamoDB)]
```

Writes to DynamoDB are versioned, so two simultaneous changes cannot silently overwrite each other. The Lambda runs as a container image, and AWS SAM deploys the backend.

## Results

Simulated across 20 random scenarios, each with 50 requests (15 urgent), 8 volunteers and 3 centres.

| Measure | Result against nearest-person dispatch |
|---|---|
| Planned distance | 48.8% less on average, 36.7% in the worst case |
| Urgent wait | 11.4 minutes **longer** on average, 33.8 in the worst case |
| Urgent deadlines | 300 of 300 urgent requests served on time |

The baseline handles urgent requests first and makes a separate pickup trip for every request. The optimiser combines trips to save distance, so urgent requests can wait longer while still meeting their deadlines (90 or 150 minutes).

To reproduce a single scenario, run `python benchmark.py` in `aws/`.

## Run locally

```
python -m venv .venv
source .venv/bin/activate
pip install ortools
python app.py
```

Open http://localhost:8000.

## Deploy the backend

```
cd aws
sam build
sam deploy --guided
```

Put the resulting API URL in the `const API` line of `index.html`, then deploy the page with Amplify.

## Limitations

- Road distances, travel times and map paths use OSRM via `OSRM_BASE_URL` (defaults to the public OSRM demo server); if routing is unreachable, the planner falls back to straight-line distances and paths
- Moving dots are an animation, not live volunteer tracking
- No sign-in: anyone with the API address can change or reset the data
- A real deployment needs verified requests, privacy protections and a partner NGO

## AI assistance

AI coding tools were used to help build this project.
