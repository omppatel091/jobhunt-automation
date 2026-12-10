# JobHunt — Automated India Job Search Workflow

Automated hybrid pipeline for **0–3 years** opportunities strictly targeting:
1. **QA / SDET / Test Automation Engineer**
2. **AI / ML Engineer**
3. **Software & Technical Roles Requiring Chemical Engineering Knowledge** (Process Simulation, Digital Twin, SCADA/DCS, Industrial AI, Cheminformatics, Chemical/Energy PSUs & R&D Labs)

*(Generic IT Software Engineer / SDE web-dev roles are filtered out unless they require Chemical Engineering.)*

## Quick Setup

1. Activate the virtual environment:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```
2. Copy `.env.example` to `.env` and fill in your **Email SMTP** (`SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_TO`) and **Google Sheets** (`GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_SHEET_ID`) credentials (plus optional `ADZUNA_APP_ID`/`ADZUNA_APP_KEY`).
3. Update `profile/master_resume.md` and `config/profile.yaml` with your real projects, skills, and GATE status.
4. Sign in once to login-gated portals (saved locally in `data/browser_profile/`):
   ```powershell
   jobhunt login naukri
   jobhunt login apna
   jobhunt login linkedin
   jobhunt login indeed
   jobhunt login foundit
   jobhunt login hirist
   jobhunt login instahyre
   jobhunt login cutshort
   jobhunt login wellfound
   jobhunt login glassdoor
   jobhunt login shine
   jobhunt login timesjobs
   jobhunt login internshala
   ```

## Daily Usage

```powershell
# 1. Fetch & filter jobs across all tiers (or add --no-browser for fast headless API/Govt run)
jobhunt fetch --tier all

# 2. Generate daily digest + CSV exports (add --send-email --sync-sheets if using .env credentials)
jobhunt report

# 3. Check upcoming Govt/PSU deadlines
jobhunt deadlines --days 7
```

## Cloud Schedule (GitHub Actions — No PC Needed)

[daily_jobhunt.yml](.github/workflows/daily_jobhunt.yml) runs automatically every day at **8:30 AM IST (`03:00 UTC`)**:

1. Create a **private** GitHub repository and push this folder (`main` branch).
2. In your GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**, add:
   - `SMTP_USER`: `om.p.patel091@gmail.com`
   - `SMTP_PASSWORD`: your 16-character Gmail App Password
   - `EMAIL_TO`: `om.p.patel091@gmail.com`
   *(Optional: `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, `RAPIDAPI_KEY`, `SERPAPI_KEY`)*
3. Open the **Actions** tab → **Daily JobHunt Pipeline** → click **Run workflow** once to test.
4. Disable the local Windows Task (`schtasks /Change /TN "JobHuntDaily830AM" /DISABLE`) so you don't receive duplicate emails when your PC is on.
