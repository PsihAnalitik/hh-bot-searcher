import asyncio
import time
import httpx
from typing import Any
from loguru import logger


class HHClient:
    """Async client for hh.ru public API (application-level auth)."""

    BASE_URL = "https://api.hh.ru"
    MAX_PER_PAGE = 100
    MAX_RESULTS = 2000
    REQUEST_DELAY = 0.35
    MAX_RETRIES = 3
    RETRY_BACKOFF = (1.0, 2.0, 4.0)

    def __init__(self, access_token: str):
        self._token = access_token
        self._client = httpx.AsyncClient(
            base_url=self.BASE_URL,
            headers={
                "Authorization": f"Bearer {access_token}",
                "User-Agent": "WorkSearcher/1.0",
            },
            timeout=30.0,
        )
        self._last_request_at: float = 0
        self._throttle_lock = asyncio.Lock()

    async def _throttle(self):
        """Ensure minimum delay between requests (async-safe with lock)."""
        async with self._throttle_lock:
            elapsed = time.monotonic() - self._last_request_at
            if elapsed < self.REQUEST_DELAY:
                await asyncio.sleep(self.REQUEST_DELAY - elapsed)
            self._last_request_at = time.monotonic()

    async def _request_with_retry(self, method: str, url: str, **kwargs) -> httpx.Response:
        """Execute request with throttling and retry on 5xx errors."""
        last_exc = None
        for attempt in range(self.MAX_RETRIES):
            await self._throttle()
            try:
                resp = await self._client.request(method, url, **kwargs)
                if resp.status_code < 500:
                    resp.raise_for_status()
                    return resp
                last_exc = httpx.HTTPStatusError(
                    f"Server error '{resp.status_code}'",
                    request=resp.request,
                    response=resp,
                )
            except httpx.TimeoutException as e:
                last_exc = e

            backoff = self.RETRY_BACKOFF[min(attempt, len(self.RETRY_BACKOFF) - 1)]
            logger.warning(
                f"Retry {attempt + 1}/{self.MAX_RETRIES} for {url} "
                f"(waiting {backoff}s): {last_exc}"
            )
            await asyncio.sleep(backoff)

        raise last_exc  # type: ignore[misc]

    async def search_vacancies(
        self,
        text: str,
        area: int | str = 1,
        experience: str | None = None,
        salary: int | None = None,
        schedule: str | None = None,
        employment: str | None = None,
        per_page: int = 100,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Search vacancies with pagination.

        Args:
            text: search query (e.g. "продакт-менеджер")
            area: region id (1 = Moscow)
            experience: noExperience / between1And3 / between3And6 / moreThan6
            salary: minimum salary (filters on API side, only vacancies with stated salary)
            schedule: fullDay / shift / flexible / remote / flyInFlyOut
            employment: full / part / project / volunteer / probation
            per_page: results per page (max 100)
            max_pages: limit number of pages to fetch (None = all available)
        """
        params: dict[str, Any] = {
            "text": text,
            "area": area,
            "per_page": min(per_page, self.MAX_PER_PAGE),
            "page": 0,
            "order_by": "publication_time",
        }
        if experience:
            params["experience"] = experience
        if salary:
            params["salary"] = salary
        if schedule:
            params["schedule"] = schedule
        if employment:
            params["employment"] = employment

        all_items: list[dict[str, Any]] = []

        while True:
            resp = await self._request_with_retry("GET", "/vacancies", params=params)
            data = resp.json()

            items = data.get("items", [])
            all_items.extend(items)

            total_pages = data.get("pages", 0)
            current_page = data.get("page", 0)
            found = data.get("found", 0)

            logger.debug(
                f"Query '{text}': page {current_page + 1}/{total_pages}, "
                f"got {len(items)} items, total found: {found}"
            )

            if current_page + 1 >= total_pages:
                break
            if max_pages and current_page + 1 >= max_pages:
                break
            if len(all_items) >= self.MAX_RESULTS:
                break

            params["page"] = current_page + 1

        logger.info(f"Query '{text}': fetched {len(all_items)} vacancies total")
        return all_items

    async def get_vacancy(self, vacancy_id: str | int) -> dict[str, Any]:
        """Get full vacancy details by id."""
        resp = await self._request_with_retry("GET", f"/vacancies/{vacancy_id}")
        return resp.json()

    async def close(self):
        await self._client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()
