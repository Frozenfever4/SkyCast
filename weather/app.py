import os
import sqlite3
import hashlib
from flask import (
    Flask, render_template, request, redirect, url_for, session, g, flash
)
import requests
from datetime import datetime

# ---------------- CONFIG ----------------
app = Flask(__name__)
app.secret_key = "6cfb1e33442c6eba3999df2d797a7644c2661f55be73f1e7"
OPENWEATHER_API_KEY = "38ebd295ade59d67013f668bcb2eaf4a"
DB_PATH = "users.db"

# ---------------- DATABASE HELPERS ----------------
def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        need_init = not os.path.exists(DB_PATH)
        db = g._database = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
        if need_init:
            init_db_conn(db)
    return db

def init_db_conn(conn):
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            tier TEXT DEFAULT 'Registered',
            created_on TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS favourites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            city TEXT NOT NULL,
            added_on TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, city),
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    """)
    conn.commit()

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db:
        db.close()

# ensure DB exists
if not os.path.exists(DB_PATH):
    conn = sqlite3.connect(DB_PATH)
    init_db_conn(conn)
    conn.close()

# ---------------- UTIL ----------------
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode("utf-8")).hexdigest()

def query_user_by_email(email):
    db = get_db()
    cur = db.execute("SELECT * FROM users WHERE email = ?", (email.lower(),))
    return cur.fetchone()

def query_user_by_id(user_id):
    db = get_db()
    cur = db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    return cur.fetchone()

def get_favourites_for_user(user_id):
    db = get_db()
    cur = db.execute("SELECT city, added_on FROM favourites WHERE user_id = ? ORDER BY city COLLATE NOCASE", (user_id,))
    return cur.fetchall()

# ---------------- ROUTES ----------------
@app.route("/", methods=["GET", "POST"])
def login_signup():
    if request.method == "POST":
        action = request.form.get("action")
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        if not email or not password:
            flash("Please enter both email and password.", "error")
            return redirect(url_for("login_signup"))

        if action == "signup":
            name = (request.form.get("name") or "").strip()
            if not name:
                flash("Please enter your name for signup.", "error")
                return redirect(url_for("login_signup"))

            existing = query_user_by_email(email)
            if existing:
                flash("Email already registered. Please login.", "error")
                return redirect(url_for("login_signup"))

            pw_hash = hash_password(password)
            db = get_db()
            try:
                db.execute("INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)", (name, email, pw_hash))
                db.commit()
                flash("Account created. Please login.", "success")
                return redirect(url_for("login_signup"))
            except sqlite3.IntegrityError:
                flash("Signup failed; email may already exist.", "error")
                return redirect(url_for("login_signup"))

        elif action == "login":
            user = query_user_by_email(email)
            if user and user["password_hash"] == hash_password(password):
                session.clear()
                session["user_id"] = user["id"]
                session["name"] = user["name"]
                flash(f"Welcome back, {user['name']}!", "success")
                return redirect(url_for("home"))
            else:
                flash("Invalid credentials. Try again.", "error")
                return redirect(url_for("login_signup"))
        else:
            flash("Invalid action.", "error")
            return redirect(url_for("login_signup"))

    return render_template("login_signup.html")

@app.route("/home", methods=["GET", "POST"])
def home():
    if "user_id" not in session:
        return redirect(url_for("login_signup"))

    user = query_user_by_id(session["user_id"])
    favourites = get_favourites_for_user(session["user_id"])

    if request.method == "POST":
        city = (request.form.get("city") or "").strip()
        if not city:
            flash("Please enter a city name.", "error")
            return redirect(url_for("home"))
        return redirect(url_for("home", city=city))

    city = (request.args.get("city") or "").strip()
    weather = None
    error = None
    if city:
        try:
            url = "https://api.openweathermap.org/data/2.5/weather"
            params = {"q": city, "appid": OPENWEATHER_API_KEY, "units": "metric"}
            r = requests.get(url, params=params, timeout=8)
            if r.status_code == 200:
                data = r.json()
                weather = {
                    "city": data.get("name"),
                    "country": data.get("sys", {}).get("country"),
                    "description": data.get("weather", [{}])[0].get("description", "").title(),
                    "temp": data.get("main", {}).get("temp"),
                    "feels_like": data.get("main", {}).get("feels_like"),
                    "humidity": data.get("main", {}).get("humidity"),
                    "pressure": data.get("main", {}).get("pressure"),
                    "wind": data.get("wind", {}).get("speed"),
                    "icon": data.get("weather", [{}])[0].get("icon"),
                    "fetched_at": datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
                }
            else:
                msg = r.json().get("message", "Could not fetch weather.")
                error = f"Weather API: {msg}"
        except requests.RequestException:
            error = "Network error while fetching weather."

    return render_template("home.html", user=user, weather=weather, favourites=favourites, error=error)

@app.route("/about")
def about():
    user = query_user_by_id(session["user_id"]) if "user_id" in session else None
    return render_template("about.html", user=user)

@app.route("/favourites")
def favourites():
    if "user_id" not in session:
        return redirect(url_for("login_signup"))
    user = query_user_by_id(session["user_id"])
    favs = get_favourites_for_user(session["user_id"])
    return render_template("favourites.html", user=user, favourites=favs)

@app.route("/add_fav", methods=["POST"])
def add_fav():
    if "user_id" not in session:
        flash("Please login to add favourites.", "error")
        return redirect(url_for("login_signup"))
    city = (request.form.get("city") or "").strip()
    if not city:
        flash("City required.", "error")
        return redirect(url_for("home"))
    db = get_db()
    try:
        db.execute("INSERT OR IGNORE INTO favourites (user_id, city) VALUES (?, ?)", (session["user_id"], city))
        db.commit()
        flash(f"Added '{city}' to favourites.", "success")
    except Exception:
        flash("Could not add favourite.", "error")
    return redirect(url_for("home", city=city))

@app.route("/remove_fav", methods=["POST"])
def remove_fav():
    if "user_id" not in session:
        flash("Please login.", "error")
        return redirect(url_for("login_signup"))
    city = (request.form.get("city") or "").strip()
    if not city:
        flash("City required.", "error")
        return redirect(url_for("favourites"))
    db = get_db()
    db.execute("DELETE FROM favourites WHERE user_id = ? AND city = ?", (session["user_id"], city))
    db.commit()
    flash(f"Removed '{city}' from favourites.", "info")
    return redirect(url_for("favourites"))

@app.route("/payment")
def payment():
    if "user_id" not in session:
        return redirect(url_for("login_signup"))
    user = query_user_by_id(session["user_id"])
    return render_template("payment.html", user=user)

@app.route("/future_pred")
def future_pred():
    user = query_user_by_id(session["user_id"]) if "user_id" in session else None
    return render_template("future_pred.html", user=user)

@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("login_signup"))

@app.route("/api/favourites")
def api_favs():
    if "user_id" not in session:
        return {"error": "not logged in"}, 401
    favs = [r["city"] for r in get_favourites_for_user(session["user_id"])]
    return {"favourites": favs}

@app.route("/admin")
def admin_login():
    db = get_db()
    users = db.execute(
        "SELECT id, name, email, password_hash, tier, created_on FROM users ORDER BY id"
    ).fetchall()

    favourites = db.execute("""
        SELECT f.city, f.added_on, u.name AS user_name, u.email AS user_email
        FROM favourites f
        JOIN users u ON f.user_id = u.id
        ORDER BY f.added_on DESC
    """).fetchall()

    return render_template("admin.html", users=users, favourites=favourites)

# ---------------- MAIN ----------------
if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)
