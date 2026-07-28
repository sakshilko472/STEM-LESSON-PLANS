# STEM Lesson Plan Generator

Two pieces:

- `backend/` — FastAPI server. Holds the Anthropic API key server-side and exposes
  the endpoints the frontend calls over the network.
- `frontend/index.html` — the form UI. Talks only to your backend URL; never touches
  the Anthropic API or your API key directly.

## Run the backend

```
cd backend
pip install -r requirements.txt
cp .env.example .env
# edit .env and paste your real ANTHROPIC_API_KEY
uvicorn main:app --reload
```

This starts the API at `http://localhost:8000`. Visit `http://localhost:8000/health`
to confirm it's up.

## Run the frontend

Just open `frontend/index.html` in a browser (double-click it, or serve the folder
with any static file server). At the top of the page there's a **Backend URL** field —
point it at your running backend (`http://localhost:8000` by default, or your deployed
backend's URL once you host it somewhere). It's remembered in the browser for next time.
There's also an **Access key** field, which only matters once you set `APP_ACCESS_KEY`
on the backend (see "Deploying" below) — leave it blank for local use.

## Endpoints

- `GET /index` — returns `subjects_by_grade` (grades 1–12) and the local `topics`
  index, used as a fast first paint for the Grade → Subject → Chapter dropdowns
  before any live search runs.
- `POST /subjects-search` *(access-key gated)* — `{ grade, medium, book_title }` →
  live web search against ncert.nic.in / epathshala for that grade's current subject
  list; results are appended to the local list, marked 🔎.
- `POST /chapters-search` *(access-key gated)* — `{ grade, subject, medium, book_title }`
  → live web search for that book's current chapter list. Runs automatically whenever
  a grade/subject has no local chapter data.
- `POST /generate-lesson-plan` *(access-key gated)* — the full form payload (subject,
  grade, chapter, topic, batch, difficulty, values, sections, attachments, etc.) →
  returns the generated lesson plan JSON.

"Access-key gated" endpoints check the `X-App-Key` header against `APP_ACCESS_KEY`
**only if that environment variable is set**. Unset (the default for local dev), they're
open — nothing to configure until you deploy publicly.

## Extending the local index

`backend/data/index_data.json` has full subject lists for grades 1–12, plus a local
chapter list for Class 3 Maths (1 sample) and Class 6–8 Science (147 entries) — this
is only used as a fast path for the Chapter dropdown; every other grade/subject
combination falls through to the live NCERT search automatically. The `topic` field
in each entry isn't used by the UI anymore (the Topic dropdown is now a generic
"Topic 1, Topic 2, ..." list), but `chapterName` is still useful — add more entries
in the same shape to extend which chapters load instantly instead of via live search.

## Deploying (a real, shareable link)

GitHub only stores your code — it doesn't run the Python backend. You need two
separate free services: **GitHub Pages** for the static frontend, and **Render**
for the backend (it needs to stay running and hold your API key).

### 1. Make the repo public
GitHub Pages on a free personal account only works with public repos (Pro/Team/
Enterprise support private Pages). This is safe here — `.env` is gitignored, so your
real API key was never committed; only `.env.example` (no real secret) is tracked.
Double check with `git status` / by browsing the repo on GitHub if you're unsure.
Settings → General → Danger Zone → Change visibility → Public.

### 2. Publish the frontend with GitHub Pages
This repo includes `.github/workflows/pages.yml`, which publishes just the
`frontend/` folder (not `backend/`) on every push to `main`.
1. On GitHub: **Settings → Pages → Build and deployment → Source → GitHub Actions.**
2. Push (or re-push) to `main` if you haven't already — this triggers the workflow.
3. Check the **Actions** tab for a green checkmark, then back in **Settings → Pages**
   you'll see your live URL: `https://<your-username>.github.io/stem-lesson-plans/`.

### 3. Deploy the backend on Render
1. Sign up at [render.com](https://render.com) and connect your GitHub account.
2. **New → Web Service →** pick your `stem-lesson-plans` repo.
3. Settings:
   - **Root directory:** `backend`
   - **Build command:** `pip install -r requirements.txt`
   - **Start command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
4. Under **Environment**, add:
   - `ANTHROPIC_API_KEY` = your real key
   - `APP_ACCESS_KEY` = any long random string you make up (this is what stops
     strangers from using your live link and spending your API credits)
5. Deploy. You'll get a URL like `https://stem-lesson-plans.onrender.com`. Visit
   `<that-url>/health` to confirm it's live.
6. Render's free tier spins the service down after 15 minutes idle — the first
   request after a quiet spell takes 30–60 seconds to wake back up. That's normal.

### 4. Connect them
Open your GitHub Pages URL, paste the Render URL into **Backend URL**, and paste the
`APP_ACCESS_KEY` value into **Access key**. The status dot should turn green
("Connected"). Both fields are remembered per-browser after that.

### 5. Tighten CORS (recommended)
In `backend/main.py`, change:
```python
allow_origins=["*"],
```
to:
```python
allow_origins=["https://<your-username>.github.io"],
```
Commit and push — Render redeploys automatically on every push to `main`.

**Anyone with the Pages link can now open the app.** The access key stops them from
generating plans (which cost API credits) without it, but the page itself is public.
If you need to hand the key out to your team, send it separately from the link
(e.g. a Slack DM, not the same email as the URL).

