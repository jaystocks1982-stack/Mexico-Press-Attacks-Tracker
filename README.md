# Mexico Press Attacks Tracker

A personal, private database for tracking attacks against journalists in Mexico.
No SQL, no server, no account needed.

## How to run it

Double-click `index.html` — it opens in your default browser. That's it.

(Optional) To keep the window open while you work, right-click `index.html`
→ Open with → your browser.

## Where the data lives

Everything is stored **locally in your browser** (IndexedDB, with a
localStorage fallback), tied to this file. Nothing is uploaded anywhere.
Use the **Export JSON / Export CSV** buttons regularly to keep a backup copy
on your disk — that's your safety net.

## What you can do

- Add incidents: date, state, municipality, journalist, outlet, role,
  attack type, alleged perpetrator, verification status, source link, notes.
- Search and filter by text, year, state, and attack type.
- See overview charts: totals, killings, disappearances, last 12 months,
  by type / state / year.
- Edit or delete any record.
- Export to JSON or CSV; import a JSON backup (merges by record id).
- "Load 3 sample records" fills in examples when the database is empty —
  just delete them when you start entering real data.

## Privacy note

Because records about attacked journalists can be sensitive: keep the
backup files somewhere safe, and be careful about which browser profile
you use (a dedicated profile keeps this data separate from other browsing).
