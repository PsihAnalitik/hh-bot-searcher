import asyncio
import yaml
from pathlib import Path
from loguru import logger
from config import settings, BASE_DIR
from database import init_database
from hh_client import HHClient
from analyzer import VacancyAnalyzer
from pipeline import run_search_pipeline
from reporter import generate_report
from bot import create_bot, set_pipeline_callback, send_scheduled_report
from scheduler import setup_scheduler


def load_search_profile(path: Path | None = None) -> dict:
    if path is None:
        path = BASE_DIR / "search_profile.yaml"
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def build_pipeline_fn(hh, analyzer, session_factory, profile):
    """Build an async callable that runs the full pipeline and returns (matched, report_path)."""
    async def run():
        matched = await run_search_pipeline(
            hh=hh,
            analyzer=analyzer,
            session_factory=session_factory,
            queries=profile["queries"],
            area=profile.get("area_id", 1),
            experience=profile.get("experience"),
            salary_min=profile.get("salary_min", 0),
            include_no_salary=profile.get("include_no_salary", True),
            fetch_details=profile.get("fetch_details", True),
            max_pages=profile.get("max_pages", 5),
            llm_mode=settings.llm_mode,
            batch_size=settings.llm_batch_size,
            max_concurrent=settings.llm_max_workers,
            exclude_categories=profile.get("exclude_categories"),
            exclude_individual_employers=profile.get("exclude_individual_employers", False),
            fuzzy_threshold_green=settings.fuzzy_threshold_green,
            fuzzy_threshold_red=settings.fuzzy_threshold_red,
            quick_filter_batch_size=settings.quick_filter_batch_size,
        )
        report_path = None
        if matched:
            report_path = generate_report(matched)
        return matched, report_path
    return run


async def main():
    logger.add(BASE_DIR / "searcher.log", rotation="10 MB", retention="30 days")
    logger.info("Starting Work Searcher")

    profile = load_search_profile()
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

    pipeline_fn = build_pipeline_fn(hh, analyzer, session_factory, profile)

    if not settings.telegram_bot_token:
        logger.info("No Telegram token — running pipeline once")
        matched, report_path = await pipeline_fn()
        logger.info(f"Done: {len(matched)} vacancies matched")
        if report_path:
            logger.info(f"Report: {report_path}")
        return

    bot, dp = create_bot()
    set_pipeline_callback(pipeline_fn)

    if settings.telegram_chat_id:
        scheduler = setup_scheduler(
            pipeline_fn=pipeline_fn,
            bot=bot,
            chat_id=settings.telegram_chat_id,
            send_report_fn=send_scheduled_report,
        )
        scheduler.start()

    logger.info("Bot polling started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
