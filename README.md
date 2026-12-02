# Nutritional Insights – Phase 3: Faster and Secure Cloud Dashboard

Cloud Computing (SAIT) · Project Phase 3 · Jayraj Sinh Gohil

Builds on [Phase 2](https://github.com/Jayraj-sinh/nutritional-insights-phase2). Phase 3 adds:

| Requirement | How it is done |
|---|---|
| Clean data only when the file changes | A **blob trigger** (`process_dataset`) runs when `datasets/All_Diets.csv` is uploaded or replaced. It cleans the data and saves `cleaned/All_Diets_clean.csv`. If the new upload is byte-for-byte identical (SHA-256 fingerprint), it skips. |
| Calculate results only when the file changes | The same trigger computes every chart and cluster result (overall and per diet) and stores them in **Cosmos DB**. Dashboard requests only do a point read (about 1 RU), never a recalculation. Every run is logged in a `meta` document (`/api/status`). |
| Search, filter, pagination | `/api/recipes` searches the cleaned CSV by keyword (all words, name or cuisine), diet type and cuisine, sorts by name or macros, and pages the results server-side. The CSV stays in memory and is only re-downloaded when its ETag changes. |
| Email/password login | `/api/auth/register` and `/api/auth/login`. Passwords are hashed with **bcrypt** (salted, cost 12); only the hash is stored. |
| Third-party login | **GitHub OAuth** (authorization-code flow with a signed `state` to stop CSRF). The GitHub access token is used once and never stored. |
| Encrypted database | User profiles are in Cosmos DB, which encrypts all data at rest. The Function App reaches Cosmos DB with its **managed identity**, so no database key exists in code or settings. |
| Login-gated dashboard | Every data endpoint checks a signed JWT (8-hour expiry). The dashboard shows a login/register screen first, then the user's name and a **Logout** button at the top right. |

## Architecture
```
Browser ─► Static Web App (frontend/) ── login, then fetch with Bearer token ──► Function App (backend/)
                                                                                   │  /api/auth/*  /api/insights  /api/clusters
                                                                                   │  /api/recipes /api/status    /api/health
                    upload All_Diets.csv                                           │
Blob Storage  datasets/ ──(blob trigger: clean + calculate ONCE)──► Cosmos DB  results (precomputed) + users (bcrypt hashes)
              cleaned/  ◄── cleaned CSV (for search) ─────────────┘
```

## Live links
| Item | URL |
|---|---|
| Dashboard | https://gentle-moss-01ce80a1e.5.azurestaticapps.net |
| API | https://diet-insights-p3-jg1201.azurewebsites.net/api (every data endpoint needs a login) |

## Repository
```
backend/
  function_app.py   blob trigger + HTTP endpoints (auth, insights, clusters, recipes, status)
  analysis.py       cleaning, chart results, clustering, search + pagination
  auth.py           bcrypt hashing, JWT, input validation, OAuth state
  store.py          Cosmos DB (managed identity) and Blob Storage access
  tests/            17 unit tests, incl. "blob trigger processes once and skips unchanged"
frontend/           login screen + dashboard (HTML/CSS/JS, Chart.js)
data/               All_Diets_v1.csv (original), All_Diets_v2.csv (demo version), and v1/ v2/ copies named All_Diets.csv
docs/VIDEO_SCRIPT.md  step-by-step script for the presentation video
scripts/deploy-azure.sh   provisions and deploys everything from Azure Cloud Shell
```

## Deploy
The Function App and storage are in Canada Central. Cosmos DB ended up in West US 2: Canada Central had no Cosmos DB capacity at deploy time, so the script tries the next region the Azure for Students policy allows.

From Azure Cloud Shell:
```bash
git clone https://github.com/Jayraj-sinh/nutritional-insights-phase3 && cd nutritional-insights-phase3
bash scripts/deploy-azure.sh
```
Then create a GitHub OAuth App (GitHub → Settings → Developer settings → OAuth Apps) with the callback URL the script prints, and add `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET` to the Function App's environment variables.

## Demo: processing happens once per file change
```bash
# upload version 2 -> run #2 appears in Processing History, charts gain the "pescatarian" diet
az storage blob upload -c datasets -n All_Diets.csv -f data/All_Diets_v2.csv --overwrite --connection-string "$CONN"
```
Refresh the dashboard as often as you like: the run number and "Results computed" time do not change, and every request shows "served from Cosmos DB".
