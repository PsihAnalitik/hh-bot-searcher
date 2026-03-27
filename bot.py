from pathlib import Path
from aiogram import Bot, Dispatcher, Router
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import Message, FSInputFile
from aiogram.filters import CommandStart, Command
from loguru import logger
from config import settings
from models import Vacancy


router = Router()

_pipeline_callback = None
_last_report_path: Path | None = None
_last_matched: list[Vacancy] = []


def set_pipeline_callback(callback):
    """Register the pipeline function to be called on /search."""
    global _pipeline_callback
    _pipeline_callback = callback


def _truncate(text: str, max_len: int = 200) -> str:
    if len(text) <= max_len:
        return text
    truncated = text[:max_len].rsplit(" ", 1)[0]
    return truncated + "…"


def _format_hot_list(vacancies: list[Vacancy], limit: int = 5) -> str:
    top = vacancies[:limit]
    if not top:
        return "Подходящих вакансий не найдено."

    lines = [f"🔥 *Топ\\-{len(top)} вакансий:*\n"]
    for i, v in enumerate(top, 1):
        salary = v.salary_display()
        lines.append(
            f"*{i}\\. {_escape_md(v.title)}*\n"
            f"   🏢 {_escape_md(v.company_name)}\n"
            f"   💰 {_escape_md(salary)}\n"
            f"   💬 {_escape_md(_truncate(v.match_comment) if v.match_comment else '')}\n"
            f"   🔗 [Открыть]({v.url})\n"
        )
    return "\n".join(lines)


def _escape_md(text: str) -> str:
    """Escape special characters for MarkdownV2."""
    special = r"_*[]()~`>#+-=|{}.!"
    for ch in special:
        text = text.replace(ch, f"\\{ch}")
    return text


@router.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer(
        "Привет! Я бот для поиска вакансий на hh.ru.\n\n"
        "Команды:\n"
        "/search — запустить поиск вакансий\n"
        "/hot — показать топ-5 вакансий из последнего поиска\n"
        "/status — статус последнего запуска"
    )


@router.message(Command("search"))
async def cmd_search(message: Message):
    if _pipeline_callback is None:
        await message.answer("Pipeline не настроен.")
        return

    await message.answer("⏳ Запускаю поиск вакансий, это может занять несколько минут...")

    try:
        matched, report_path = await _pipeline_callback()

        global _last_matched, _last_report_path
        _last_matched = matched
        _last_report_path = report_path

        if not matched:
            await message.answer("Новых подходящих вакансий не найдено.")
            return

        summary = _format_hot_list(matched)
        await message.answer(summary, parse_mode="MarkdownV2", disable_web_page_preview=True)

        if report_path and report_path.exists():
            doc = FSInputFile(report_path, filename=report_path.name)
            await message.answer_document(doc, caption=f"Полный отчёт: {len(matched)} вакансий")

    except Exception as e:
        logger.error(f"Search pipeline error: {e}")
        await message.answer(f"Ошибка при поиске: {e}")


@router.message(Command("hot"))
async def cmd_hot(message: Message):
    if not _last_matched:
        await message.answer("Нет данных. Сначала запустите /search")
        return
    summary = _format_hot_list(_last_matched)
    await message.answer(summary, parse_mode="MarkdownV2", disable_web_page_preview=True)


@router.message(Command("status"))
async def cmd_status(message: Message):
    if not _last_matched:
        await message.answer("Поиск ещё не запускался.")
        return
    await message.answer(
        f"Последний поиск: найдено {len(_last_matched)} подходящих вакансий.\n"
        f"Отчёт: {'✅ готов' if _last_report_path else '❌ нет'}"
    )


async def send_scheduled_report(bot: Bot, chat_id: str, matched: list[Vacancy], report_path: Path | None):
    """Send report to a specific chat (called by scheduler)."""
    global _last_matched, _last_report_path
    _last_matched = matched
    _last_report_path = report_path

    if not matched:
        await bot.send_message(chat_id, "📋 Ежедневный поиск: новых подходящих вакансий не найдено.")
        return

    summary = _format_hot_list(matched)
    await bot.send_message(chat_id, summary, parse_mode="MarkdownV2", disable_web_page_preview=True)

    if report_path and report_path.exists():
        doc = FSInputFile(report_path, filename=report_path.name)
        await bot.send_document(chat_id, doc, caption=f"Ежедневный отчёт: {len(matched)} вакансий")


def create_bot() -> tuple[Bot, Dispatcher]:
    session = None
    if settings.telegram_proxy:
        session = AiohttpSession(proxy=settings.telegram_proxy)
        logger.info(f"Telegram bot using proxy: {settings.telegram_proxy}")
    bot = Bot(token=settings.telegram_bot_token, session=session)
    dp = Dispatcher()
    dp.include_router(router)
    return bot, dp
