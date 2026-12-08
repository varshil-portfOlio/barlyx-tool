# BARLYX CLIENT TOOL — v2.2

A local-first client prospecting workspace for discovering business websites, managing leads, auditing public websites/Instagram screenshots, preparing proposals and researching keywords.

## Start on Kali Linux / Ubuntu / WSL

```bash
chmod +x start.sh
./start.sh
```

The launcher creates an isolated `.venv`, installs dependencies, creates `.env` from `.env.example` when needed, and starts the FastAPI app. Open the local URL printed in the terminal. The compatibility command `python app.py` also works after dependencies are installed.

If Kali says `venv` is unavailable:

```bash
sudo apt update && sudo apt install python3-venv python3-full -y
```

## Integrations

Edit `.env` locally and restart the app:

- `GEMINI_API_KEY` or `OPENAI_API_KEY`: AI audits and proposal drafts.
- `TAVILY_API_KEY`: live business website discovery for Lead Finder and Auto Acquisition.
- `GOOGLE_CSE_API_KEY` and `GOOGLE_CSE_ID`: Google Scraper option in Lead Finder, powered by the official Google Programmable Search JSON API. Create a Programmable Search Engine and enable the Custom Search JSON API in Google Cloud. Google API quotas/billing may apply.
- `KEYWORDS_EVERYWHERE_API_KEY`: optional keyword research (volume, CPC, advertiser competition and trends).
- `SMTP_*`: email sending for individually reviewed and approved proposals.
- `IMAP_*`: optional inbox reply checks.

Never share `.env`, commit it to Git, or paste API keys into chat. The supplied `.env.example` contains placeholders only.

## Keywords Everywhere module

Open **SEO Intelligence**, enter keywords, choose a country and currency, then run research manually. The app requests up to 100 keywords per call from the official Keywords Everywhere REST API. The provider response includes keyword metrics and credit usage. Keyword lookups consume account credits; no automatic keyword calls run in the background.

## Lead discovery safeguards

Lead Finder can use Google Programmable Search JSON API or Tavily results. Auto Acquisition uses Tavily results and filter obvious social networks, directories, editorial/blog/article paths and other non-business result types. Search results are still candidates, not verified companies; check each website before saving or contacting it. This filter cannot guarantee every result is a genuine business website.

## Existing features

- Lead database, CSV import/export and pipeline statuses
- Public website audit and Instagram screenshot audit
- AI proposal generation, review and individually confirmed email sending
- Email suppression list, meetings, analytics, activity history and PDF audit export
- Optional Playwright public Instagram screenshot capture
- SQLite database under `data/`

## Important limitations

The app does not access private Instagram profiles or bypass login walls. Instagram screenshots are not guaranteed for every public profile. Website audits assess public page text and metadata; they are not a full performance, accessibility, conversion or visual design audit. Public email extraction is best-effort and will not find an email for every business. Auto email sending remains disabled by default. Verify every prospect and all outreach claims and follow applicable privacy and marketing rules.

## Data and backups

The local database is `data/client_acquisition.db`. Back up the `data/` folder before replacing the project. This distribution excludes virtual environments and private `.env` credentials; dependencies are reinstalled by `start.sh`.
