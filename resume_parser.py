"""Best-effort, explainable extraction of resume text and basic details."""

import re
from dataclasses import dataclass
from io import BytesIO
from typing import Iterable
from zipfile import BadZipFile, LargeZipFile, ZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from lxml.etree import XMLSyntaxError
from pypdf.errors import PdfReadError


SKILL_ALIASES = {
    "python": ("python",),
    "java": ("java",),
    "javascript": ("javascript", "js"),
    "typescript": ("typescript", "ts"),
    "c++": ("c++", "cpp"),
    "c#": ("c#", "c sharp"),
    ".net": (".net", "dotnet"),
    "sql": ("sql",),
    "html": ("html",),
    "css": ("css",),
    "react": ("react", "react.js"),
    "angular": ("angular",),
    "vue": ("vue", "vue.js"),
    "node.js": ("node.js", "nodejs"),
    "flask": ("flask",),
    "django": ("django",),
    "fastapi": ("fastapi",),
    "machine learning": ("machine learning", "ml"),
    "deep learning": ("deep learning",),
    "natural language processing": ("natural language processing", "nlp"),
    "data analysis": ("data analysis", "data analytics"),
    "pandas": ("pandas",),
    "numpy": ("numpy",),
    "scikit-learn": ("scikit-learn", "sklearn"),
    "tensorflow": ("tensorflow",),
    "pytorch": ("pytorch",),
    "aws": ("aws", "amazon web services"),
    "azure": ("azure",),
    "google cloud": ("google cloud", "gcp"),
    "docker": ("docker",),
    "kubernetes": ("kubernetes", "k8s"),
    "git": ("git",),
    "linux": ("linux",),
    "rest api": ("rest api", "restful api"),
    "graphql": ("graphql",),
    "mongodb": ("mongodb",),
    "postgresql": ("postgresql", "postgres"),
    "mysql": ("mysql",),
    "redis": ("redis",),
    "excel": ("excel",),
    "power bi": ("power bi",),
    "tableau": ("tableau",),
    "agile": ("agile",),
    "ci/cd": ("ci/cd",),
    "communication": ("communication",),
    "project management": ("project management",),
}

SKILL_LABELS = {
    "python": "Python",
    "java": "Java",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "c++": "C++",
    "c#": "C#",
    ".net": ".NET",
    "sql": "SQL",
    "html": "HTML",
    "css": "CSS",
    "react": "React",
    "angular": "Angular",
    "vue": "Vue",
    "node.js": "Node.js",
    "flask": "Flask",
    "django": "Django",
    "fastapi": "FastAPI",
    "machine learning": "Machine learning",
    "deep learning": "Deep learning",
    "natural language processing": "Natural language processing",
    "data analysis": "Data analysis",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "scikit-learn": "Scikit-learn",
    "tensorflow": "TensorFlow",
    "pytorch": "PyTorch",
    "aws": "AWS",
    "azure": "Azure",
    "google cloud": "Google Cloud",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "git": "Git",
    "linux": "Linux",
    "rest api": "REST API",
    "graphql": "GraphQL",
    "mongodb": "MongoDB",
    "postgresql": "PostgreSQL",
    "mysql": "MySQL",
    "redis": "Redis",
    "excel": "Excel",
    "power bi": "Power BI",
    "tableau": "Tableau",
    "agile": "Agile",
    "ci/cd": "CI/CD",
    "communication": "Communication",
    "project management": "Project management",
}

EDUCATION_TERMS = (
    "bachelor",
    "b.s.",
    "b.sc",
    "b.tech",
    "b.e.",
    "master",
    "m.s.",
    "m.sc",
    "m.tech",
    "m.e.",
    "ph.d",
    "doctorate",
    "associate degree",
    "diploma",
)

_NAME_EXCLUSIONS = re.compile(
    r"(@|https?://|www\.|resume|curriculum vitae|profile|"
    r"experience|education|skills|summary|objective|\d{3,})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ResumeData:
    text: str
    name: str
    skills: list[str]
    education: str
    experience: str
    review_required: bool
    review_reason: str


def _contains_phrase(text: str, phrase: str) -> bool:
    return re.search(
        r"(?<![\w])" + re.escape(phrase) + r"(?![\w])",
        text,
        flags=re.IGNORECASE,
    ) is not None


def _extract_text(content: bytes, extension: str) -> tuple[str, str]:
    try:
        if extension == ".pdf":
            try:
                import pymupdf
            except ImportError:
                reader = _read_pdf_with_pypdf(content)
                return reader
            with pymupdf.open(stream=content, filetype="pdf") as document:
                if len(document) > 100:
                    return "", "The PDF has more than 100 pages."
                text = "\n".join(page.get_text() for page in document)
        else:
            document = Document(BytesIO(content))
            paragraphs = [paragraph.text for paragraph in document.paragraphs]
            table_text = [
                cell.text
                for table in document.tables
                for row in table.rows
                for cell in row.cells
            ]
            text = "\n".join(paragraphs + table_text)
    except (
        BadZipFile,
        LargeZipFile,
        PackageNotFoundError,
        PdfReadError,
        XMLSyntaxError,
        OSError,
        RuntimeError,
        ValueError,
    ):
        return "", "The file could not be read. Please review it manually."
    return text.strip(), ""


def _read_pdf_with_pypdf(content: bytes) -> tuple[str, str]:
    """Keep PDF extraction available when PyMuPDF's native runtime is missing."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "PDF extraction is unavailable. Please review this file manually."
    try:
        reader = PdfReader(BytesIO(content))
        if len(reader.pages) > 100:
            return "", "The PDF has more than 100 pages."
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except (PdfReadError, OSError, ValueError):
        return "", "The file could not be read. Please review it manually."
    return text.strip(), ""


def _find_name(text: str) -> str:
    for line in text.splitlines()[:12]:
        candidate = " ".join(line.split()).strip(" |,-")
        if (
            1 < len(candidate) <= 70
            and len(candidate.split()) <= 5
            and not _NAME_EXCLUSIONS.search(candidate)
            and re.search(r"[A-Za-z]", candidate)
        ):
            return candidate
    return ""


def _find_skills(text: str, requested_skills: Iterable[str]) -> list[str]:
    found = {
        skill.casefold(): SKILL_LABELS[skill]
        for skill, aliases in SKILL_ALIASES.items()
        if any(_contains_phrase(text, alias) for alias in aliases)
    }
    for skill in requested_skills:
        skill = skill.strip()
        if skill and _contains_phrase(text, skill):
            found.setdefault(skill.casefold(), skill)
    return sorted(found.values(), key=str.casefold)


def _find_education(text: str) -> str:
    matches = [
        " ".join(line.split())
        for line in text.splitlines()
        if any(term in line.casefold() for term in EDUCATION_TERMS)
    ]
    return "; ".join(dict.fromkeys(matches[:3]))


def _find_experience(text: str) -> str:
    matches = re.findall(
        r"\b(\d+(?:\.\d+)?)\+?\s+years?\b",
        text,
        flags=re.IGNORECASE,
    )
    if not matches:
        return ""
    years = max(float(value) for value in matches)
    display = str(int(years)) if years.is_integer() else str(years)
    return f"{display} years mentioned"


def parse_resume(
    content: bytes,
    extension: str,
    requested_skills: Iterable[str] = (),
) -> ResumeData:
    """Extract basic resume fields without inferring sensitive characteristics."""
    text, parse_error = _extract_text(content, extension)
    if not text:
        return ResumeData(
            text="",
            name="Name not detected",
            skills=[],
            education="",
            experience="",
            review_required=True,
            review_reason=parse_error or "No readable text was extracted.",
        )

    name = _find_name(text)
    skills = _find_skills(text, requested_skills)
    reasons = []
    if not name:
        reasons.append("Candidate name could not be identified")
    if not skills:
        reasons.append("No recognizable skills were found")
    return ResumeData(
        text=text,
        name=name or "Name not detected",
        skills=skills,
        education=_find_education(text),
        experience=_find_experience(text),
        review_required=bool(reasons),
        review_reason="; ".join(reasons),
    )
