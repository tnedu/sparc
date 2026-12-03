# SPARC Retrospective - 2026-12-03

## Retrospective Metadata

- Date: 2026-12-03
- Project: SPARC - Staff Planning and Resource Control
- Milestone / Session: Intermittent UAT 502 diagnostics
- Participants: Bryan Haddock and Codex acting as SPARC engineering partner
- Related files:
  - `frontend/src/lib/api.ts`
  - `frontend/package.json`
  - `frontend/public/app-version.json`
  - `docs/deployment.md`

## Session Summary

- Bryan and Florie reported intermittent 502 Bad Gateway HTML rendered inside the SPARC shell.
- UAT app-version and health endpoints returned HTTP 200 during investigation. Unauthenticated report and dashboard API calls returned the expected 401, indicating those routes were reachable at that time.
- This workspace has no Azure CLI login or Kubernetes context, so UAT ingress/container logs cannot be read here. The screenshot does not include a request path or event timestamp, which prevents exact log correlation.
- Frontend API failures now replace raw HTML for 5xx errors with the HTTP status, API path, UTC timestamp, and a gateway request reference if available. Network failures receive a similar path/time diagnostic.
- Updated deployment documentation and bumped root/frontend interface versions to `0.1.82` / `0.1.118`.

## Handoff

- Next time the error appears, capture the diagnostic message and its UTC time. DevOps can correlate that with ingress and container logs. Do not share passwords, cookies, authorization headers, or a raw HAR file.
- A UAT deployment is required before users see the improved diagnostic. Local build/test and GitHub push remain pending.
