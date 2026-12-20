# Light Up the Night

Route planning for winter donation drives, shown on a live map of Jodhpur. Volunteers collect blankets and warm clothes from donation centres and deliver them where they are needed. When someone drops out, the plan is rebuilt.

**Live demo:** https://light-up-the-night-o9vtnk.amplify.app

This is a prototype. All requests, volunteers and centres are sample data.

## What it does

- Plans pickups and deliveries across several volunteers and donation centres
- Respects carrying capacity, centre stock, route time limits and urgent deadlines
- Replans when a volunteer drops out, keeping completed deliveries on record
- **Storm** adds 15 urgent sample requests and 4 backup volunteers at once in the local demo
- Shelter workspace: pin a need, set its priority and include shelter or landmark details
- NGO workspace: verify or reject reports before dispatch, record rejection reasons, reopen cases, review routes and volunteer availability
- Volunteer workspace: accept stops, start the route and confirm delivery; updates are timestamped in each report's activity history
- Verified needs are optimized; pending review reports never enter a route, and active volunteer progress is kept during replans
- Open workspaces synchronize changes every 15 seconds and refresh immediately when brought back into focus
- Synthetic storm reports are available only in the localhost demo; the authenticated AWS API intentionally does not expose this test action
- The first screen asks for a team, then Cognito sign-in must confirm that account's approved role group
- Accounts are invite-only and require TOTP MFA; coordinators assign exactly one Shelter, NGO or Volunteer group

## Architecture

```mermaid
flowchart LR
  U[Browser: MapLibre + deck.gl] --> A[AWS Amplify: static page]
  U -->|Cognito OAuth + MFA| C[Cognito user pool]
  U -->|JWT| G[API Gateway authorizer]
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
pip install -r requirements.txt
python app.py
```

Run these commands from the repository root (the folder containing `app.py`, `state.json` and `requirements.txt`). The local server serves the frontend and the sample state from that folder.

Open http://localhost:8000.

Localhost uses an explicitly labeled test-only role picker so the three workspaces can be previewed without a Cognito pool. It is not identity verification; deployed hosts do not have this bypass.

Local fake accounts for testing the login form:

| Workspace | Username | Password |
|---|---|---|
| Shelter | `shelter.test` | `ShelterTest!2026` |
| NGO | `ngo.test` | `NgoTest!2026` |
| Volunteer | `volunteer.test` | `VolunteerTest!2026` |

These accounts are implemented in `dev-auth.js`, which the Amplify build deliberately excludes. They only test the local gate and must never be treated as real credentials or copied into a production user pool.

## Deploy the backend

From the repository root:

```
cd aws
sam build
sam deploy --guided
```

After deployment, copy the stack outputs into the frontend configuration: set the API URL in the `const API` line of `index.html`, and set the Cognito user pool ID, web client ID and hosted UI domain in `COGNITO_CONFIG`. Do not commit credentials or private keys. The Cognito client ID and hosted UI domain are public application configuration, but they must match the deployed stack.

Deploy the frontend only after its Cognito configuration and API URL match the backend stack. The checked-in `amplify.jsonc` build specification publishes `index.html` and `auth.js` from `dist/`; configure the Amplify app to use that build specification.

## Configure authenticated access

Deploy the SAM stack before deploying the frontend. The HTTP API requires a Cognito JWT, and Lambda independently checks the role group on each request. The outputs include the user pool ID, web client ID and hosted UI domain; copy those values into `COGNITO_CONFIG` in `index.html`, along with the API URL.

The Amplify build must publish both `index.html` and `auth.js`. The checked-in `amplify.jsonc` does this with `mkdir -p dist && cp index.html auth.js dist/`; update any existing hosted build setting to match before deploying the frontend.

Self-signup is disabled. A coordinator must create each user in Cognito, verify their affiliation, and add exactly one group: `Shelter`, `NGO` or `Volunteer`. For a Volunteer account, set the admin-managed `custom:volunteer_id` attribute to the matching volunteer record. The pool requires authenticator-app MFA. The selected role on the first screen is only a request; Cognito group membership decides access.

The Shelter API response contains only reports created by that authenticated account. A Volunteer response contains only the assigned volunteer's route and reports. NGO accounts can see and manage the shared dispatch state.

## Limitations

- Road distances, travel times and map paths use OSRM via `OSRM_BASE_URL` (defaults to the public OSRM demo server); if routing is unreachable, the planner falls back to straight-line distances and paths
- Moving dots are an animation, not live volunteer tracking
- The public Amplify demo is a prototype and is not proof that the Cognito-protected SAM backend is deployed or connected. The frontend's Cognito configuration is intentionally blank in source control until the target stack is configured; do not use the demo or its public API for operational or identifying data
- Do not enter recipient names, phone numbers or other identifying details. Use approximate locations and landmarks until retention rules and a privacy review are in place
- A real deployment also needs a maintained routing service, monitoring/backups, shelter verification procedures and a partner NGO operating agreement

## AI assistance

AI coding tools were used to help build this project.
