"""Quick test: run pipeline once without Telegram bot."""
import sys
import yaml
from pathlib import Path
from loguru import logger
from config import settings, BASE_DIR
from database import init_database
from hh_client import HHClient
from analyzer import VacancyAnalyzer
from pipeline import run_search_pipeline
from reporter import generate_report

logger.remove()
logger.add(sys.stderr, level="DEBUG")

profile_path = BASE_DIR / "search_profile.yaml"
with open(profile_path, "r", encoding="utf-8") as f:
    profile = yaml.safe_load(f)

session_factory = init_database(settings.database_url)
hh = HHClient(settings.hh_access_token)

analyzer = None
if profile.get("resume_text") or profile.get("skills"):
    analyzer = VacancyAnalyzer(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        resume_text=profile.get("resume_text", ""),
        skills=profile.get("skills", []),
        api_key=settings.llm_api_key,
        preferences=profile.get("preferences", ""),
    )

logger.info(f"LLM endpoint: {analyzer._endpoint if analyzer else 'N/A'}")
logger.info(f"LLM model: {settings.llm_model}")
logger.info(f"LLM mode: {settings.llm_mode}, batch_size: {settings.llm_batch_size}")
logger.info(f"Experience filter: {profile.get('experience')}")
logger.info(f"Salary filter: >= {profile.get('salary_min', 0)} RUR, include_no_salary={profile.get('include_no_salary', True)}")

TEST_QUERIES = profile["queries"][:2]  # only first 2 queries for test
TEST_MAX_PAGES = 1                     # 1 page = up to 100 vacancies

logger.info(f"TEST MODE: queries={TEST_QUERIES}, max_pages={TEST_MAX_PAGES}")

matched = run_search_pipeline(
    hh=hh,
    analyzer=analyzer,
    session_factory=session_factory,
    queries=TEST_QUERIES,
    area=profile.get("area_id", 1),
    experience=profile.get("experience"),
    salary_min=profile.get("salary_min", 0),
    include_no_salary=profile.get("include_no_salary", True),
    fetch_details=profile.get("fetch_details", True),
    max_pages=TEST_MAX_PAGES,
    llm_mode=settings.llm_mode,
    batch_size=settings.llm_batch_size,
)

logger.info(f"=== DONE: {len(matched)} suitable vacancies ===")
for v in matched[:10]:
    logger.info(f"  ✅ {v.title} @ {v.company_name} — {v.match_comment}")
