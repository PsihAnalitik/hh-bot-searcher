import asyncio
import re
from html import unescape
from datetime import datetime
from typing import Any
from sqlalchemy.orm import Session, sessionmaker
from loguru import logger
from rapidfuzz import fuzz, process as rfprocess
from hh_client import HHClient
from analyzer import VacancyAnalyzer
from models import Vacancy
from reporter import generate_report


def strip_html(html: str) -> str:
    text = unescape(html)
    text = re.sub(r"<br\s*/?>", "\n", text)
    text = re.sub(r"<li>", "\n• ", text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _extract_names(items: list[dict] | None) -> str:
    if not items:
        return ""
    return ", ".join(item.get("name", "") for item in items)


def _parse_datetime(dt_str: str | None) -> datetime | None:
    if not dt_str:
        return None
    try:
        return datetime.fromisoformat(dt_str)
    except ValueError:
        return None


def raw_to_vacancy(raw: dict[str, Any], description: str = "") -> Vacancy:
    """Convert raw API response dict into a Vacancy ORM object."""
    salary = raw.get("salary") or {}
    experience = raw.get("experience") or {}
    employer = raw.get("employer") or {}
    snippet = raw.get("snippet") or {}

    key_skills = raw.get("key_skills", [])
    skills_str = ", ".join(s.get("name", "") for s in key_skills) if key_skills else ""

    return Vacancy(
        hh_id=str(raw["id"]),
        title=raw.get("name", ""),
        company_name=employer.get("name", ""),
        url=raw.get("alternate_url", ""),
        salary_from=salary.get("from"),
        salary_to=salary.get("to"),
        salary_currency=salary.get("currency"),
        salary_gross=salary.get("gross"),
        experience=experience.get("name", "") if isinstance(experience, dict) else "",
        work_format=_extract_names(raw.get("work_format")),
        schedule=_extract_names(raw.get("work_schedule_by_days")),
        working_hours=_extract_names(raw.get("working_hours")),
        employment_form=_extract_names([raw["employment_form"]]) if raw.get("employment_form") else "",
        accept_labor_contract=raw.get("accept_labor_contract", False),
        area=(raw.get("area") or {}).get("name", ""),
        description=strip_html(description) if description else "",
        key_skills=skills_str,
        snippet_requirement=snippet.get("requirement", "") or "",
        snippet_responsibility=snippet.get("responsibility", "") or "",
        published_at=_parse_datetime(raw.get("published_at")),
        found_at=datetime.utcnow(),
    )


def _chunks(items: list, size: int):
    """Split list into chunks of given size."""
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _save_vacancy(session_factory: sessionmaker[Session], vacancy: Vacancy) -> None:
    """Insert or update vacancy by hh_id (upsert)."""
    with session_factory() as session:
        existing = session.query(Vacancy).filter_by(hh_id=vacancy.hh_id).first()
        if existing:
            existing.title = vacancy.title
            existing.company_name = vacancy.company_name
            existing.url = vacancy.url
            existing.salary_from = vacancy.salary_from
            existing.salary_to = vacancy.salary_to
            existing.salary_currency = vacancy.salary_currency
            existing.salary_gross = vacancy.salary_gross
            existing.experience = vacancy.experience
            existing.work_format = vacancy.work_format
            existing.schedule = vacancy.schedule
            existing.working_hours = vacancy.working_hours
            existing.employment_form = vacancy.employment_form
            existing.area = vacancy.area
            existing.description = vacancy.description
            existing.key_skills = vacancy.key_skills
            existing.snippet_requirement = vacancy.snippet_requirement
            existing.snippet_responsibility = vacancy.snippet_responsibility
            existing.is_suitable = vacancy.is_suitable
            existing.match_comment = vacancy.match_comment
        else:
            session.add(vacancy)
        session.commit()


def _passes_salary_filter(
    raw: dict[str, Any],
    salary_min: int,
    include_no_salary: bool,
) -> bool:
    """Check if vacancy passes the salary filter."""
    salary = raw.get("salary")
    if not salary:
        return include_no_salary

    sal_from = salary.get("from") or 0
    sal_to = salary.get("to") or 0
    best = max(sal_from, sal_to)

    if salary.get("currency") != "RUR":
        return True

    return best >= salary_min


# ── Individual employer filter ─────────────────────────────────────────

def _is_individual_employer(raw: dict[str, Any]) -> bool:
    employer = raw.get("employer") or {}
    emp_type = employer.get("type", "")
    emp_name = (employer.get("name") or "").strip()
    if emp_type == "individual":
        return True
    if emp_name.startswith("ИП "):
        return True
    if "(ИП " in emp_name:
        return True
    return False


def _apply_individual_filter(
    all_raw: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    passed = {vid: raw for vid, raw in all_raw.items() if not _is_individual_employer(raw)}
    dropped = len(all_raw) - len(passed)
    if dropped > 0:
        logger.info(f"Individual employer filter: dropped {dropped}, kept {len(passed)}")
    return passed


# ── Stage 1: NLP category filter ──────────────────────────────────────

def _build_exclude_keywords(exclude_categories: dict[str, list[str]]) -> dict[str, list[str]]:
    """Normalize keywords to lowercase, grouped by category."""
    return {
        cat: [kw.lower() for kw in keywords]
        for cat, keywords in exclude_categories.items()
    }


def _apply_category_filter(
    all_raw: dict[str, dict[str, Any]],
    exclude_categories: dict[str, list[str]],
) -> dict[str, dict[str, Any]]:
    """Drop vacancies whose title matches any excluded keyword. Logs per-category stats."""
    normalized = _build_exclude_keywords(exclude_categories)
    category_counts: dict[str, int] = {cat: 0 for cat in normalized}
    passed: dict[str, dict[str, Any]] = {}

    for vid, raw in all_raw.items():
        title = (raw.get("name") or "").lower()
        blocked = False
        for cat, keywords in normalized.items():
            if any(kw in title for kw in keywords):
                category_counts[cat] += 1
                blocked = True
                break
        if not blocked:
            passed[vid] = raw

    dropped = len(all_raw) - len(passed)
    if dropped > 0:
        breakdown = ", ".join(f"{cat}: {cnt}" for cat, cnt in category_counts.items() if cnt > 0)
        logger.info(f"Stage 1 (NLP filter): dropped {dropped} ({breakdown}), kept {len(passed)}")
    else:
        logger.info("Stage 1 (NLP filter): nothing to drop")

    return passed


# ── Stage 2: Fuzzy scoring + quick LLM filter ─────────────────────────

def _fuzzy_score_title(title: str, queries_lower: list[str]) -> float:
    """Best fuzzy partial_ratio score of title against any query."""
    if not queries_lower:
        return 0.0
    result = rfprocess.extractOne(title.lower(), queries_lower, scorer=fuzz.partial_ratio)
    return result[1] if result else 0.0


async def _apply_fuzzy_filter(
    all_raw: dict[str, dict[str, Any]],
    queries: list[str],
    analyzer: VacancyAnalyzer,
    threshold_green: int,
    threshold_red: int,
    quick_batch_size: int,
    max_concurrent: int,
) -> dict[str, dict[str, Any]]:
    """
    Stage 2 of the funnel:
    - score >= threshold_green: pass (green zone)
    - score < threshold_red: drop (red zone)
    - in between: send titles to LLM for quick relevance check (grey zone)
    """
    queries_lower = [q.lower() for q in queries]

    green: dict[str, dict[str, Any]] = {}
    red_count = 0
    grey: list[tuple[str, dict[str, Any]]] = []

    for vid, raw in all_raw.items():
        title = raw.get("name") or ""
        score = _fuzzy_score_title(title, queries_lower)
        if score >= threshold_green:
            green[vid] = raw
        elif score < threshold_red:
            red_count += 1
        else:
            grey.append((vid, raw))

    logger.info(
        f"Stage 2 (fuzzy): green={len(green)}, grey={len(grey)}, "
        f"red(dropped)={red_count}"
    )

    if not grey:
        return green

    # Send grey zone titles to LLM for quick check
    grey_titles = [(vid, raw.get("name", "")) for vid, raw in grey]
    grey_chunks = list(_chunks(grey_titles, quick_batch_size))
    semaphore = asyncio.Semaphore(max_concurrent)

    async def _check_chunk(chunk: list[tuple[str, str]]):
        async with semaphore:
            return await analyzer.quick_filter_batch(chunk, queries)

    tasks = [_check_chunk(chunk) for chunk in grey_chunks]
    logger.info(f"Stage 2 (LLM quick filter): checking {len(grey_titles)} grey-zone titles in {len(grey_chunks)} batches...")
    results_list = await asyncio.gather(*tasks, return_exceptions=True)

    merged_verdicts: dict[str, bool] = {}
    for result in results_list:
        if isinstance(result, BaseException):
            logger.error(f"Quick filter chunk failed: {result}")
            continue
        merged_verdicts.update(result)

    passed_grey = 0
    dropped_grey = 0
    for vid, raw in grey:
        if merged_verdicts.get(vid, True):
            green[vid] = raw
            passed_grey += 1
        else:
            dropped_grey += 1

    logger.info(f"Stage 2 (LLM quick filter): passed={passed_grey}, dropped={dropped_grey}")
    return green


# ── Main pipeline ─────────────────────────────────────────────────────

async def run_search_pipeline(
    hh: HHClient,
    analyzer: VacancyAnalyzer | None,
    session_factory: sessionmaker[Session],
    queries: list[str],
    area: int | str = 1,
    experience: str | None = None,
    salary_min: int = 0,
    include_no_salary: bool = True,
    fetch_details: bool = True,
    max_pages: int | None = 5,
    llm_mode: str = "batch",
    batch_size: int = 15,
    max_concurrent: int = 5,
    exclude_categories: dict[str, list[str]] | None = None,
    exclude_individual_employers: bool = False,
    fuzzy_threshold_green: int = 60,
    fuzzy_threshold_red: int = 30,
    quick_filter_batch_size: int = 80,
) -> list[Vacancy]:
    """
    Full async search pipeline with 3-stage funnel:

    1. Search + deduplicate + salary filter
    2. Stage 1: NLP category filter (keyword match on title)
    3. Skip already known vacancies
    4. Stage 2: Fuzzy scoring + quick LLM filter (if too many remain)
    5. Fetch vacancy details
    6. Stage 3: Full LLM evaluation (parallel across chunks)
    7. Save to DB + generate report

    Returns list of suitable vacancies.
    """
    # ── Search & deduplicate ──
    all_raw: dict[str, dict[str, Any]] = {}

    for query in queries:
        logger.info(f"Searching: '{query}', area={area}, experience={experience}")
        items = await hh.search_vacancies(
            text=query, area=area, experience=experience, max_pages=max_pages,
        )
        for item in items:
            vid = str(item["id"])
            if vid not in all_raw:
                all_raw[vid] = item

    logger.info(f"Found {len(all_raw)} unique vacancies across {len(queries)} queries")

    # ── Salary filter ──
    if salary_min > 0:
        before = len(all_raw)
        all_raw = {
            vid: data for vid, data in all_raw.items()
            if _passes_salary_filter(data, salary_min, include_no_salary)
        }
        filtered_out = before - len(all_raw)
        logger.info(f"Salary filter (>= {salary_min:,} RUR): kept {len(all_raw)}, filtered out {filtered_out}")

    # ── Individual employer (ИП) filter ──
    if exclude_individual_employers:
        all_raw = _apply_individual_filter(all_raw)

    # ── Stage 1: NLP category filter ──
    if exclude_categories:
        all_raw = _apply_category_filter(all_raw, exclude_categories)

    # ── Skip already known ──
    with session_factory() as session:
        existing_ids = {
            row[0]
            for row in session.query(Vacancy.hh_id).filter(
                Vacancy.hh_id.in_(list(all_raw.keys()))
            ).all()
        }

    new_raw = {vid: data for vid, data in all_raw.items() if vid not in existing_ids}
    logger.info(f"New vacancies to process: {len(new_raw)} (skipped {len(existing_ids)} known)")

    if not new_raw:
        logger.info("No new vacancies found")
        return []

    # ── Stage 2: Fuzzy + quick LLM filter (conditional) ──
    stage2_threshold = batch_size * 20
    if analyzer and len(new_raw) > stage2_threshold:
        logger.info(
            f"Stage 2 triggered: {len(new_raw)} vacancies > threshold {stage2_threshold}"
        )
        new_raw = await _apply_fuzzy_filter(
            new_raw, queries, analyzer,
            threshold_green=fuzzy_threshold_green,
            threshold_red=fuzzy_threshold_red,
            quick_batch_size=quick_filter_batch_size,
            max_concurrent=max_concurrent,
        )
        logger.info(f"After stage 2: {len(new_raw)} vacancies remain for full analysis")
    else:
        logger.info(
            f"Stage 2 skipped: {len(new_raw)} vacancies <= threshold {stage2_threshold}"
        )

    if not new_raw:
        logger.info("No vacancies left after filtering")
        return []

    # ── Stage 3: Full LLM analysis ──
    if analyzer and llm_mode == "batch":
        matched = await _process_batch(
            new_raw, hh, analyzer, session_factory, fetch_details, batch_size, max_concurrent,
        )
    else:
        matched = await _process_single(new_raw, hh, analyzer, session_factory, fetch_details)

    if matched:
        report_path = generate_report(matched)
        logger.info(f"Report generated: {report_path}")

    return matched


# ── Stage 3 implementation ────────────────────────────────────────────

async def _fetch_all_details(
    items: list[tuple[str, dict[str, Any]]],
    hh: HHClient,
) -> dict[str, dict[str, Any]]:
    """Fetch full details for all vacancies (sequential to respect HH rate limits)."""
    details_map: dict[str, dict[str, Any]] = {}
    for vid, _raw in items:
        try:
            details = await hh.get_vacancy(vid)
            details_map[vid] = details
        except Exception as e:
            logger.warning(f"Failed to fetch details for {vid}: {e}")
    return details_map


async def _process_batch(
    new_raw: dict[str, dict[str, Any]],
    hh: HHClient,
    analyzer: VacancyAnalyzer,
    session_factory: sessionmaker[Session],
    fetch_details: bool,
    batch_size: int,
    max_concurrent: int,
) -> list[Vacancy]:
    """Batch mode with parallel LLM evaluation across chunks."""
    items = list(new_raw.items())

    # Phase 1: fetch details sequentially (HH rate limits)
    details_map: dict[str, dict[str, Any]] = {}
    if fetch_details:
        logger.info(f"Fetching details for {len(items)} vacancies...")
        details_map = await _fetch_all_details(items, hh)
        logger.info(f"Fetched details for {len(details_map)}/{len(items)} vacancies")

    # Phase 2: build vacancy objects
    vacancy_entries: list[tuple[Vacancy, dict[str, Any]]] = []
    for vid, raw in items:
        description = ""
        if vid in details_map:
            description = details_map[vid].get("description", "")
            raw["key_skills"] = details_map[vid].get("key_skills", [])
        vacancy = raw_to_vacancy(raw, description)
        vacancy_entries.append((vacancy, raw))

    # Phase 3: parallel LLM evaluation
    chunks = list(_chunks(vacancy_entries, batch_size))
    semaphore = asyncio.Semaphore(max_concurrent)

    async def _eval_chunk(chunk_idx: int, chunk: list[tuple[Vacancy, dict[str, Any]]]):
        chunk_raws = [raw for _, raw in chunk]
        async with semaphore:
            logger.info(f"LLM batch {chunk_idx + 1}/{len(chunks)}: evaluating {len(chunk_raws)} vacancies...")
            return await analyzer.evaluate_batch(chunk_raws)

    tasks = [_eval_chunk(i, chunk) for i, chunk in enumerate(chunks)]
    logger.info(f"Sending {len(chunks)} chunks to LLM (max {max_concurrent} concurrent)...")
    all_verdicts = await asyncio.gather(*tasks, return_exceptions=True)

    # Phase 4: apply verdicts and save to DB (sequential — SQLite safety)
    suitable_vacancies: list[Vacancy] = []
    total = 0

    for chunk, verdicts in zip(chunks, all_verdicts):
        if isinstance(verdicts, BaseException):
            logger.error(f"LLM chunk failed: {verdicts}")
            verdicts = {}

        for vacancy, raw in chunk:
            vid = str(raw["id"])
            suitable, reason = verdicts.get(vid, (False, "Нет ответа"))
            vacancy.is_suitable = suitable
            vacancy.match_comment = reason

            status = "✅" if suitable else "❌"
            logger.info(f"  {status} {vacancy.title} @ {vacancy.company_name}: {reason[:80]}")

            _save_vacancy(session_factory, vacancy)
            total += 1
            if suitable:
                suitable_vacancies.append(vacancy)

    logger.info(
        f"Batch analysis complete: {len(suitable_vacancies)} suitable "
        f"out of {total} total"
    )
    return suitable_vacancies


async def _process_single(
    new_raw: dict[str, dict[str, Any]],
    hh: HHClient,
    analyzer: VacancyAnalyzer | None,
    session_factory: sessionmaker[Session],
    fetch_details: bool,
) -> list[Vacancy]:
    """Single mode: one LLM call per vacancy (or no LLM at all)."""
    suitable_vacancies: list[Vacancy] = []

    for vid, raw in new_raw.items():
        description = ""
        if fetch_details:
            try:
                details = await hh.get_vacancy(vid)
                description = details.get("description", "")
                raw["key_skills"] = details.get("key_skills", [])
            except Exception as e:
                logger.warning(f"Failed to fetch details for {vid}: {e}")

        vacancy = raw_to_vacancy(raw, description)

        if analyzer:
            suitable, reason = await analyzer.evaluate(raw)
            vacancy.is_suitable = suitable
            vacancy.match_comment = reason
            status = "✅" if suitable else "❌"
            logger.info(f"  {status} {vacancy.title} @ {vacancy.company_name}: {reason[:80]}")
        else:
            vacancy.is_suitable = None

        _save_vacancy(session_factory, vacancy)

        if vacancy.is_suitable is None or vacancy.is_suitable:
            suitable_vacancies.append(vacancy)

    logger.info(f"Single analysis complete: {len(suitable_vacancies)} suitable")
    return suitable_vacancies
