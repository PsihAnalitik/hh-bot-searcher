from pathlib import Path
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    hh_client_id: str = ""
    hh_client_secret: str = ""
    hh_access_token: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_proxy: str = ""

    llm_base_url: str = "http://localhost:11434"
    llm_model: str = "qwen3:32b"
    llm_api_key: str = ""
    llm_mode: str = "batch"
    llm_batch_size: int = 15
    llm_max_workers: int = 5

    fuzzy_threshold_green: int = 60
    fuzzy_threshold_red: int = 30
    quick_filter_batch_size: int = 80

    database_url: str = f"sqlite:///{BASE_DIR / 'vacancies.db'}"

    schedule_hour: int = 9
    schedule_minute: int = 0

    model_config = {
        "env_file": BASE_DIR / ".env",
        "env_file_encoding": "utf-8",
    }


settings = Settings()
