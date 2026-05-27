## google-timeline-travel-report

Generate days/trips spent **outside home country** from Google Maps Timeline export.

### Why
For paperwork (residence permit, visa, tax, etc.) you often must list **dates + countries visited** over past years. Script reduces work: you manually verify only flagged dates, not every date.

### Input
- `timeline.json` (Google Maps Timeline export). Keep private. Do **not** commit.

### Export `timeline.json`

Google may store Timeline on-device. Export from Google Maps mobile app.

#### Android
1. Open **Google Maps**
2. Tap profile picture
3. Open **Your Timeline**
4. Open Timeline settings / menu
5. Tap **Export Timeline data**
6. Save file (usually `timeline.json` or archive containing it)

#### iOS
1. Open **Google Maps**
2. Tap profile picture
3. Open **Your Timeline**
4. Settings / menu
5. Tap **Export Timeline data**
6. Save to Files app

### Quick start

```bash
python3 analyze_timeline_outside_poland.py --home-country PL --start-date 2022-04-21
```

### Outputs
- `outside_home_days.csv` / `.md`
- `outside_home_trips.csv` / `.md`
- `outside_home_trips_report.csv` / `.md`
- `outside_home_intervals.csv` (audit trail)

### Arguments
- `--home-country`: ISO2 code (ex: `PL`, `DE`, `US`)
- `--start-date`: `YYYY-MM-DD` (Europe/Warsaw midnight)

### Accuracy notes
Country polygons + Timeline signals imperfect (border areas, transit, GPS jumps). Treat output as candidate list; do manual verification for important submissions.
