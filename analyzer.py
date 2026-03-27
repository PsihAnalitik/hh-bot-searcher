import json
import re
import httpx
from typing import Any
from loguru import logger


class VacancyAnalyzer:
    """Evaluates vacancy relevance using an LLM (OpenAI-compatible or Ollama)."""

    def __init__(
        self,
        base_url: str,
        model: str,
        resume_text: str,
        skills: list[str],
        api_key: str = "",
        preferences: str = "",
    ):
        self._model = model
        self._resume_text = resume_text
        self._skills = skills
        self._preferences = preferences.strip()
        self._candidate_block = self._build_candidate_block()

        base = base_url.rstrip("/")
        self._is_ollama = "11434" in base and "v1" not in base
        if self._is_ollama:
            self._endpoint = f"{base}/api/chat"
        else:
            self._endpoint = f"{base}/chat/completions"

        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(timeout=300.0, headers=headers)

    def _build_candidate_block(self) -> str:
        block = (
            f"РЕЗЮМЕ КАНДИДАТА:\n<resume>{self._resume_text}</resume>\n\n"
            f"НАВЫКИ КАНДИДАТА:\n<skills>{', '.join(self._skills)}</skills>"
        )
        if self._preferences:
            block += f"\n\nДОПОЛНИТЕЛЬНЫЕ ПОЖЕЛАНИЯ кандидата:\n<preferences>{self._preferences}</preferences>"
        return block

    # ── single mode (for SLM) ──────────────────────────────────────────

    async def evaluate(self, vacancy: dict[str, Any]) -> tuple[bool, str]:
        """Evaluate one vacancy. Returns (suitable: bool, reason: str)."""
        prompt = self._build_single_prompt(vacancy)
        try:
            text = await self._call_llm(prompt)
            return self._parse_single(text, vacancy.get("id", "?"))
        except Exception as e:
            logger.error(f"LLM error for vacancy {vacancy.get('id')}: {e}")
            return False, f"Ошибка: {e}"

    def _build_single_prompt(self, v: dict[str, Any]) -> str:
        info = self._vacancy_to_short(v)
        return f"""{self._candidate_block}

ВАКАНСИЯ:
{info}

Подходит ли эта вакансия кандидату по навыкам, резюме и его пожеланиям?
Ответь СТРОГО JSON (без markdown):
{{"suitable": true, "reason": "Краткое обоснование на русском (1 предложение)"}}"""

    def _parse_single(self, text: str, vid: str = "?") -> tuple[bool, str]:
        obj = self._extract_json_object(text)
        if obj and "suitable" in obj:
            return bool(obj["suitable"]), obj.get("reason", "")
        logger.warning(f"Cannot parse single LLM response for {vid}: {text[:200]}")
        return False, "Не удалось распарсить ответ"

    # ── batch mode ─────────────────────────────────────────────────────

    async def evaluate_batch(self, vacancies: list[dict[str, Any]]) -> dict[str, tuple[bool, str]]:
        """
        Evaluate multiple vacancies in one LLM call.
        Returns {vacancy_id: (suitable, reason)}.
        """
        prompt = self._build_batch_prompt(vacancies)
        ids = [str(v.get("id", "?")) for v in vacancies]

        try:
            text = await self._call_llm(prompt)
            return self._parse_batch(text, ids)
        except Exception as e:
            logger.error(f"LLM batch error: {e}")
            return {vid: (False, f"Ошибка: {e}") for vid in ids}

    def _build_batch_prompt(self, vacancies: list[dict[str, Any]]) -> str:
        items = []
        for v in vacancies:
            items.append(f"[ID={v.get('id', '?')}]\n{self._vacancy_to_short(v)}")
        vacancies_block = "\n---\n".join(items)

        return f"""{self._candidate_block}

СПИСОК ВАКАНСИЙ ДЛЯ ОЦЕНКИ:
{vacancies_block}

Для каждой вакансии определи, подходит ли она кандидату.

ПРАВИЛА ОЦЕНКИ:
<правила>
1. Вакансия подходит ТОЛЬКО если профессия и обязанности совпадают с опытом работы кандидата из резюме.
2. Кандидат должен РЕАЛЬНО уметь выполнять основные обязанности вакансии (не «мог бы научиться», а уже умеет).
3. Совпадение отдельных слов (например, «обучение», «коммуникация», «проект») в разных профессиональных контекстах НЕ делает вакансию подходящей.
4. Описание вакансии (обязанности / чем предстоит заниматься) ДОЛЖНЫ соответствовать пожеланиям кандидата (preferences).
</правила>

Ответь СТРОГО JSON-массивом (без markdown, без пояснений вне массива):
[
  {{"id": "123", "suitable": true, "reason": "Краткое обоснование"}},
  {{"id": "456", "suitable": false, "reason": "Краткое обоснование"}}
]"""

    def _parse_batch(self, text: str, expected_ids: list[str]) -> dict[str, tuple[bool, str]]:
        results: dict[str, tuple[bool, str]] = {}

        arr = self._extract_json_array(text)
        if arr:
            for item in arr:
                vid = str(item.get("id", ""))
                suitable = bool(item.get("suitable", False))
                reason = item.get("reason", "")
                results[vid] = (suitable, reason)

        for vid in expected_ids:
            if vid not in results:
                logger.warning(f"LLM batch: missing result for vacancy {vid}")
                results[vid] = (False, "LLM не вернул результат")

        return results

    # ── quick title-only filter (stage 2 of funnel) ─────────────────────

    async def quick_filter_batch(
        self, vacancy_titles: list[tuple[str, str]], queries: list[str],
    ) -> dict[str, bool]:
        """
        Lightweight LLM check: are these vacancy titles relevant to search queries?
        vacancy_titles: list of (vacancy_id, title_text)
        Returns {vacancy_id: relevant (bool)}.
        """
        titles_block = "\n".join(
            f"[ID={vid}] {title}" for vid, title in vacancy_titles
        )
        queries_block = "\n".join(f"- {q}" for q in queries)

        prompt = f"""Поисковые запросы кандидата:
{queries_block}

Для каждой вакансии определи: может ли она ТЕОРЕТИЧЕСКИ подходить хотя бы под один поисковый запрос?
Отвечай СТРОГО JSON-массивом:
[{{"id": "...", "relevant": true}}, {{"id": "...", "relevant": false}}]

Вакансии:
{titles_block}"""

        try:
            text = await self._call_llm(prompt)
            return self._parse_quick_filter(text, [vid for vid, _ in vacancy_titles])
        except Exception as e:
            logger.error(f"Quick filter LLM error: {e}")
            return {vid: True for vid, _ in vacancy_titles}

    def _parse_quick_filter(self, text: str, expected_ids: list[str]) -> dict[str, bool]:
        results: dict[str, bool] = {}
        arr = self._extract_json_array(text)
        if arr:
            for item in arr:
                vid = str(item.get("id", ""))
                results[vid] = bool(item.get("relevant", True))
        for vid in expected_ids:
            if vid not in results:
                results[vid] = True
        return results

    # ── shared helpers ─────────────────────────────────────────────────

    def _vacancy_to_short(self, v: dict[str, Any]) -> str:
        """Compact text representation of a vacancy for LLM prompt."""
        title = v.get("name", "")
        company = (v.get("employer") or {}).get("name", "")
        exp = v.get("experience", {})
        exp_name = exp.get("name", "") if isinstance(exp, dict) else str(exp)
        snippet = v.get("snippet") or {}
        req = snippet.get("requirement", "") or ""
        resp = snippet.get("responsibility", "") or ""

        key_skills = v.get("key_skills", [])
        skills = ", ".join(s.get("name", "") for s in key_skills) if key_skills else ""

        work_fmt = v.get("work_format", [])
        fmt = ", ".join(f.get("name", "") for f in work_fmt) if work_fmt else ""

        area = (v.get("area") or {}).get("name", "")
        address = v.get("address") or {}
        addr_str = address.get("raw", "") or address.get("city", "") or ""
        metro_list = address.get("metro_stations") or []
        metro = ", ".join(s.get("station_name", "") for s in metro_list[:3]) if metro_list else ""

        employer = v.get("employer") or {}
        emp_type = employer.get("type", "")

        lines = [f"Название: {title}", f"Компания: {company}"]
        if emp_type:
            lines.append(f"Тип работодателя: {emp_type}")
        if area:
            lines.append(f"Город: {area}")
        if addr_str:
            lines.append(f"Адрес: {addr_str}")
        if metro:
            lines.append(f"Метро: {metro}")
        if exp_name:
            lines.append(f"Опыт: {exp_name}")
        if fmt:
            lines.append(f"Формат: {fmt}")
        if skills:
            lines.append(f"Навыки: {skills}")
        if req:
            lines.append(f"Требования: {req}")
        if resp:
            lines.append(f"Обязанности: {resp}")
        return "\n".join(lines)

    async def _call_llm(self, prompt: str) -> str:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Ты — строгий эксперт по подбору персонала. "
                        "Твоя задача — определить, сможет ли кандидат РЕАЛЬНО выполнять обязанности вакансии "
                        "на основе своего ОПЫТА РАБОТЫ и ПРОФЕССИОНАЛЬНЫХ НАВЫКОВ. "
                        "Поверхностное совпадение отдельных слов (например, 'обучение' в разных контекстах) — НЕ является основанием для положительной оценки. "
                        "Отвечай ТОЛЬКО валидным JSON. Никакого markdown."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }

        resp = await self._client.post(self._endpoint, json=payload)
        resp.raise_for_status()

        data = resp.json()

        # OpenAI-compatible format
        choices = data.get("choices")
        if choices and len(choices) > 0:
            return choices[0].get("message", {}).get("content", "")

        # Ollama format
        if "message" in data and "content" in data["message"]:
            return data["message"]["content"]
        if "response" in data:
            return data["response"]

        raise ValueError(f"Unexpected LLM response: {list(data.keys())}")

    def _extract_json_object(self, text: str) -> dict | None:
        match = re.search(r'\{[^{}]*"suitable"[^{}]*\}', text)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
        try:
            return json.loads(text.strip())
        except json.JSONDecodeError:
            return None

    def _extract_json_array(self, text: str) -> list | None:
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if match:
            try:
                result = json.loads(match.group())
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                pass
        try:
            result = json.loads(text.strip())
            if isinstance(result, list):
                return result
        except json.JSONDecodeError:
            pass
        return None

    async def close(self):
        await self._client.aclose()
