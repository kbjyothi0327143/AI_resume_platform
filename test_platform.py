import re
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as platform_app
import database
from ranking import score_candidate
from resume_parser import parse_resume


def make_docx():
    document = Document()
    document.add_paragraph("Jordan Davis")
    document.add_paragraph("Skills")
    document.add_paragraph("Python, Flask, SQL")
    document.add_paragraph("Backend developer building APIs and internal tools.")
    stream = BytesIO()
    document.save(stream)
    return stream.getvalue()


def make_pdf():
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>"
        ),
        (
            b"<< /Length 80 >>\nstream\n"
            b"BT /F1 12 Tf 72 720 Td (Morgan Chen) Tj "
            b"0 -18 Td (Python Flask SQL) Tj ET\nendstream"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, item in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode())
        output.extend(item + b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode()
    )
    return bytes(output)


class PlatformIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        database.DB_PATH = str(root / "test.sqlite3")
        platform_app.app.config.update(
            TESTING=True,
            SECRET_KEY="test-only-secret",
            UPLOAD_FOLDER=str(root / "uploads"),
        )
        database.init_db()
        self.client = platform_app.app.test_client()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def csrf_token(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        match = re.search(
            rb'name="csrf_token" value="([^"]+)"',
            response.data,
        )
        self.assertIsNotNone(match)
        return match.group(1).decode()

    def register_and_sign_in(self, email="reviewer@example.com"):
        token = self.csrf_token("/register")
        response = self.client.post(
            "/register",
            data={
                "csrf_token": token,
                "full_name": "Avery Reviewer",
                "email": email,
                "password": "secure-passphrase-42",
                "confirm_password": "secure-passphrase-42",
            },
        )
        self.assertEqual(response.status_code, 302)
        token = self.csrf_token("/login")
        response = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": email,
                "password": "secure-passphrase-42",
            },
        )
        self.assertEqual(response.status_code, 302)

    def create_screening(self):
        token = self.csrf_token("/upload")
        response = self.client.post(
            "/upload",
            data={
                "csrf_token": token,
                "job_title": "Backend engineer",
                "job_description": (
                    "Python backend developer with Flask and SQL. "
                    "Build APIs for internal tools."
                ),
                "required_skills": "Python, Flask",
                "resumes": [
                    (BytesIO(make_docx()), "jordan.docx"),
                    (BytesIO(make_pdf()), "morgan.pdf"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        return response.location

    def test_registration_upload_ranking_shortlist_and_csv(self):
        self.register_and_sign_in()
        ranking_url = self.create_screening()

        response = self.client.get(ranking_url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Jordan Davis", response.data)
        self.assertIn(b"Morgan Chen", response.data)
        self.assertIn(b"How this ranking works", response.data)
        self.assertIn(b"View original resume", response.data)

        with database.connection() as db:
            candidate = db.execute(
                "SELECT * FROM candidates"
            ).fetchone()
            stored_user = db.execute(
                "SELECT password_hash FROM users"
            ).fetchone()["password_hash"]
        self.assertGreaterEqual(candidate["score"], 80)
        self.assertNotEqual(stored_user, "secure-passphrase-42")

        token = self.csrf_token(ranking_url)
        response = self.client.post(
            f"/candidate/{candidate['id']}/status",
            data={
                "csrf_token": token,
                "status": "Shortlisted",
                "return_to": "ranking",
            },
        )
        self.assertEqual(response.status_code, 302)
        results_url = f"/results/{candidate['job_id']}"
        response = self.client.get(results_url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Shortlisted", response.data)

        response = self.client.get(f"{results_url}/export.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Match score (%)", response.data)
        self.assertIn(b"Jordan Davis", response.data)

    def test_candidate_data_is_private_to_the_owning_account(self):
        self.register_and_sign_in()
        ranking_url = self.create_screening()
        job_id = ranking_url.rsplit("/", 1)[-1]

        self.client.post(
            "/logout",
            data={"csrf_token": self.csrf_token("/dashboard")},
        )
        self.register_and_sign_in("other@example.com")
        response = self.client.get(f"/ranking/{job_id}")
        self.assertEqual(response.status_code, 404)

    def test_upload_requires_csrf_token(self):
        self.register_and_sign_in()
        response = self.client.post("/upload", data={"job_title": "No token"})
        self.assertEqual(response.status_code, 400)

    def test_sensitive_job_criteria_do_not_contribute_to_matching(self):
        result = score_candidate(
            "Python developer with relevant experience.",
            ["Python"],
            ["Python", "female"],
            "Age, gender and religion.",
        )
        self.assertEqual(result["score"], 80.0)
        self.assertEqual(result["matched_skills"], ["Python"])
        self.assertEqual(result["missing_skills"], [])

    def test_sensitive_job_description_is_rejected_before_storage(self):
        self.register_and_sign_in()
        token = self.csrf_token("/upload")
        response = self.client.post(
            "/upload",
            data={
                "csrf_token": token,
                "job_title": "Engineer",
                "job_description": "Seeking a young male engineer.",
                "required_skills": "Python",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Remove age, gender, religion", response.data)
        with database.connection() as db:
            job_count = db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        self.assertEqual(job_count, 0)

    def test_pdf_text_is_extracted_and_unreadable_files_are_flagged(self):
        parsed = parse_resume(
            make_pdf(),
            ".pdf",
            ["Python", "Flask"],
        )
        self.assertIn("Morgan Chen", parsed.text)
        self.assertEqual(parsed.skills, ["Flask", "Python", "SQL"])
        self.assertFalse(parsed.review_required)

        unreadable = parse_resume(b"%PDF-not-a-valid-document", ".pdf")
        self.assertTrue(unreadable.review_required)
        self.assertEqual(unreadable.name, "Name not detected")


if __name__ == "__main__":
    unittest.main()
