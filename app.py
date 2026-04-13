"""
Chess Tournament Manager — Flask + SQLite.
Round-robin (Berger) schedule, crosstable standings, admin session.
Run: flask --app app run --debug
"""

import json
import os
import sqlite3
from collections import defaultdict
from functools import wraps

from flask import Flask, flash, g, redirect, render_template, request, session, url_for

DATABASE = os.path.join(os.path.dirname(__file__), "tournament.db")

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")
DEFAULT_ELO_RATING = 1200

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-change-in-production")


def is_admin():
    return bool(session.get("admin"))


@app.context_processor
def inject_template_globals():
    return {"is_admin": is_admin()}


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not is_admin():
            flash("Please log in as admin to access that page.", "error")
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def safe_redirect_path(candidate):
    if candidate and candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return None


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _migrate_legacy_matches(db):
    cur = db.execute("PRAGMA table_info(matches)")
    cols = {row[1] for row in cur.fetchall()}
    if "white_player" in cols:
        return
    db.executescript(
        """
        CREATE TABLE matches_migrated (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_number INTEGER NOT NULL DEFAULT 1,
            white_player INTEGER NOT NULL,
            black_player INTEGER NOT NULL,
            result TEXT,
            color_info TEXT,
            FOREIGN KEY (white_player) REFERENCES players(id),
            FOREIGN KEY (black_player) REFERENCES players(id)
        );
        INSERT INTO matches_migrated (id, round_number, white_player, black_player, result, color_info)
        SELECT id, 1, player_a, player_b, result, NULL FROM matches;
        DROP TABLE matches;
        ALTER TABLE matches_migrated RENAME TO matches;
        """
    )


def _ensure_color_info_column(db):
    cols = {row[1] for row in db.execute("PRAGMA table_info(matches)")}
    if "color_info" not in cols:
        db.execute("ALTER TABLE matches ADD COLUMN color_info TEXT")


def _ensure_image_url_column(db):
    cols = {row[1] for row in db.execute("PRAGMA table_info(players)")}
    if "image_url" not in cols:
        db.execute("ALTER TABLE players ADD COLUMN image_url TEXT")


def _ensure_rating_column(db):
    cols = {row[1] for row in db.execute("PRAGMA table_info(players)")}
    if "rating" not in cols:
        # DEFAULT must be a constant in SQLite ALTER TABLE
        db.execute(
            "ALTER TABLE players ADD COLUMN rating INTEGER DEFAULT %d"
            % DEFAULT_ELO_RATING
        )
        db.execute(
            "UPDATE players SET rating = ? WHERE rating IS NULL",
            (DEFAULT_ELO_RATING,),
        )


def parse_elo_rating(form_value):
    """Parse rating from form; empty or invalid → default 1200."""
    if form_value is None:
        return DEFAULT_ELO_RATING
    s = str(form_value).strip()
    if not s:
        return DEFAULT_ELO_RATING
    try:
        r = int(s)
        if r < 0:
            return DEFAULT_ELO_RATING
        return min(r, 99999)
    except (TypeError, ValueError):
        return DEFAULT_ELO_RATING


def player_rating_value(raw_rating):
    """Normalize DB value to int for display."""
    if raw_rating is None:
        return DEFAULT_ELO_RATING
    try:
        return int(raw_rating)
    except (TypeError, ValueError):
        return DEFAULT_ELO_RATING


def init_db():
    db = sqlite3.connect(DATABASE)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS players (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL
        );
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            player_a INTEGER NOT NULL,
            player_b INTEGER NOT NULL,
            result TEXT NOT NULL
        );
        """
    )
    db.commit()
    _migrate_legacy_matches(db)
    _ensure_color_info_column(db)
    _ensure_image_url_column(db)
    _ensure_rating_column(db)
    db.commit()
    db.close()


def player_initials(name):
    name = (name or "").strip()
    if not name:
        return "?"
    parts = name.split()
    if len(parts) >= 2:
        return (parts[0][0] + parts[-1][0]).upper()
    return name[:2].upper()


def berger_round_robin_pairs(player_ids):
    """
    Berger / circle method. Returns list of rounds; each round is a list of (white_id, black_id).
    Odd player count: one bye per round (no tuple for the bye).
    Colors chosen so each player tends toward equal whites (greedy per round).
    """
    ids = [pid for pid in player_ids if pid is not None]
    if len(ids) < 2:
        return []

    lst = list(ids)
    if len(lst) % 2 == 1:
        lst.append(None)
    n = len(lst)
    half = n // 2
    num_rounds = n - 1

    raw_rounds = []
    arr = list(lst)
    for _ in range(num_rounds):
        pairs = []
        for i in range(half):
            a, b = arr[i], arr[n - 1 - i]
            if a is not None and b is not None:
                pairs.append((a, b))
        raw_rounds.append(pairs)
        arr = [arr[0]] + [arr[-1]] + arr[1:-1]

    whites = defaultdict(int)
    colored = []
    for rnd in raw_rounds:
        round_pairs = []
        for p1, p2 in rnd:
            if whites[p1] <= whites[p2]:
                w, b = p1, p2
            else:
                w, b = p2, p1
            whites[w] += 1
            round_pairs.append((w, b))
        colored.append(round_pairs)
    return colored


@app.template_filter("chess_pts")
def chess_pts(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


@app.template_filter("avatar_src")
def avatar_src_filter(value):
    """Resolve profile image URL: http(s), site-root path, or filename under /static/."""
    if not value or not str(value).strip():
        return None
    s = str(value).strip()
    if s.startswith(("http://", "https://", "//")):
        return s
    if s.startswith("/"):
        return s
    from flask import url_for

    return url_for("static", filename=s)


def compute_leaderboard():
    db = get_db()
    players = db.execute(
        "SELECT id, name, image_url, rating FROM players ORDER BY name COLLATE NOCASE"
    ).fetchall()
    matches = db.execute(
        """
        SELECT white_player, black_player, result FROM matches
        WHERE result IS NOT NULL AND result != ''
        """
    ).fetchall()

    points = defaultdict(float)
    wins = defaultdict(int)
    draws = defaultdict(int)
    losses = defaultdict(int)

    for m in matches:
        w_id, b_id = m["white_player"], m["black_player"]
        r = m["result"]
        if r == "1-0":
            points[w_id] += 1.0
            wins[w_id] += 1
            losses[b_id] += 1
        elif r == "0-1":
            points[b_id] += 1.0
            wins[b_id] += 1
            losses[w_id] += 1
        elif r == "0.5-0.5":
            points[w_id] += 0.5
            points[b_id] += 0.5
            draws[w_id] += 1
            draws[b_id] += 1

    rows = []
    for p in players:
        pid = p["id"]
        rows.append(
            {
                "id": pid,
                "name": p["name"],
                "image_url": p["image_url"],
                "rating": player_rating_value(p["rating"]),
                "initials": player_initials(p["name"]),
                "points": points[pid],
                "wins": wins[pid],
                "draws": draws[pid],
                "losses": losses[pid],
            }
        )

    rows.sort(key=lambda x: (-x["points"], -x["wins"], x["name"].lower()))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def build_crosstable_cells(ordered_player_ids, name_by_id):
    """Map (player_id, round_num) -> display dict for crosstable."""
    db = get_db()
    matches = db.execute(
        """
        SELECT id, round_number, white_player, black_player, result
        FROM matches
        ORDER BY round_number, id
        """
    ).fetchall()

    cells = {}
    for m in matches:
        rnd = m["round_number"]
        w_id, b_id = m["white_player"], m["black_player"]
        res = m["result"]
        w_name = name_by_id.get(w_id, "?")
        b_name = name_by_id.get(b_id, "?")

        if not res:
            cells[(w_id, rnd)] = {
                "text": "·",
                "pending": True,
                "match_id": m["id"],
                "title": f"vs {b_name} (white) — pending",
            }
            cells[(b_id, rnd)] = {
                "text": "·",
                "pending": True,
                "match_id": m["id"],
                "title": f"vs {w_name} (black) — pending",
            }
            continue

        if res == "1-0":
            cells[(w_id, rnd)] = {
                "text": "1",
                "win": True,
                "title": f"vs {b_name} — won",
                "match_id": m["id"],
            }
            cells[(b_id, rnd)] = {
                "text": "0",
                "loss": True,
                "title": f"vs {w_name} — lost",
                "match_id": m["id"],
            }
        elif res == "0-1":
            cells[(w_id, rnd)] = {
                "text": "0",
                "loss": True,
                "title": f"vs {b_name} — lost",
                "match_id": m["id"],
            }
            cells[(b_id, rnd)] = {
                "text": "1",
                "win": True,
                "title": f"vs {w_name} — won",
                "match_id": m["id"],
            }
        else:
            cells[(w_id, rnd)] = {
                "text": "½",
                "draw": True,
                "title": f"vs {b_name} — draw",
                "match_id": m["id"],
            }
            cells[(b_id, rnd)] = {
                "text": "½",
                "draw": True,
                "title": f"vs {w_name} — draw",
                "match_id": m["id"],
            }

    # Byes: player has no cell for that round
    max_r = max((m["round_number"] for m in matches), default=0)
    for pid in ordered_player_ids:
        for rnd in range(1, max_r + 1):
            if (pid, rnd) not in cells:
                cells[(pid, rnd)] = {
                    "text": "—",
                    "bye": True,
                    "title": "Bye",
                }

    nested = {}
    for pid in ordered_player_ids:
        nested[pid] = {}
        for rnd in range(1, max_r + 1):
            nested[pid][rnd] = cells[(pid, rnd)]
    return nested, max_r


def result_label_for_match(result):
    if not result:
        return "Pending"
    return {
        "1-0": "1 – 0 (White wins)",
        "0-1": "0 – 1 (Black wins)",
        "0.5-0.5": "½ – ½ (Draw)",
    }.get(result, result)


@app.route("/")
def home():
    db = get_db()
    n_players = db.execute("SELECT COUNT(*) AS c FROM players").fetchone()["c"]
    n_matches = db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]
    return render_template(
        "index.html", n_players=n_players, n_matches=n_matches
    )


@app.route("/admin")
@admin_required
def admin_panel():
    db = get_db()
    n_players = db.execute("SELECT COUNT(*) AS c FROM players").fetchone()["c"]
    n_matches = db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]
    raw_players = db.execute(
        "SELECT id, name, image_url, rating FROM players ORDER BY name COLLATE NOCASE"
    ).fetchall()
    players = [
        {
            "id": r["id"],
            "name": r["name"],
            "image_url": r["image_url"],
            "rating": player_rating_value(r["rating"]),
        }
        for r in raw_players
    ]
    return render_template(
        "admin.html",
        n_players=n_players,
        n_matches=n_matches,
        players=players,
        schedule_active=n_matches > 0,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if is_admin():
        dest = safe_redirect_path(request.args.get("next"))
        return redirect(dest or url_for("admin_panel"))

    if request.method == "POST":
        password = request.form.get("password", "")
        if password == ADMIN_PASSWORD:
            session["admin"] = True
            flash("You are logged in as admin.", "success")
            dest = safe_redirect_path(request.form.get("next")) or safe_redirect_path(
                request.args.get("next")
            )
            return redirect(dest or url_for("admin_panel"))
        flash("Incorrect password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("admin", None)
    flash("You are logged out.", "success")
    return redirect(url_for("home"))


@app.route("/tournament/generate", methods=["POST"])
@admin_required
def generate_tournament():
    db = get_db()
    existing = db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]
    if existing:
        flash(
            "A schedule already exists. Clear the schedule first to generate a new one.",
            "error",
        )
        return redirect(url_for("admin_panel"))

    rows = db.execute("SELECT id FROM players ORDER BY id").fetchall()
    ids = [r["id"] for r in rows]
    if len(ids) < 2:
        flash("Need at least two players to generate a round robin.", "error")
        return redirect(url_for("admin_panel"))

    schedule = berger_round_robin_pairs(ids)
    for round_num, pairs in enumerate(schedule, start=1):
        for white_id, black_id in pairs:
            color_info = json.dumps(
                {"white": white_id, "black": black_id, "round": round_num},
                separators=(",", ":"),
            )
            db.execute(
                """
                INSERT INTO matches (round_number, white_player, black_player, result, color_info)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (round_num, white_id, black_id, color_info),
            )
    db.commit()
    n_rounds = len(schedule)
    flash(
        f"Generated {n_rounds}-round round robin ({len(ids)} players) with balanced colors.",
        "success",
    )
    return redirect(url_for("matches_list"))


@app.route("/tournament/clear", methods=["POST"])
@admin_required
def clear_tournament():
    db = get_db()
    db.execute("DELETE FROM matches")
    db.commit()
    flash("All scheduled matches were removed.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/reset-all", methods=["POST"])
@admin_required
def reset_all_data():
    db = get_db()
    db.execute("DELETE FROM matches")
    db.execute("DELETE FROM players")
    db.commit()
    flash("All players and match data have been removed. You can start a new tournament.", "success")
    return redirect(url_for("admin_panel"))


@app.route("/players/<int:player_id>/delete", methods=["POST"])
@admin_required
def delete_player(player_id):
    db = get_db()
    if db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]:
        flash(
            "Cannot delete players while a schedule exists. Clear the schedule first, or use “Reset all data”.",
            "error",
        )
        return redirect(url_for("admin_panel"))
    cur = db.execute("DELETE FROM players WHERE id = ?", (player_id,))
    db.commit()
    if cur.rowcount:
        flash("Player removed.", "success")
    else:
        flash("Player not found.", "error")
    return redirect(url_for("admin_panel"))


@app.route("/players/<int:player_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_player(player_id):
    db = get_db()
    row = db.execute(
        "SELECT id, name, image_url, rating FROM players WHERE id = ?", (player_id,)
    ).fetchone()
    if not row:
        flash("Player not found.", "error")
        return redirect(url_for("admin_panel"))

    player = {
        "id": row["id"],
        "name": row["name"],
        "image_url": row["image_url"],
        "rating": player_rating_value(row["rating"]),
    }

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Please enter a player name.", "error")
        else:
            image_url = (request.form.get("image_url") or "").strip() or None
            rating = parse_elo_rating(request.form.get("rating"))
            db.execute(
                "UPDATE players SET name = ?, image_url = ?, rating = ? WHERE id = ?",
                (name, image_url, rating, player_id),
            )
            db.commit()
            flash("Player updated.", "success")
            return redirect(url_for("admin_panel"))

    return render_template("edit_player.html", player=player)


@app.route("/matches")
def matches_list():
    db = get_db()
    raw = db.execute(
        """
        SELECT m.id, m.round_number, m.result,
               pw.name AS white_name, pb.name AS black_name,
               pw.rating AS white_rating, pb.rating AS black_rating
        FROM matches m
        JOIN players pw ON m.white_player = pw.id
        JOIN players pb ON m.black_player = pb.id
        ORDER BY m.round_number ASC, m.id ASC
        """
    ).fetchall()

    rounds_map = defaultdict(list)
    for row in raw:
        rounds_map[row["round_number"]].append(
            {
                "id": row["id"],
                "white_name": row["white_name"],
                "black_name": row["black_name"],
                "white_rating": player_rating_value(row["white_rating"]),
                "black_rating": player_rating_value(row["black_rating"]),
                "result_label": result_label_for_match(row["result"]),
                "pending": not row["result"],
            }
        )

    round_numbers = sorted(rounds_map.keys())
    rounds_data = [
        {"number": rn, "matches": rounds_map[rn]} for rn in round_numbers
    ]
    return render_template("matches.html", rounds_data=rounds_data)


@app.route("/matches/<int:match_id>/result", methods=["GET", "POST"])
@admin_required
def match_result(match_id):
    db = get_db()
    row = db.execute(
        """
        SELECT m.id, m.round_number, m.result, m.white_player, m.black_player,
               pw.name AS white_name, pb.name AS black_name
        FROM matches m
        JOIN players pw ON m.white_player = pw.id
        JOIN players pb ON m.black_player = pb.id
        WHERE m.id = ?
        """,
        (match_id,),
    ).fetchone()
    if not row:
        flash("Match not found.", "error")
        return redirect(url_for("matches_list"))

    if request.method == "POST":
        res = request.form.get("result", "")
        if res not in ("1-0", "0-1", "0.5-0.5"):
            flash("Choose a valid result.", "error")
        else:
            db.execute(
                "UPDATE matches SET result = ? WHERE id = ?", (res, match_id)
            )
            db.commit()
            flash("Result saved.", "success")
            return redirect(url_for("matches_list"))

    return render_template(
        "match_result.html",
        m=row,
        current_label=result_label_for_match(row["result"]) if row["result"] else None,
    )


@app.route("/players/add", methods=["GET", "POST"])
@admin_required
def add_player():
    db = get_db()
    n_matches = db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Please enter a player name.", "error")
        elif n_matches:
            flash(
                "Cannot add players while a tournament schedule exists. Clear the schedule first.",
                "error",
            )
        else:
            image_url = (request.form.get("image_url") or "").strip() or None
            rating = parse_elo_rating(request.form.get("rating"))
            db.execute(
                "INSERT INTO players (name, image_url, rating) VALUES (?, ?, ?)",
                (name, image_url, rating),
            )
            db.commit()
            flash(f"Added player: {name}", "success")
            return redirect(url_for("add_player"))

    return render_template("add_player.html", schedule_locked=n_matches > 0)


@app.route("/leaderboard")
def leaderboard():
    db = get_db()
    total_played = db.execute(
        "SELECT COUNT(*) AS c FROM matches WHERE result IS NOT NULL AND result != ''"
    ).fetchone()["c"]
    total_scheduled = db.execute("SELECT COUNT(*) AS c FROM matches").fetchone()["c"]

    rows = compute_leaderboard()
    name_by_id = {r["id"]: r["name"] for r in rows}
    ordered_ids = [r["id"] for r in rows]
    crosstable, max_round = build_crosstable_cells(ordered_ids, name_by_id)
    round_cols = list(range(1, max_round + 1))

    return render_template(
        "leaderboard.html",
        rows=rows,
        crosstable=crosstable,
        round_cols=round_cols,
        total_played=total_played,
        total_scheduled=total_scheduled,
    )


init_db()
