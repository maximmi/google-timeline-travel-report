## What
Script parse Google Maps Timeline export (`timeline.json`). Output days + trips spent outside home country.

## Why
Paperwork (ex: residence permit / visa) often require list of dates and countries visited for last 5 years. Manual check day-by-day painful. Script produce candidate list; user still manually verify flagged dates only.

## Usage
1. Export Google Maps Timeline to `timeline.json` (keep local, do not commit).
2. Run:

```bash
python3 analyze_timeline_outside_poland.py --home-country PL --start-date 2022-04-21
```

Outputs:
- `outside_home_days.csv` + `.md`
- `outside_home_trips.csv` + `.md`
- `outside_home_trips_report.csv` + `.md`
- `outside_home_intervals.csv`

## Notes
- Uses offline country polygons (`countries.geojson` cache downloaded on first run).
- Borders/Timeline noise possible near borders, tunnels, ferries → always do manual verification for critical submissions.
