import os
import functools
from flask import Flask, render_template, request, redirect, url_for, session
from supabase import create_client, Client
from datetime import date, timedelta
from dotenv import load_dotenv

# Load .env, then fall back to .env.example (for container environments)
load_dotenv()
load_dotenv(".env.example", override=False)

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-in-production")


def get_supabase() -> Client:
    """Create a fresh Supabase client (safe across requests)."""
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_KEY must be set in .env")
    return create_client(url, key)


def get_db() -> Client:
    """Supabase client with the current user's JWT (for RLS)."""
    client = get_supabase()
    if "access_token" in session:
        client.postgrest.auth(session["access_token"])
    return client


def login_required(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        if "user" not in session:
            return redirect(url_for("index"))
        return f(*args, **kwargs)
    return decorated


# ── Auth routes ───────────────────────────────────────────────────────────────

@app.route("/")
def index():
    if "user" in session:
        return redirect(url_for("dashboard"))
    return render_template("landing.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if "user" in session:
            return redirect(url_for("dashboard"))
        return render_template("index.html")
    email    = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    try:
        resp = get_supabase().auth.sign_in_with_password({"email": email, "password": password})
        if resp.session:
            session["user"] = {
                "id":    resp.user.id,
                "email": resp.user.email,
                "name":  resp.user.user_metadata.get("name", email.split("@")[0]),
            }
            session["access_token"]  = resp.session.access_token
            session["refresh_token"] = resp.session.refresh_token
            return redirect(url_for("dashboard"))
    except Exception as e:
        msg = str(e)
        if "Invalid login credentials" in msg or "invalid_credentials" in msg:
            msg = "Incorrect email or password. If you just registered, confirm your email first (or ask your admin to disable email confirmation in Supabase)."
        elif "Email not confirmed" in msg:
            msg = "Please confirm your email address before logging in. Check your inbox for a confirmation link."
        return render_template("index.html", error=msg)
    return render_template("index.html", error="Login failed — check your credentials.")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        return render_template("register.html")

    name     = request.form.get("name", "").strip()
    email    = request.form.get("email", "").strip()
    password = request.form.get("password", "")

    try:
        sb = get_supabase()
        resp = sb.auth.sign_up({
            "email": email,
            "password": password,
            "options": {"data": {"name": name}},
        })
        if resp.user:
            # Try immediate login (works when email confirmation is disabled)
            try:
                login_resp = sb.auth.sign_in_with_password({"email": email, "password": password})
                if login_resp.session:
                    session["user"] = {
                        "id":    login_resp.user.id,
                        "email": login_resp.user.email,
                        "name":  name,
                    }
                    session["access_token"]  = login_resp.session.access_token
                    session["refresh_token"] = login_resp.session.refresh_token
                    return redirect(url_for("dashboard"))
            except Exception:
                # Email confirmation required — tell the user clearly
                return render_template(
                    "register.html",
                    success="Account created! Check your inbox for a confirmation email, then sign in."
                )
    except Exception as e:
        msg = str(e)
        if "already registered" in msg or "already been registered" in msg or "User already registered" in msg:
            msg = "An account with this email already exists. Try signing in instead."
        return render_template("register.html", error=msg)

    return render_template("register.html",
                           success="Account created! Check your inbox for a confirmation email, then sign in.")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ── Dashboard ─────────────────────────────────────────────────────────────────

@app.route("/dashboard")
@login_required
def dashboard():
    user  = session["user"]
    today = date.today().isoformat()
    todos = get_db().table("todos").select("*") \
        .eq("user_id", user["id"]).eq("date", today) \
        .order("created_at").execute()
    return render_template("dashboard.html", user=user, todos=todos.data, today=today)


@app.route("/today")
@login_required
def today_panel():
    """HTMX: reload just the today panel (used by sidebar nav)."""
    user  = session["user"]
    today = date.today().isoformat()
    todos = get_db().table("todos").select("*") \
        .eq("user_id", user["id"]).eq("date", today) \
        .order("created_at").execute()
    return render_template("partials/today_panel.html", todos=todos.data, today=today)


# ── Todo CRUD (HTMX) ──────────────────────────────────────────────────────────

@app.route("/todos", methods=["POST"])
@login_required
def add_todo():
    title = request.form.get("title", "").strip()
    if not title:
        return "", 400

    user   = session["user"]
    today  = date.today().isoformat()
    result = get_db().table("todos").insert({
        "user_id":   user["id"],
        "title":     title,
        "completed": False,
        "date":      today,
    }).execute()

    if result.data:
        return render_template("partials/todo_item.html", todo=result.data[0])
    return "", 500


@app.route("/todos/<todo_id>/toggle", methods=["PATCH"])
@login_required
def toggle_todo(todo_id):
    user = session["user"]
    db   = get_db()

    current = db.table("todos").select("*") \
        .eq("id", todo_id).eq("user_id", user["id"]).execute()
    if not current.data:
        return "", 404

    new_state = not current.data[0]["completed"]
    result    = db.table("todos").update({"completed": new_state}).eq("id", todo_id).execute()

    if result.data:
        return render_template("partials/todo_item.html", todo=result.data[0])
    return "", 500


@app.route("/todos/<todo_id>", methods=["DELETE"])
@login_required
def delete_todo(todo_id):
    user = session["user"]
    get_db().table("todos").delete() \
        .eq("id", todo_id).eq("user_id", user["id"]).execute()
    return ""


# ── Weekly summary (HTMX) ─────────────────────────────────────────────────────

@app.route("/summary")
@login_required
def weekly_summary():
    user       = session["user"]
    today      = date.today()
    week_start = today - timedelta(days=6)

    result = get_db().table("todos").select("*") \
        .eq("user_id", user["id"]) \
        .gte("date", week_start.isoformat()) \
        .lte("date", today.isoformat()) \
        .execute()

    days = []
    for i in range(6, -1, -1):
        d         = today - timedelta(days=i)
        day_todos = [t for t in result.data if t["date"] == d.isoformat()]
        total     = len(day_todos)
        completed = sum(1 for t in day_todos if t["completed"])
        days.append({
            "date":     d,
            "label":    d.strftime("%A"),
            "sublabel": d.strftime("%b %d"),
            "is_today": d == today,
            "total":    total,
            "completed": completed,
            "todos":    day_todos,
            "percent":  int((completed / total) * 100) if total else 0,
        })

    total_all     = sum(d["total"]     for d in days)
    completed_all = sum(d["completed"] for d in days)

    return render_template("partials/weekly_summary.html",
                           days=days,
                           total_all=total_all,
                           completed_all=completed_all)


# ── Run ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
