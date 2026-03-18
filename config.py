import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    meta_url: str
    cache_ttl_seconds: int


def load_settings() -> Settings:
    load_dotenv()

    bot_token = os.getenv("BOT_TOKEN")
    if not bot_token:
        raise RuntimeError("BOT_TOKEN is not set (put it into .env).")

    meta_url = os.getenv("META_URL", "https://dota2protracker.com/meta/trends")
    cache_ttl_seconds = int(os.getenv("META_CACHE_TTL_SECONDS", str(6 * 60 * 60)))

    return Settings(
        bot_token=bot_token,
        meta_url=meta_url,
        cache_ttl_seconds=cache_ttl_seconds,
    )

