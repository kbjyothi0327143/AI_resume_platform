# LumaHire — AI-Based Resume Ranking and Filtering Platform
[Open LumaHire Live App](https://q824pgjs-5000.inc1.devtunnels.ms)
LumaHire is a Flask and SQLite demonstration project for organizing resume reviews. It extracts text from PDF and DOCX files, compares job-related skills and description keywords, explains each score, and gives reviewers a way to inspect the original resume and record their own decisions.

**Scores are advisory, not hiring decisions.** The platform does not automatically reject candidates. Education and experience are displayed as extracted context, not scored. Age, gender, religion, caste, photographs, disability and other sensitive characteristics are not used in matching.

## What is included

- Private recruiter accounts with Werkzeug password hashing, signed sessions and CSRF checks.
- Multiple PDF/DOCX uploads, size/type validation and private local storage by default.
- Optional private Amazon S3 storage using boto3's default credential chain (EC2 IAM role in production).
- PDF text extraction with PyMuPDF and DOCX extraction with python-docx.
- Transparent skill and job-description keyword scores with match explanations and manual-review flags.
- Per-account SQLite records, human-controlled shortlist/review/reject statuses and candidate-resume access.
- Search/filter, ranking dashboard, CSV export and responsive lavender/coral/peach/plum interface.
- Integration tests for registration, uploads, results, access isolation and CSRF.

## Project structure

```text
AI_Resume_Platform/
├── backend/
│   ├── app.py
│   ├── database.py
│   ├── ranking.py
│   ├── resume_parser.py
│   ├── storage.py
│   ├── requirements.txt
│   ├── .env.example
│   ├── uploads/
│   └── tests/
├── frontend/
│   ├── templates/
│   └── static/
└── README.md
```

## Run locally in VS Code (Windows PowerShell)

1. Open the `AI_Resume_Platform` folder in VS Code.
2. Open **Terminal → New Terminal** and run:

   ```powershell
   cd backend
   py -3 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

   Python 3.11 or newer is supported. PyMuPDF is used when its native runtime is available; PDF text extraction falls back to pypdf if a local PyMuPDF native dependency is unavailable. If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal and activate again.

3. Generate a development secret and put it in `backend\.env`:

   ```powershell
   $secret = python -c "import secrets; print(secrets.token_hex(32))"
   (Get-Content .env) -replace '^SECRET_KEY=.*$', "SECRET_KEY=$secret" | Set-Content -Encoding ascii .env
   ```

   Keep `.env` private; it is excluded by `.gitignore`. For local HTTP, leave `COOKIE_SECURE=false`.

4. Start the website:

   ```powershell
   python app.py
   ```

5. Open **http://127.0.0.1:5000** in a browser and create an account. Upload PDF or DOCX resumes to start a screening.

The SQLite database is created as `backend/resume_platform.sqlite3`; uploaded resumes go under `backend/uploads/`. Both locations are private and excluded from Git. Set `DATABASE_PATH` and `UPLOAD_FOLDER` in `.env` to move them.

## Tests

With the backend virtual environment activated:

```powershell
cd backend
python -m unittest discover -s tests -v
```

## AWS EC2 and S3 deployment

This project is suitable for a **single EC2 demonstration instance**. SQLite is local-file storage; for multi-instance or high-volume production, move application data to a managed database before scaling out.

1. **Create a private S3 bucket.** Choose the deployment region, keep *Block all public access* enabled, enable default encryption and (recommended) versioning. The application marks resume objects with server-side AES-256 encryption; it never makes them public.
2. **Create and attach an EC2 IAM role.** Give the role only `s3:PutObject` and `s3:GetObject` on `arn:aws:s3:::YOUR_BUCKET/resumes/*`. Attach the role to the EC2 instance. Do not create access keys or put AWS credentials in source code or `.env`.
3. **Launch Ubuntu LTS EC2.** Restrict SSH (port 22) to your IP. Allow web traffic on ports 80 and 443. Use an attached encrypted EBS volume for the SQLite database and application files, with suitable snapshots/backups.
4. **Install Python and deploy the project.** Copy the project to EC2, enter `backend/`, create a virtual environment and run `pip install -r requirements.txt`. Set up the environment file outside version control:

   ```bash
   export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
   sudo install -m 600 /dev/null /etc/lumahire.env
   sudo tee /etc/lumahire.env >/dev/null <<EOF
   SECRET_KEY=$SECRET_KEY
   COOKIE_SECURE=true
   AWS_REGION=YOUR_REGION
   S3_BUCKET=YOUR_BUCKET
   DATABASE_PATH=/var/lib/lumahire/resume_platform.sqlite3
   UPLOAD_FOLDER=/var/lib/lumahire/uploads
   EOF
   ```

   Replace `YOUR_REGION` and `YOUR_BUCKET` before running the commands. Create `/var/lib/lumahire` owned by the service account. Do not expose this environment file or the SQLite database through the web server.

5. **Run Gunicorn under systemd.** Use a dedicated unprivileged service account, set the working directory to the project's `backend/`, load `/etc/lumahire.env`, and run:

   ```bash
   /path/to/AI_Resume_Platform/backend/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8000 app:app
   ```

   Configure systemd to restart the service on failure. Keep the listener bound to localhost.
6. **Add Nginx and HTTPS.** Proxy the public site to `127.0.0.1:8000`, configure TLS with a trusted certificate, and set a request-body limit of at least 40 MB. The application sets secure, HTTP-only, SameSite=Lax session cookies when `COOKIE_SECURE=true`.
7. **Verify the deployment.** Check `https://YOUR_DOMAIN/health`, create a test account, upload a non-sensitive test resume, open its original file as an authenticated reviewer and download a CSV. Confirm uploaded S3 objects are private and that the EC2 role has no broader access than needed.

Set `S3_BUCKET` to enable S3 storage; otherwise resumes are written to `UPLOAD_FOLDER`. boto3 uses the AWS SDK credential chain, which on EC2 should resolve to the attached IAM role. Never add AWS access keys to application code.

## Matching approach and limitations

The score is deterministic and deliberately easy to explain:

- When required skills are supplied, the score is **80% required-skill coverage + 20% job-description keyword overlap**.
- Without required skills, the score is **100% job-description keyword overlap**.
- The application displays the score breakdown and identified/missing skills. Resume extraction is heuristic: it is not a validated identity parser or an employment decision tool.
- A resume with unreadable text or missing basic signals is flagged for human review. Reviewers can open the original, shortlist, keep in review or explicitly record a rejection.
- The system does not use or infer protected or sensitive traits for scoring. Reviewers remain responsible for fair, lawful and appropriate hiring decisions.
