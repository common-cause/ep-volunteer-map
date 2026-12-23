# Scheduled Scripts — EP Volunteer Map

*Last verified: 2026-12-23 (job config and latest run read from Civis). Last end-to-end publish: 2026-10-31.*

## Workflows

### Twice-daily Sheet → opportunities.json sync
- **Civis name:** EP Volunteer Map Sync (job `370504796`), standalone container job (no workflow)
- **Schedule:** Daily at 07:00 and 15:00 ET (America/New_York)
- **Steps:** sync_opportunities.sh

## Scripts

### sync_opportunities.sh
- **Type:** Scheduled (via Twice-daily Sheet → opportunities.json sync, step 1)
- **Civis job name:** EP Volunteer Map Sync (`370504796`)
- **Source script:** `civis/sync_opportunities.sh` (version-controlled job body)
- **APIs:** Google Sheets API (60 reads/min/user; 2 reads per run), GitHub API (5000 requests/hr/authenticated PAT)
- **Description:** Runs `python app/scripts/sync_opportunities.py --push`. Reads the `Opportunities` tab of the source Google Sheet (by name; the first tab is `Read me`), validates rows, drops rows whose `ends` date has passed (Eastern), and writes `data/opportunities.json`. Publishes to `main` via the GitHub contents API (`ccef_connections.GitHubConnector`, deploy PAT; no local git push) only when the content hash differs from the file in the fresh clone. GitHub Actions deploys the JSON to Pages on push. Exits 3 without publishing if a required column header is missing, so a renamed header can't blank the map.

#### Civis configuration

| Field | Value |
|---|---|
| Source repo | `common-cause/ep-volunteer-map` |
| Branch | `main` |
| Docker image | `civisanalytics/datascience-python:8.5.0` |
| Command | `bash app/civis/sync_opportunities.sh` |
| Resources | cpu 512m, memory 1024 MB, disk 1 GB |
| Failure email | rkerth@commoncause.org |

The job is **GitHub-backed**: Civis clones the repo into `app/` and runs the
stub command above. Setup/run steps live in the version-controlled
`civis/sync_opportunities.sh`; edit and push to change them, never edit the
body in the Civis UI. Credentials/env the job must provide (see the
`sync_opportunities.py` docstring):

| Param | Bound to |
|---|---|
| `GOOGLE_SHEETS_CREDENTIALS` | credential 39363 (fleet Sheets service account, shared with Dynamic Action Map) |
| `EP_VOLUNTEER_MAP_GITHUB_PAT` | credential 39693 "EP Volunteer Map Github PAT" |
| `GOOGLE_SHEET_ID` | string param (value lives in Civis and the local `.env`, not here) |

`GITHUB_REPO` and `GOOGLE_SHEET_TAB` default correctly and need not be set.

- **PAT:** fine-grained, resource owner common-cause, this repo only,
  **Contents: Read and write** (read-only fails the push with a 403,
  "Resource not accessible by personal access token"). **Expires
  2026-12-24**. To renew: `civis_rotate_credential` on 39693, plus the meta `.env`.
- **What the expiry breaks.** Nothing at first. The job uses the PAT only when
  the content differs from what's on `main`, so while the Sheet is unchanged
  every run still ends green with "No content change". The first change that
  would alter the page (a Sheet edit; no live row has an `ends` date) makes the
  GitHub call fail with a 401. That run fails and mails the address above, and so
  does each one after it. The page keeps its last good list. Hand `git push`es
  and the Pages deploy don't use this PAT. **So green runs don't prove the PAT works.**
- **To pause the job:** `civis_set_schedule(job_id=370504796, unschedule=True)`,
  or in the Civis UI open job 370504796 and turn its schedule off. **To
  resume:** `civis_set_schedule(job_id=370504796, hours="7,15")`, then
  check that `civis_job(370504796)` reads `daily 07:00, 15:00 America/New_York`.
- **Setup gaps in the civis MCP (2026-09-25):** `civis_create_job` binds only
  credential ids, so `GOOGLE_SHEET_ID` was set with the civis Python client
  (`scripts.patch_containers`, then read back). Re-creating the job would need
  the same.

## On-Demand Scripts

None. Preview locally with `python scripts/sync_opportunities.py --dry-run`.
