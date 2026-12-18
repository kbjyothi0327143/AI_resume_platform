"""Flask application for the AI-Based Resume Ranking and Filtering Platform."""

import csv
import io
import os
import secrets
import sqlite3
from functools import wraps
from pathlib import Path

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    g,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import database
from ranking import contains_sensitive_terms, normalize_required_skills, score_candidate
from resume_parser import parse_resume
from storage import load_resume, save_resume


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
database.DB_PATH = os.environ.get("DATABASE_PATH", database.DB_PATH)

app = Flask(
    __name__,
    template_folder=str(BASE_DIR.parent / "frontend" / "templates"),
    static_folder=str(BASE_DIR.parent / "frontend" / "static"),
    static_url_path="/static",
)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or secrets.token_hex(32),
    UPLOAD_FOLDER=os.environ.get("UPLOAD_FOLDER", str(BASE_DIR / "uploads")),
    MAX_CONTENT_LENGTH=40 * 1024 * 1024,
    MAX_RESUMES_PER_UPLOAD=20,
    MAX_RESUME_SIZE=8 * 1024 * 1024,
    MAX_TOTAL_RESUME_SIZE=30 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").casefold()
    in {"1", "true", "yes"},
)

ALLOWED_EXTENSIONS = {".pdf", ".docx"}
HUMAN_STATUSES = {"Shortlisted", "In review", "Rejected"}

database.init_db()


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            flash("Please sign in to continue.", "info")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped_view


@app.before_request
def load_request_user_and_check_csrf():
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        with database.connection() as db:
            g.user = db.execute(
                "SELECT id, full_name, email FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if g.user is None:
            session.clear()

    session.setdefault("csrf_token", secrets.token_urlsafe(32))
    if request.method == "POST":
        supplied = request.form.get("csrf_token", "")
        if not supplied or not secrets.compare_digest(
            supplied, session["csrf_token"]
        ):
            abort(400, description="Your form session expired. Reload and try again.")


@app.context_processor
def inject_template_context():
    return {
        "current_user": g.get("user"),
        "csrf_token": session.get("csrf_token", ""),
    }


def _owned_job(job_id: int):
    with database.connection() as db:
        return db.execute(
            "SELECT * FROM jobs WHERE id = ? AND user_id = ?",
            (job_id, g.user["id"]),
        ).fetchone()


def _owned_candidate(candidate_id: int):
    with database.connection() as db:
        return db.execute(
            """
            SELECT c.*, j.user_id, j.title AS job_title
            FROM candidates c JOIN jobs j ON j.id = c.job_id
            WHERE c.id = ? AND j.user_id = ?
            """,
            (candidate_id, g.user["id"]),
        ).fetchone()


def _job_candidates(job_id: int, search: str = "", status: str = ""):
    query = """
        SELECT c.* FROM candidates c
        JOIN jobs j ON j.id = c.job_id
        WHERE j.id = ? AND j.user_id = ?
    """
    params = [job_id, g.user["id"]]
    if search:
        query += " AND (c.name LIKE ? OR c.skills LIKE ? OR c.education LIKE ?)"
        term = f"%{search}%"
        params.extend([term, term, term])
    if status == "Needs review":
        query += " AND c.review_required = 1"
    elif status in HUMAN_STATUSES:
        query += " AND c.status = ?"
        params.append(status)
    query += " ORDER BY c.score DESC, c.name COLLATE NOCASE"
    with database.connection() as db:
        return db.execute(query, params).fetchall()


def _validate_resume(filename: str, content: bytes) -> str:
    extension = Path(filename).suffix.casefold()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError(f"{filename}: only PDF and DOCX files are supported.")
    if not content:
        raise ValueError(f"{filename}: the file is empty.")
    if len(content) > app.config["MAX_RESUME_SIZE"]:
        raise ValueError(f"{filename}: the file exceeds the 8 MB limit.")
    if extension == ".pdf":
        if not content.startswith(b"%PDF-"):
            raise ValueError(f"{filename}: this does not appear to be a valid PDF.")
        return extension

    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
            total_uncompressed = sum(item.file_size for item in archive.infolist())
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile):
        raise ValueError(f"{filename}: this does not appear to be a valid DOCX.")
    if (
        "[Content_Types].xml" not in names
        or "word/document.xml" not in names
        or total_uncompressed > 25 * 1024 * 1024
    ):
        raise ValueError(f"{filename}: this does not appear to be a valid DOCX.")
    return extension


@app.get("/")
def index():
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = " ".join(request.form.get("full_name", "").split()).strip()
        email = request.form.get("email", "").strip().casefold()
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")

        if not full_name or len(full_name) > 120:
            flash("Enter a name between 1 and 120 characters.", "error")
        elif len(email) > 254 or "@" not in email:
            flash("Enter a valid email address.", "error")
        elif len(password) < 10:
            flash("Use a password with at least 10 characters.", "error")
        elif password != confirmation:
            flash("The passwords do not match.", "error")
        else:
            try:
                with database.connection() as db:
                    db.execute(
                        """
                        INSERT INTO users (full_name, email, password_hash)
                        VALUES (?, ?, ?)
                        """,
                        (full_name, email, generate_password_hash(password)),
                    )
            except sqlite3.IntegrityError:
                flash("An account with that email already exists.", "error")
            else:
                flash("Your account is ready. Sign in to get started.", "success")
                return redirect(url_for("login"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().casefold()
        password = request.form.get("password", "")
        with database.connection() as db:
            user = db.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Email or password is incorrect.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            flash(f"Welcome back, {user['full_name'].split()[0]}.", "success")
            return redirect(url_for("dashboard"))
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("index"))


@app.get("/dashboard")
@login_required
def dashboard():
    with database.connection() as db:
        stats = db.execute(
            """
            SELECT COUNT(c.id) AS total_resumes,
                   COUNT(DISTINCT CASE WHEN c.id IS NOT NULL THEN c.id END)
                       AS total_candidates,
                   SUM(CASE WHEN c.status = 'Shortlisted' THEN 1 ELSE 0 END)
                       AS shortlisted,
                   SUM(CASE WHEN c.status = 'Rejected' THEN 1 ELSE 0 END)
                       AS rejected,
                   AVG(c.score) AS average_score,
                   SUM(CASE WHEN c.review_required = 1 THEN 1 ELSE 0 END)
                       AS needs_review
            FROM jobs j
            LEFT JOIN candidates c ON c.job_id = j.id
            WHERE j.user_id = ?
            """,
            (g.user["id"],),
        ).fetchone()
        jobs = db.execute(
            """
            SELECT j.*, COUNT(c.id) AS candidate_count
            FROM jobs j LEFT JOIN candidates c ON c.job_id = j.id
            WHERE j.user_id = ?
            GROUP BY j.id ORDER BY j.created_at DESC
            """,
            (g.user["id"],),
        ).fetchall()

    totals = dict(stats)
    for field in ("shortlisted", "rejected", "needs_review"):
        totals[field] = totals[field] or 0
    totals["total_resumes"] = totals["total_resumes"] or 0
    totals["total_candidates"] = totals["total_candidates"] or 0
    totals["average_score"] = round(totals["average_score"] or 0, 1)
    denominator = totals["total_candidates"] or 1
    chart = {
        "shortlisted": round(totals["shortlisted"] / denominator * 100),
        "in_review": round(
            (totals["total_candidates"] - totals["shortlisted"] - totals["rejected"])
            / denominator
            * 100
        ),
        "rejected": round(totals["rejected"] / denominator * 100),
    }
    return render_template("dashboard.html", stats=totals, jobs=jobs, chart=chart)


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        title = " ".join(request.form.get("job_title", "").split()).strip()
        description = request.form.get("job_description", "").strip()
        required_skills_text = request.form.get("required_skills", "").strip()
        files = [item for item in request.files.getlist("resumes") if item.filename]

        if not title or len(title) > 160:
            flash("Enter a job title between 1 and 160 characters.", "error")
            return render_template("upload.html")
        if not description or len(description) > 12000:
            flash("Enter a job description (up to 12,000 characters).", "error")
            return render_template("upload.html")
        if len(required_skills_text) > 3000:
            flash("The required skills field is too long.", "error")
            return render_template("upload.html")
        if contains_sensitive_terms(description) or contains_sensitive_terms(
            required_skills_text
        ):
            flash(
                "Remove age, gender, religion, race, disability, photos, and other "
                "sensitive characteristics from the job criteria. They are never "
                "used for matching.",
                "error",
            )
            return render_template("upload.html")
        if not files:
            flash("Choose at least one PDF or DOCX resume to upload.", "error")
            return render_template("upload.html")
        if len(files) > app.config["MAX_RESUMES_PER_UPLOAD"]:
            flash("Upload no more than 20 resumes at a time.", "error")
            return render_template("upload.html")

        accepted = []
        total_size = 0
        for item in files:
            display_name = secure_filename(item.filename) or "resume"
            content = item.stream.read(app.config["MAX_RESUME_SIZE"] + 1)
            total_size += len(content)
            try:
                extension = _validate_resume(display_name, content)
            except ValueError as error:
                flash(str(error), "error")
                continue
            if total_size > app.config["MAX_TOTAL_RESUME_SIZE"]:
                flash("The combined upload size exceeds 30 MB.", "error")
                break
            accepted.append((display_name, extension, content))

        if not accepted:
            flash("No valid resumes were available to process.", "error")
            return render_template("upload.html")

        required_skills = normalize_required_skills(required_skills_text)
        with database.connection() as db:
            cursor = db.execute(
                """
                INSERT INTO jobs (user_id, title, description, required_skills)
                VALUES (?, ?, ?, ?)
                """,
                (g.user["id"], title, description, "\n".join(required_skills)),
            )
            job_id = cursor.lastrowid

        stored_count = 0
        for display_name, extension, content in accepted:
            storage_name = f"{secrets.token_hex(16)}{extension}"
            storage_key = save_resume(
                content,
                g.user["id"],
                job_id,
                storage_name,
                app.config["UPLOAD_FOLDER"],
            )
            parsed = parse_resume(content, extension, required_skills)
            result = score_candidate(
                parsed.text,
                parsed.skills,
                required_skills,
                description,
            )
            initial_status = (
                "Needs review" if parsed.review_required else "In review"
            )
            with database.connection() as db:
                db.execute(
                    """
                    INSERT INTO candidates (
                        job_id, name, skills, education, experience, score,
                        matched_skills, missing_skills, explanation,
                        review_required, review_reason, status,
                        original_filename, storage_key
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        parsed.name,
                        "\n".join(parsed.skills),
                        parsed.education,
                        parsed.experience,
                        result["score"],
                        "\n".join(result["matched_skills"]),
                        "\n".join(result["missing_skills"]),
                        result["explanation"],
                        int(parsed.review_required),
                        parsed.review_reason,
                        initial_status,
                        display_name,
                        storage_key,
                    ),
                )
            stored_count += 1

        flash(
            f"Processed {stored_count} resume"
            f"{'s' if stored_count != 1 else ''}. Every candidate remains available "
            "for human review.",
            "success",
        )
        return redirect(url_for("ranking", job_id=job_id))
    return render_template("upload.html")


@app.get("/ranking/<int:job_id>")
@login_required
def ranking(job_id):
    job = _owned_job(job_id)
    if job is None:
        abort(404)
    candidates = _job_candidates(job_id)
    return render_template("ranking.html", job=job, candidates=candidates)


@app.get("/results/<int:job_id>")
@login_required
def results(job_id):
    job = _owned_job(job_id)
    if job is None:
        abort(404)
    search = request.args.get("q", "").strip()[:100]
    status = request.args.get("status", "").strip()
    if status not in HUMAN_STATUSES | {"Needs review"}:
        status = ""
    candidates = _job_candidates(job_id, search, status)
    shortlisted = [candidate for candidate in candidates if candidate["status"] == "Shortlisted"]
    needs_review = [
        candidate for candidate in candidates
        if candidate["review_required"] and candidate["status"] != "Rejected"
    ]
    return render_template(
        "results.html",
        job=job,
        candidates=candidates,
        shortlisted=shortlisted,
        needs_review=needs_review,
        search=search,
        selected_status=status,
    )


@app.post("/candidate/<int:candidate_id>/status")
@login_required
def update_candidate_status(candidate_id):
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        abort(404)
    status = request.form.get("status", "")
    if status not in HUMAN_STATUSES:
        abort(400, description="Choose a valid human review decision.")
    with database.connection() as db:
        db.execute(
            "UPDATE candidates SET status = ? WHERE id = ?",
            (status, candidate_id),
        )
    flash(f"{candidate['name']} marked as {status.lower()}.", "success")
    destination = request.form.get("return_to")
    if destination == "results":
        return redirect(url_for("results", job_id=candidate["job_id"]))
    return redirect(url_for("ranking", job_id=candidate["job_id"]))


@app.get("/candidate/<int:candidate_id>/resume")
@login_required
def download_resume(candidate_id):
    candidate = _owned_candidate(candidate_id)
    if candidate is None:
        abort(404)
    content = load_resume(candidate["storage_key"], app.config["UPLOAD_FOLDER"])
    response = make_response(
        send_file(
            io.BytesIO(content),
            as_attachment=True,
            download_name=candidate["original_filename"],
            mimetype=(
                "application/pdf"
                if candidate["original_filename"].lower().endswith(".pdf")
                else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
        )
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/results/<int:job_id>/export.csv")
@login_required
def export_results(job_id):
    job = _owned_job(job_id)
    if job is None:
        abort(404)
    candidates = _job_candidates(job_id)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "Rank",
            "Candidate",
            "Match score (%)",
            "Status",
            "Skills",
            "Matched required skills",
            "Missing required skills",
            "Education",
            "Experience mentioned",
            "Score explanation",
            "Manual review required",
        ]
    )
    def safe_cell(value):
        if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value

    for position, candidate in enumerate(candidates, start=1):
        writer.writerow(
            [safe_cell(value) for value in [
                position,
                candidate["name"],
                candidate["score"],
                candidate["status"],
                candidate["skills"].replace("\n", ", "),
                candidate["matched_skills"].replace("\n", ", "),
                candidate["missing_skills"].replace("\n", ", "),
                candidate["education"],
                candidate["experience"],
                candidate["explanation"],
                "Yes" if candidate["review_required"] else "No",
            ]]
        )
    response = make_response("\ufeff" + output.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = (
        f'attachment; filename="resume-results-{job_id}.csv"'
    )
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.errorhandler(RequestEntityTooLarge)
def handle_upload_too_large(_error):
    return (
        render_template(
            "error.html",
            code=413,
            message="That upload is larger than the 40 MB request limit.",
        ),
        413,
    )


@app.errorhandler(400)
def handle_bad_request(error):
    return (
        render_template(
            "error.html",
            code=400,
            message=getattr(error, "description", "That request could not be processed."),
        ),
        400,
    )


@app.errorhandler(404)
def handle_not_found(_error):
    return (
        render_template(
            "error.html",
            code=404,
            message="This page or record is unavailable.",
        ),
        404,
    )


if __name__ == "__main__":
    app.run(
        host=os.environ.get("FLASK_HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").casefold() == "true",
    )
