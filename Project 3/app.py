import io, os, secrets, sqlite3
from datetime import date
from functools import wraps
from xml.sax.saxutils import escape
from flask import (Flask, g, render_template, request, redirect, url_for,
                   session, flash, abort, send_file)
from werkzeug.security import generate_password_hash, check_password_hash
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "db.sqlite")
PDF = os.path.join(BASE, "interview_details.pdf")
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close(_):
    if "db" in g:
        g.db.close()

def q(sql, args=(), one=False):
    cur = db().execute(sql, args)
    return cur.fetchone() if one else cur.fetchall()

def run(sql, args=()):
    cur = db().execute(sql, args)
    db().commit()
    return cur.lastrowid

def init_db():
    db().executescript("""
    CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE,
      password TEXT, role TEXT, phone TEXT DEFAULT '', location TEXT DEFAULT '',
      skills TEXT DEFAULT '', about TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, employer_id INTEGER, title TEXT,
      location TEXT, salary TEXT, skills TEXT, description TEXT,
      status TEXT DEFAULT 'Open', posted TEXT);
    CREATE TABLE IF NOT EXISTS applications(id INTEGER PRIMARY KEY, job_id INTEGER,
      user_id INTEGER, note TEXT, status TEXT DEFAULT 'Applied',
      interview_at TEXT, venue TEXT, UNIQUE(job_id, user_id));
    """)
    if q("SELECT 1 FROM users", one=True):
        return
    pw = generate_password_hash("demo123")
    for name, email, role, loc, skills in [
        ("TechNova Labs", "hr@technova.com", "employer", "Bengaluru", ""),
        ("GreenLeaf Analytics", "jobs@greenleaf.com", "employer", "Pune", ""),
        ("Asha Patil", "asha@demo.com", "seeker", "Belagavi", "Python, Flask, SQL"),
        ("Rahul Desai", "rahul@demo.com", "seeker", "Hubballi", "Excel, Power BI")]:
        run("INSERT INTO users(name,email,password,role,location,skills) VALUES(?,?,?,?,?,?)",
            (name, email, pw, role, loc, skills))
    for emp, title, loc, pay, skills in [
        (1, "Python Developer", "Bengaluru", "6-9 LPA", "Python, Flask"),
        (1, "UI Designer", "Remote", "5-7 LPA", "Figma, CSS"),
        (1, "QA Engineer", "Belagavi", "4-6 LPA", "Selenium"),
        (2, "Data Analyst", "Pune", "5-8 LPA", "SQL, Power BI"),
        (2, "Business Intern", "Hubballi", "15,000/month", "Excel")]:
        run("""INSERT INTO jobs(employer_id,title,location,salary,skills,description,posted)
            VALUES(?,?,?,?,?,?,?)""", (emp, title, loc, pay, skills,
            f"Join our team as a {title}. You will work on live projects with a mentor.",
            date.today().isoformat()))
    run("""INSERT INTO applications(job_id,user_id,note,status,interview_at,venue)
        VALUES(1,3,'Keen to build APIs.','Selected','2027-01-08 10:30',
        'TechNova Labs, Bengaluru')""")
    run("INSERT INTO applications(job_id,user_id,note) VALUES(4,4,'I enjoy dashboards.')")

@app.before_request
def guard():
    g.user = q("SELECT * FROM users WHERE id=?", (session.get("uid"),), True)
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)

@app.template_filter("badge")
def badge(s):
    return {"Open": "success", "Selected": "success", "Shortlisted": "warning",
            "Rejected": "danger", "Closed": "secondary"}.get(s, "primary")

def login_required(role=None):
    def wrap(f):
        @wraps(f)
        def inner(*a, **kw):
            if not g.user:
                flash("Please log in to continue.")
                return redirect(url_for("login"))
            if role and g.user["role"] != role:
                abort(403)
            return f(*a, **kw)
        return inner
    return wrap

JOBS = "SELECT j.*, u.name company FROM jobs j JOIN users u ON u.id=j.employer_id "

@app.route("/")
def home():
    return render_template("home.html", jobs=q(
        JOBS + "WHERE status='Open' ORDER BY j.id DESC LIMIT 3"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        name, email = f["name"].strip(), f["email"].strip().lower()
        if not name or len(f["password"]) < 6 or f["role"] not in ("employer", "seeker"):
            flash("Enter a name, a password of 6+ characters and a user type.")
        else:
            try:
                session["uid"] = run(
                    "INSERT INTO users(name,email,password,role) VALUES(?,?,?,?)",
                    (name, email, generate_password_hash(f["password"]), f["role"]))
                return redirect(url_for("profile"))
            except sqlite3.IntegrityError:
                flash("That email is already registered. Try logging in.")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("SELECT * FROM users WHERE email=?",
              (request.form["email"].strip().lower(),), True)
        if u and check_password_hash(u["password"], request.form["password"]):
            session.clear()
            session["uid"] = u["id"]
            return redirect(url_for("dashboard"))
        flash("Email or password is incorrect.")
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

@app.route("/profile", methods=["GET", "POST"])
@login_required()
def profile():
    if request.method == "POST":
        run("UPDATE users SET name=?,phone=?,location=?,skills=?,about=? WHERE id=?",
            [request.form.get(k, "").strip() for k in
             ("name", "phone", "location", "skills", "about")] + [g.user["id"]])
        flash("Profile saved.")
        return redirect(url_for("profile"))
    return render_template("profile.html")

@app.route("/jobs")
def jobs():
    term = f"%{request.args.get('q', '')}%"
    loc = f"%{request.args.get('loc', '')}%"
    rows = q(JOBS + """WHERE status='Open' AND (title LIKE ? OR skills LIKE ?
        OR u.name LIKE ?) AND j.location LIKE ? ORDER BY j.id DESC""",
        (term, term, term, loc))
    return render_template("view.html", job=None, jobs=rows)

def get_job(jid):
    return q(JOBS + "WHERE j.id=?", (jid,), True) or abort(404)

def own_job(jid):
    job = get_job(jid)
    if job["employer_id"] != g.user["id"]:
        abort(403)
    return job

@app.route("/job/<int:jid>")
def job_detail(jid):
    job, mine, people = get_job(jid), None, []
    if g.user:
        mine = q("SELECT * FROM applications WHERE job_id=? AND user_id=?",
                 (jid, g.user["id"]), True)
        if g.user["id"] == job["employer_id"]:
            people = q("""SELECT a.*, u.name, u.email, u.skills, u.about
                FROM applications a JOIN users u ON u.id=a.user_id
                WHERE job_id=?""", (jid,))
    return render_template("view.html", job=job, mine=mine, people=people)

@app.route("/job/add", methods=["GET", "POST"])
@app.route("/job/<int:jid>/edit", methods=["GET", "POST"])
@login_required("employer")
def add(jid=None):
    job = own_job(jid) if jid else None
    if request.method == "POST":
        vals = [request.form[k].strip() for k in
                ("title", "location", "salary", "skills", "description", "status")]
        if jid:
            run("""UPDATE jobs SET title=?,location=?,salary=?,skills=?,
                description=?,status=? WHERE id=?""", vals + [jid])
        else:
            run("""INSERT INTO jobs(title,location,salary,skills,description,status,
                employer_id,posted) VALUES(?,?,?,?,?,?,?,?)""",
                vals + [g.user["id"], date.today().isoformat()])
        flash("Vacancy saved.")
        return redirect(url_for("dashboard"))
    return render_template("add.html", job=job)

@app.post("/job/<int:jid>/apply")
@login_required("seeker")
def apply(jid):
    if get_job(jid)["status"] != "Open":
        abort(400)
    try:
        run("INSERT INTO applications(job_id,user_id,note) VALUES(?,?,?)",
            (jid, g.user["id"], request.form.get("note", "")))
        flash("Application sent.")
    except sqlite3.IntegrityError:
        flash("You have already applied for this job.")
    return redirect(url_for("dashboard"))

def get_app(aid):
    return q("""SELECT a.*, j.title, j.employer_id, c.name candidate, e.name company
        FROM applications a JOIN jobs j ON j.id=a.job_id
        JOIN users c ON c.id=a.user_id JOIN users e ON e.id=j.employer_id
        WHERE a.id=?""", (aid,), True) or abort(404)

def make_pdf(a):
    s, buf = getSampleStyleSheet(), io.BytesIO()
    lines = [f"Date: {date.today():%d %B %Y}", f"Dear {a['candidate']},",
             f"You have been selected for an interview for the position of {a['title']} "
             f"at {a['company']}.", f"Date and time: {a['interview_at']}",
             f"Venue or meeting link: {a['venue']}",
             "Please bring your resume and a photo ID.", f"Regards, {a['company']}"]
    story = [Paragraph("Interview call letter", s["Title"])]
    for line in lines:
        story += [Paragraph(escape(line), s["BodyText"]), Spacer(1, 12)]
    SimpleDocTemplate(buf).build(story)
    data = buf.getvalue()
    with open(PDF, "wb") as f:
        f.write(data)
    return data

@app.post("/application/<int:aid>")
@login_required("employer")
def decide(aid):
    a = get_app(aid)
    own_job(a["job_id"])
    status = request.form["status"]
    when = request.form.get("when", "").replace("T", " ")
    venue = request.form.get("venue", "").strip()
    if status not in ("Shortlisted", "Selected", "Rejected"):
        abort(400)
    if status == "Selected" and not (when and venue):
        flash("Add the interview date and venue before selecting.")
    else:
        run("UPDATE applications SET status=?,interview_at=?,venue=? WHERE id=?",
            (status, when, venue, aid))
        if status == "Selected":
            make_pdf(get_app(aid))
        flash(f"{a['candidate']} marked as {status}.")
    return redirect(url_for("job_detail", jid=a["job_id"]))

@app.route("/letter/<int:aid>")
@login_required()
def letter(aid):
    a = get_app(aid)
    if g.user["id"] not in (a["user_id"], a["employer_id"]) or a["status"] != "Selected":
        abort(403)
    return send_file(io.BytesIO(make_pdf(a)), mimetype="application/pdf",
                     as_attachment=True, download_name="interview_details.pdf")

@app.route("/dashboard")
@login_required()
def dashboard():
    uid, boss = g.user["id"], g.user["role"] == "employer"
    if boss:
        rows = q("""SELECT j.*, COUNT(a.id) total FROM jobs j LEFT JOIN applications a
            ON a.job_id=j.id WHERE employer_id=? GROUP BY j.id""", (uid,))
        bars = [(r["title"], r["total"]) for r in rows]
        where = "job_id IN (SELECT id FROM jobs WHERE employer_id=?)"
    else:
        rows = q("""SELECT a.*, j.title, u.name company FROM applications a
            JOIN jobs j ON j.id=a.job_id JOIN users u ON u.id=j.employer_id
            WHERE a.user_id=?""", (uid,))
        bars = [tuple(r) for r in q("""SELECT location, COUNT(*) FROM jobs
            WHERE status='Open' GROUP BY location""")]
        where = "user_id=?"
    pie = [tuple(r) for r in q(
        f"SELECT status, COUNT(*) FROM applications WHERE {where} GROUP BY status", (uid,))]
    return render_template("dashboard.html", rows=rows, bars=bars, pie=pie, boss=boss)

with app.app_context():
    init_db()

if __name__ == "__main__":
    app.run(debug=True)