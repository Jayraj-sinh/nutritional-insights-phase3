# Project Phase 3 – Video Presentation Script

Jayraj Sinh Gohil · Cloud Computing (SAIT)

**Length:** about 10–12 minutes.
**Before recording:** open these tabs in a normal Chrome window:

1. The dashboard: https://gentle-moss-01ce80a1e.5.azurestaticapps.net
2. Azure portal → resource group **diet-analysis-p3-rg**
3. Azure portal → Function App **diet-insights-p3-jg1201** → **Log stream** (under Monitoring)
4. Azure portal → Cosmos DB account **diet-p3-cosmos-jg1201** → **Data Explorer**
5. Azure portal → storage account **dietp3jg1201** → Containers → **datasets**
6. GitHub repo: https://github.com/Jayraj-sinh/nutritional-insights-phase3 (open `backend/function_app.py`)

If you use the portal upload instead of Cloud Shell, download `data/v2/All_Diets.csv` from the repo first (it has the right file name).

---

## 1. Introduction (≈ 45 s)

**Show:** the resource group in the portal.

> "Hi, I'm Jayraj Sinh Gohil. This is Phase 3 of the Nutritional Insights project. In Phase 2, every dashboard request downloaded the CSV, cleaned it and recalculated the charts. In Phase 3 I made two big changes. First, performance: the data is cleaned and the results are calculated only once, when the file changes. Second, security: users must register or log in, with email and password or with GitHub.
>
> Everything runs in one resource group: a storage account for the raw and cleaned CSV, a serverless Cosmos DB database for the cached results and the user accounts, the Function App, and the Static Web App for the dashboard. Cosmos DB is in West US 2 because Canada Central had no Cosmos capacity when I deployed, so the deploy script tries the next allowed region automatically."

---

## 2. Data cleaning and calculation only when the file changes (≈ 4 min) — rubric: Performance 20

**Show:** `backend/function_app.py` on GitHub, the `process_dataset` function at the top.

> "This is a blob trigger. Azure runs it automatically whenever `All_Diets.csv` in the `datasets` container is uploaded or replaced, and never otherwise.
>
> First it fingerprints the file with SHA-256. If the content is identical to what was processed last time, it skips everything.
>
> Otherwise it does the data cleaning once: it converts the macro columns to numbers, fills missing values with the column mean, lower-cases diet and cuisine names, and removes duplicate rows. It saves the cleaned data as a second CSV in the `cleaned` container, which the recipe search uses.
>
> Then it calculates every result once: the bar chart, scatter plot, correlation heatmap, pie chart and k-means clusters, for all diets together and for each diet separately. Those 12 result documents go into Cosmos DB, together with a `meta` document that records each processing run."

**Show:** the `insights` endpoint lower in the same file (the `_cached` function).

> "The dashboard endpoints never clean or recalculate. They do a point read from Cosmos DB by ID, which costs about 1 request unit and takes a few milliseconds."

**Show:** Cosmos DB → Data Explorer → `nutrition` → `results` → open the `meta` item.

> "Here is the `meta` document. `processing_runs` is 1, with the time it ran, the file fingerprint, 7,806 rows uploaded, 7,801 after cleaning, and how long cleaning and calculation took."

**Show:** the dashboard. Point at the four cards at the top, then click **Processing History**.

> "The dashboard shows the same thing: results computed at this time, processing run #1. 'This request' shows it was served from Cosmos DB in a few milliseconds."

**Do:** refresh the dashboard 3–4 times and change the chart diet filter a couple of times.

> "I refresh several times and change the filter. Each request is served from Cosmos DB. The run number stays at 1 and the 'computed at' time doesn't change, because nothing is recalculated."

**Show:** the Log stream tab, then switch to **Cloud Shell** (the `>_` icon at the top of the portal) and run:

```bash
cd ~/nutritional-insights-phase3
CONN=$(az storage account show-connection-string -n dietp3jg1201 -g diet-analysis-p3-rg -o tsv)
az storage blob upload -c datasets -n All_Diets.csv -f data/All_Diets_v2.csv --overwrite --connection-string "$CONN" -o table
```

(Portal alternative: storage account → `datasets` → **Upload** → pick `data/v2/All_Diets.csv` from the repo → tick **Overwrite if files already exist**.)

> "Now I upload version 2 of the file. Version 2 adds a new diet type, pescatarian, with 25 recipes, and it has messy rows on purpose: mixed-case names, extra spaces, a missing value and three duplicates."

**Wait** until the log stream shows `BLOB TRIGGER: new version ... processing` and then `run #2 done` (it can take up to a minute).

> "The blob trigger picked it up: new version, processing. Run #2 is done: it cleaned 7,834 rows down to 7,826 and recalculated everything once."

**Show:** dashboard → refresh → **Processing History**.

> "The dashboard now shows run #2 with the new fingerprint. The pie chart has a new pescatarian slice, and there are 7,826 recipes. If I refresh again, it's still run #2. Every request after this comes from Cosmos DB."

**Optional (strong point):** run the same upload command again, with the file unchanged.

> "If I upload the exact same file again, the trigger sees the same fingerprint and skips. 'Uploads with identical content skipped' goes up to 1 and the run number stays at 2."

---

## 3. Registration, login and GitHub OAuth (≈ 3 min) — rubric: Data Security 30, Dashboard UI 10

**Show:** dashboard → click **Logout** (top right).

> "When I log out, the dashboard is hidden and only the login screen shows. Every data API also checks the login, so the data can't be loaded without signing in."

**Do:** Register tab → try a weak password like `abc` → show the error → then register with a real name, an email and a strong password.

> "Registration checks the name, a valid email, and a password of at least 8 characters with a letter and a number. When I register, the backend hashes the password with bcrypt, which adds a random salt with cost factor 12, and stores only the hash. Then it returns a signed JSON Web Token that expires after 8 hours. The browser sends this token with every request."

**Point at:** top right → "Signed in as <your name>" and **Logout**.

**Show:** Cosmos DB → `users` container → open your user.

> "This is my user in Cosmos DB. There is no password, only `password_hash`, a bcrypt hash starting with `$2b$12$`. Cosmos DB encrypts all data at rest. The Function App connects to Cosmos DB with a managed identity, so there isn't even a database key in the settings."

**Show:** (optional) Cosmos DB account → **Data Encryption** (or Overview → Security) to show encryption at rest.

**Do:** Logout → log in with the wrong password.

> "A wrong password gives a generic 'Incorrect email or password' message, so an attacker can't tell which emails are registered. Now with the right password, I'm back in."

**Do:** Logout → **Continue with GitHub** → authorize on GitHub → back on the dashboard.

> "For third-party login I used GitHub OAuth with the authorization-code flow. The button sends me to GitHub with our app's client ID and a signed, time-limited `state` value that blocks cross-site request forgery. After I approve, GitHub sends a one-time code to our Function App. The Function App exchanges it for an access token server-to-server, using the client secret stored in the app settings, so the secret never reaches the browser. It reads my GitHub name and email, creates or updates my user in Cosmos DB, and gives the dashboard its own token. The GitHub access token is used once and not stored."

**Point at:** top right → shows your GitHub name and avatar. **Show:** the GitHub user in the `users` container (provider `github`, no password hash).

---

## 4. Data interaction and pagination (≈ 2 min) — rubric: Data Interaction 20

**Show:** the "Filters and Data Interaction" section.

> "Users can explore the recipes in several ways."

**Do, in order:**
1. Type `chicken` → Search. *"Keyword search: every word must appear in the recipe name or cuisine. Matches are highlighted."*
2. Type `chicken salad`. *"Two words: both must match."*
3. Diet → **Keto**. *"Diet type filter, combined with the keyword."*
4. Cuisine → **Italian**. *"Cuisine filter."*
5. Sort → **Protein: high to low**. *"Sorting by any macro."*
6. **Reset**, then Diet → **Pescatarian**. *"These are the 25 new recipes from version 2."*
7. Click page **2**, **Next**, **Last »**, **« First**; change **25 per page**. *"Pagination is done on the server: the API returns only the page that is asked for, with the total count and number of pages. The cleaned CSV is kept in memory and only downloaded again when a new version exists."*
8. Search for something that doesn't exist, like `zzz`. *"An empty result shows a clear message."*

---

## 5. Closing (≈ 30 s)

> "To summarise: data cleaning and result calculation happen once per file change in a blob trigger, and every dashboard request is served from Cosmos DB. Users must register or log in, with email and password stored as a bcrypt hash in an encrypted database, or with GitHub OAuth. And users can search, filter, sort and page through the recipes. Thank you."
