# Chess Tournament Manager

A **Flask + SQLite** app for a **single round-robin** event: dark UI inspired by [Chess.com Events](https://www.chess.com/events), **Berger pairings**, a **crosstable** by round, and **admin-only** schedule/result entry.

## Setup

1. **Python 3.10+** recommended.

2. Virtual environment (optional):

   ```bash
   cd /path/to/exp
   python3 -m venv .venv
   source .venv/bin/activate   # Windows: .venv\Scripts\activate
   ```

3. Dependencies:

   ```bash
   pip install -r requirements.txt
   ```

## Run

```bash
flask --app app run --debug
```

Open **http://127.0.0.1:5000**. LAN: add `--host=0.0.0.0`.

## Workflow

1. Open **Organizer login** in the page footer (or go to `/login`). Default password: `admin123` (override with `ADMIN_PASSWORD`).
2. Open **`/admin`** (Admin panel in the nav when logged in). Add **all** players (optional **profile picture URL** per player — HTTPS URL, `/static/…` path, or a filename under the app’s `static/` folder).
3. Click **Generate tournament** on the admin page — full round-robin (Berger), `n−1` rounds if even players, `n` rounds with byes if odd. Colors stored as `white_player` / `black_player`; `color_info` is JSON metadata.
4. Enter results from **Matches** or from **Standings** (pending `·` cells, admin only).
5. **Clear schedule** (admin panel) removes all pairings and results.

**Public** navbar: **Standings** and **Matches** only. **Home** is linked from the logo/title. There is no admin UI on the home page.

## Database

- `players(id, name, image_url)` — `image_url` optional
- `matches(id, round_number, white_player, black_player, result, color_info)` — `result` is `NULL` until played; then `1-0` (white wins), `0-1`, or `0.5-0.5`.

Legacy databases with `player_a` / `player_b` are migrated automatically on startup.

## Scoring

Win = **1**, draw = **½**, loss = **0**. Standings: points, then wins, then name.

## Security

```bash
export FLASK_SECRET_KEY="a-long-random-string"
export ADMIN_PASSWORD="a-strong-password"
```

Use HTTPS in production and configure secure session cookies for Flask when behind TLS.
