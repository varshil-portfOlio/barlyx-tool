# Changelog

## Automated acquisition update
- Added Auto Acquisition dashboard panel and backend workflow endpoint.
- Added public business email extraction from discovered company websites.
- Added Google-indexed Instagram profile discovery and optional Playwright screenshot capture for accessible public pages.
- Added AI Instagram audit based on captured evidence and grounded first-touch email drafts.
- Added opt-in SMTP auto-send gate (`AUTO_SEND_EMAIL=false` by default) with suppression-list checks.
- Added IMAP reply detection and dashboard inbox events.
- Added optional recurring worker controlled by environment settings.
- Added setup notes and platform/access limitations.

Existing dashboard sections and database workflow are retained.


## v2.2.0
- Added Google Scraper provider option to Lead Finder using the official Google Programmable Search JSON API.
- Added Google configuration status to Settings / health endpoint.
- Preserved Tavily as an alternative provider.
- Google requires `GOOGLE_CSE_API_KEY` and `GOOGLE_CSE_ID`; no credentials are bundled.
