from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from loguru import logger
from config import settings


def setup_scheduler(
    pipeline_fn,
    bot,
    chat_id: str,
    send_report_fn,
    hour: int | None = None,
    minute: int | None = None,
) -> AsyncIOScheduler:
    """
    Create a scheduler that runs the pipeline daily and sends results to Telegram.

    Args:
        pipeline_fn: callable that returns (list[Vacancy], Path | None)
        bot: aiogram Bot instance
        chat_id: Telegram chat id to send results to
        send_report_fn: async function(bot, chat_id, matched, report_path)
        hour: hour to run (default from settings)
        minute: minute to run (default from settings)
    """
    scheduler = AsyncIOScheduler()

    run_hour = hour if hour is not None else settings.schedule_hour
    run_minute = minute if minute is not None else settings.schedule_minute

    async def scheduled_job():
        logger.info("Scheduled search started")
        try:
            matched, report_path = await pipeline_fn()
            await send_report_fn(bot, chat_id, matched, report_path)
            logger.info(f"Scheduled search complete: {len(matched)} vacancies")
        except Exception as e:
            logger.error(f"Scheduled search failed: {e}")
            try:
                await bot.send_message(chat_id, f"❌ Ошибка ежедневного поиска: {e}")
            except Exception:
                pass

    scheduler.add_job(
        scheduled_job,
        trigger=CronTrigger(hour=run_hour, minute=run_minute),
        id="daily_search",
        replace_existing=True,
    )

    logger.info(f"Scheduler configured: daily at {run_hour:02d}:{run_minute:02d}")
    return scheduler
