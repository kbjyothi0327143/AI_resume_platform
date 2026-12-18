"""Transparent job-related candidate scoring."""

import re

from resume_parser import SKILL_ALIASES


SENSITIVE_TERMS = (
    "age",
    "birth",
    "caste",
    "citizenship",
    "color",
    "colour",
    "date of birth",
    "disability",
    "disabled",
    "ethnic",
    "ethnicity",
    "female",
    "family",
    "family status",
    "gender",
    "genetic",
    "height",
    "marital",
    "married",
    "male",
    "man",
    "men",
    "medical",
    "national origin",
    "national",
    "origin",
    "nationality",
    "photograph",
    "photo",
    "picture",
    "pregnancy",
    "pregnant",
    "non-binary",
    "nonbinary",
    "pronouns",
    "race",
    "religion",
    "religious",
    "sex",
    "sexual",
    "sexual orientation",
    "orientation",
    "date",
    "status",
    "veteran",
    "transgender",
    "weight",
    "woman",
    "women",
)

_STOP_WORDS = {
    "about", "after", "also", "and", "are", "as", "at", "be", "been",
    "being", "but", "by", "can", "candidate", "candidates", "do", "for",
    "from", "has", "have", "in", "into", "is", "it", "its", "job", "of",
    "on", "or", "our", "role", "that", "the", "their", "this", "to", "we",
    "will", "with", "you", "your", "years", "work", "working",
}


def contains_sensitive_terms(value: str) -> bool:
    """Identify protected or sensitive traits that must not affect matching."""
    for term in SENSITIVE_TERMS:
        pattern = r"(?<![\w])" + re.escape(term).replace(r"\ ", r"\s+") + r"(?![\w])"
        if re.search(pattern, value, flags=re.IGNORECASE):
            return True
    return False


def _without_sensitive_terms(value: str) -> str:
    for term in SENSITIVE_TERMS:
        pattern = r"(?<![\w])" + re.escape(term).replace(r"\ ", r"\s+") + r"(?![\w])"
        value = re.sub(pattern, " ", value, flags=re.IGNORECASE)
    return value


def normalize_required_skills(value: str) -> list[str]:
    """Split comma- or line-separated skills and remove duplicate entries."""
    skills = []
    seen = set()
    for item in re.split(r"[,;\n]+", value):
        skill = " ".join(item.split()).strip()
        if skill and skill.casefold() not in seen:
            seen.add(skill.casefold())
            skills.append(skill)
    return skills


def _description_keywords(description: str) -> list[str]:
    safe_description = _without_sensitive_terms(description)
    words = re.findall(r"[a-z][a-z0-9+#.]*", safe_description.casefold())
    counts = {}
    for word in words:
        if len(word) >= 3 and word not in _STOP_WORDS:
            counts[word] = counts.get(word, 0) + 1
    return sorted(counts, key=lambda word: (-counts[word], word))[:15]


def _skill_key(skill: str) -> str:
    value = skill.strip().casefold()
    for canonical, aliases in SKILL_ALIASES.items():
        if value == canonical.casefold() or any(
            value == alias.casefold() for alias in aliases
        ):
            return canonical.casefold()
    return value


def score_candidate(
    resume_text: str,
    candidate_skills: list[str],
    required_skills: list[str],
    job_description: str,
) -> dict:
    """Return a 0–100 score, a breakdown, and a human-readable explanation."""
    if not resume_text.strip():
        return {
            "score": 0.0,
            "matched_skills": [],
            "missing_skills": list(required_skills),
            "explanation": "Resume text could not be reliably assessed; manual review is required.",
        }

    required_skills = [
        skill for skill in required_skills
        if not contains_sensitive_terms(skill)
    ]
    candidate_skill_keys = {_skill_key(skill) for skill in candidate_skills}
    matched = [
        skill for skill in required_skills
        if _skill_key(skill) in candidate_skill_keys
    ]
    missing = [
        skill for skill in required_skills
        if _skill_key(skill) not in candidate_skill_keys
    ]

    keywords = _description_keywords(job_description)
    resume_words = set(re.findall(r"[a-z][a-z0-9+#.]*", resume_text.casefold()))
    matched_keywords = [word for word in keywords if word in resume_words]
    keyword_score = len(matched_keywords) / len(keywords) if keywords else 0.0

    if required_skills:
        skills_score = len(matched) / len(required_skills)
        score = 100 * (0.8 * skills_score + 0.2 * keyword_score)
        explanation = (
            f"{len(matched)} of {len(required_skills)} required skills matched "
            f"(80% of the score); "
            f"{len(matched_keywords)} of {len(keywords)} job-description keywords "
            f"matched (20%)."
        )
    else:
        score = 100 * keyword_score
        explanation = (
            f"{len(matched_keywords)} of {len(keywords)} job-description keywords "
            "matched (100% of the score; no required skills were specified)."
        )

    return {
        "score": round(score, 1),
        "matched_skills": matched,
        "missing_skills": missing,
        "explanation": explanation,
    }
