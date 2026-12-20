# Light Up the Night

**Light Up the Night** is a winter-relief coordination prototype for Jodhpur. It helps NGOs coordinate donation-centre pickups and deliveries of blankets and warm clothes to shelters. A routing optimizer plans volunteer routes while considering inventory, carrying capacity, route duration and urgent delivery deadlines.

**Live demo:** https://light-up-the-night.amplify.app  
**Repository:** https://github.com/Khushjeet58/light-up-the-night

> **Demo notice:** The public website is a read-only demonstration using synthetic sample data. Do not enter real recipient information or use it to coordinate actual relief operations.

## Features

- Three role-specific workspaces: Shelter, NGO and Volunteer.
- Map-based view of requests, volunteers, donation centres and planned routes.
- Route optimization across multiple volunteers and donation centres.
- Inventory, volunteer capacity, route-duration and urgent-deadline constraints.
- NGO review workflow to verify, reject, reopen and dispatch reported needs.
- Volunteer workflow to accept assignments, start deliveries and confirm completion.
- Replanning when a volunteer becomes unavailable, while preserving completed deliveries.
- Activity history and periodic state refresh for open workspaces.
- Local-only storm simulation that adds synthetic urgent requests and backup volunteers.
- Public, read-only demo login for all three workspaces.

## Demo access

Choose a workspace on the public demo login screen and use its sample credentials:

| Workspace | Username | Password |
|---|---|---|
| Shelter | `shelter.test` | `ShelterTest!2026` |
| NGO | `ngo.test` | `NgoTest!2026` |
| Volunteer | `volunteer.test` | `VolunteerTest!2026` |

These are demonstration identities, not production accounts. The public demo loads the checked-in `state.json`; actions are read-only and do not write to AWS. Localhost uses the same credentials but enables the interactive local test workflow.

Real Cognito access is separate and invite-only. A coordinator must create and approve each account, assign exactly one `Shelter`, `NGO` or `Volunteer` group, and enable the required authenticator-app MFA. Volunteer accounts also need the matching admin-managed `custom:volunteer_id` attribute.

## Architecture

```mermaid
flowchart LR
  U[Browser: MapLibre + deck.gl] --> A[AWS Amplify: static frontend]
  U -->|Cognito OAuth + MFA| C[Amazon Cognito]
  U -->|JWT| G[API Gateway authorizer]
  G --> L[AWS Lambda: Python + OR-Tools]
  L --> D[(Amazon DynamoDB)]
```

- **Frontend:** static HTML/JavaScript hosted by AWS Amplify; MapLibre and deck.gl render the map and visualizations.
- **Authentication:** Amazon Cognito OAuth authorization-code flow for approved production accounts.
- **API:** API Gateway validates Cognito JWTs; Lambda independently checks role membership and scopes returned data.
- **Optimizer:** Python and Google OR-Tools build pickup-and-delivery routes.
- **Persistence:** DynamoDB stores versioned state. Conditional writes prevent concurrent updates from silently overwriting one another.
- **Routing data:** OSRM supplies road-distance, travel-time and route-geometry data when reachable; the solver falls back to straight-line estimates if the routing service is unavailable.

## Benchmark

Run the reproducible benchmark from the `aws/` directory:

```bash
cd aws
python benchmark.py
```

The script generates one deterministic scenario (seed `2026`) with 50 requests, including 15 urgent requests, 8 volunteers and 3 donation centres. It compares the optimizer with a greedy nearest-volunteer baseline, validates the generated plan, then simulates a volunteer dropout and replans while checking that completed deliveries remain preserved.

The script prints the measured distance, service and wait-time metrics for that run. Results can vary if the scenario, solver settings or routing data are changed. This single-run script does not itself reproduce multi-scenario averages.

## Run locally

Requirements: Python 3.10 or newer and pip.

From the repository root (the directory containing `app.py`, `state.json` and `requirements.txt`):

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Then open http://localhost:8000.

The local role picker and demo credentials are for development only; they are not identity verification. The local server uses in-memory state, so restarting it resets changes to the checked-in sample state.

## Deploy

### Backend

The backend is deployed with AWS SAM. From the repository root:

```bash
cd aws
sam build
sam deploy --guided
```

Use the intended AWS account and region when deploying. Review the CloudFormation change set before executing it, especially for resources that already contain data. Do not delete or replace the DynamoDB table or Cognito user pool as part of a routine update.

The stack outputs include the API URL, Cognito user-pool ID, web client ID and hosted UI domain.

### Frontend

The Amplify build runs `scripts/build-amplify.mjs` and publishes the generated `dist/` directory. Configure these Amplify environment variables to match the backend stack outputs:

- `API_URL`
- `COGNITO_USER_POOL_ID`
- `COGNITO_USER_POOL_CLIENT_ID`
- `COGNITO_DOMAIN`

The build generates `dist/runtime-config.js` and includes the frontend, local demo authentication module and sample state. The Cognito callback and sign-out URLs in the user-pool client must exactly match the deployed frontend URL. Redeploy the frontend after changing its environment variables or build configuration.

## Limitations and responsible use

- The public Amplify demo is read-only and uses synthetic sample data. Its demo credentials do not authenticate to AWS or access the protected API.
- Animated volunteer markers are illustrative; they are not live GPS tracking.
- Road routing depends on the public OSRM demo service by default. A production deployment should use a maintained routing service with suitable availability and usage limits.
- Do not enter recipient names, phone numbers or other identifying information. Use approximate locations and landmarks until data-retention rules and a privacy review are in place.
- Operational use would also require monitoring, backups, verified shelter onboarding, partner NGO agreements and field-tested procedures.
- The local development server is a prototype and does not provide production-grade authentication or persistence.

## AI assistance

AI coding tools were used to assist with implementation, debugging and documentation. The project design, integration, testing and final review should be evaluated alongside the code in this repository.
