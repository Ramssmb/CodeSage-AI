from pathlib import PurePosixPath

from app.services.repository_ingestion_service import filter_repository_file

SOURCE_LANGUAGES = {
    "Python",
    "C",
    "C++",
    "Java",
    "JavaScript",
    "TypeScript",
    "SQL",
    "HTML",
    "CSS",
}


def detect_language(path: str) -> str | None:
    if not path or PurePosixPath(path).is_absolute():
        return None
    language = filter_repository_file(path)
    return language if language in SOURCE_LANGUAGES else None
