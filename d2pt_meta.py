import asyncio
import re
import time
from urllib.parse import urljoin
from dataclasses import dataclass
from typing import Dict, List, Tuple, Optional
import urllib.request

from config import Settings


@dataclass(frozen=True)
class HeroMeta:
    hero: str
    image_url: Optional[str]
    pick_rate: float
    win_rate: float
    pick_delta: Optional[float] = None
    win_delta: Optional[float] = None


_UA_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class Dota2ProTrackerMetaService:
    def __init__(self, settings: Settings):
        self._settings = settings
        self._lock = asyncio.Lock()
        self._last_updated: float = 0.0
        self._cache_pick: List[HeroMeta] = []
        self._cache_win: List[HeroMeta] = []
        self._cache_score: List[HeroMeta] = []
        self._cache_delta_pick: List[HeroMeta] = []
        self._cache_delta_win: List[HeroMeta] = []
        self._by_hero: Dict[str, HeroMeta] = {}

    async def _fetch_html(self) -> str:
        def fetch() -> str:
            req = urllib.request.Request(self._settings.meta_url, headers=_UA_HEADERS)
            with urllib.request.urlopen(req, timeout=25) as resp:
                return resp.read().decode("utf-8", "ignore")

        return await asyncio.to_thread(fetch)

    @staticmethod
    def _extract_table_html(html: str) -> str:
        hero_cell_idx = html.find('hero-cell')
        if hero_cell_idx == -1:
            return html

        table_start = html.rfind("<table", 0, hero_cell_idx)
        table_end = html.find("</table>", hero_cell_idx)

        if table_start == -1 or table_end == -1:
            return html

        return html[table_start : table_end + len("</table>")]

    @staticmethod
    def _parse_rows(
        table_html: str,
        base_url: str,
    ) -> Dict[str, Tuple[Optional[str], float, Optional[float], float, Optional[float]]]:
        row_re = re.compile(
            r'<td class="hero-cell[^"]*">.*?'
            r'<img[^>]*src="([^"]+)"[^>]*alt="([^"]+)"[^>]*>.*?'
            r'<div class="hidden sm:block[^"]*">([^<]+)</div>.*?'
            r"</td>\s*"
            r'<td class="delta-cell[^"]*">.*?'
            r'<span class="base[^"]*">([\d.]+)%</span>'
            r'(?:.*?<span class="difference[^"]*"[^>]*>([+\-]?[\d.]+)%</span>)?'
            r".*?</td>\s*"
            r'<td class="delta-cell[^"]*">.*?'
            r'<span class="base[^"]*">([\d.]+)%</span>'
            r'(?:.*?<span class="difference[^"]*"[^>]*>([+\-]?[\d.]+)%</span>)?',
            re.DOTALL,
        )

        picked: Dict[str, Dict[str, object]] = {}

        for m in row_re.finditer(table_html):
            img_src = (m.group(1) or "").strip()
            hero_alt = (m.group(2) or "").strip()
            pick = float(m.group(4))
            pick_delta = float(m.group(5)) if m.group(5) is not None else None
            win = float(m.group(6))
            win_delta = float(m.group(7)) if m.group(7) is not None else None

            if not hero_alt:
                continue

            if hero_alt not in picked:
                picked[hero_alt] = {
                    "pick": pick,
                    "pick_delta": pick_delta,
                    "win": win,
                    "win_delta": win_delta,
                    "img": img_src,
                }
            else:
                prev_pick = float(picked[hero_alt]["pick"])
                if pick > prev_pick:
                    picked[hero_alt]["pick"] = pick
                    picked[hero_alt]["pick_delta"] = pick_delta
                elif pick == prev_pick and picked[hero_alt].get("pick_delta") is None and pick_delta is not None:
                    picked[hero_alt]["pick_delta"] = pick_delta

                prev_win = float(picked[hero_alt]["win"])
                if win > prev_win:
                    picked[hero_alt]["win"] = win
                    picked[hero_alt]["win_delta"] = win_delta
                elif win == prev_win and picked[hero_alt].get("win_delta") is None and win_delta is not None:
                    picked[hero_alt]["win_delta"] = win_delta

                if img_src and not picked[hero_alt].get("img"):
                    picked[hero_alt]["img"] = img_src

        out: Dict[str, Tuple[Optional[str], float, Optional[float], float, Optional[float]]] = {}
        for hero, v in picked.items():
            img_src = v.get("img")
            image_url = urljoin(base_url, str(img_src)) if img_src else None
            out[hero] = (
                image_url,
                float(v["pick"]),
                v.get("pick_delta"),
                float(v["win"]),
                v.get("win_delta"),
            )
        return out

    async def _refresh_if_needed(self) -> None:
        now = time.time()
        if self._last_updated and (now - self._last_updated) < self._settings.cache_ttl_seconds:
            return

        async with self._lock:
            now = time.time()
            if self._last_updated and (now - self._last_updated) < self._settings.cache_ttl_seconds:
                return

            html = await self._fetch_html()
            table_html = self._extract_table_html(html)
            parsed = self._parse_rows(table_html, base_url="https://dota2protracker.com")

            items: List[HeroMeta] = []
            for hero, (image_url, pick, pick_delta, win, win_delta) in parsed.items():
                items.append(
                    HeroMeta(
                        hero=hero,
                        image_url=image_url,
                        pick_rate=pick,
                        pick_delta=pick_delta,
                        win_rate=win,
                        win_delta=win_delta,
                    )
                )

            self._cache_pick = sorted(items, key=lambda x: (-x.pick_rate, -x.win_rate))
            self._cache_win = sorted(items, key=lambda x: (-x.win_rate, -x.pick_rate))
            self._cache_score = sorted(
                items,
                key=lambda x: (-(x.win_rate * x.pick_rate), -(x.win_rate)),
            )

            def _delta_pick_value(h: HeroMeta) -> float:
                return h.pick_delta if h.pick_delta is not None else float("-inf")

            def _delta_win_value(h: HeroMeta) -> float:
                return h.win_delta if h.win_delta is not None else float("-inf")

            self._cache_delta_pick = sorted(items, key=lambda x: (-_delta_pick_value(x), -(x.win_rate)))
            self._cache_delta_win = sorted(items, key=lambda x: (-_delta_win_value(x), -(x.pick_rate)))

            self._by_hero = {h.hero: h for h in items}
            self._last_updated = time.time()

    async def force_refresh(self) -> None:
        async with self._lock:
            self._last_updated = 0.0

    async def get_top(self, kind: str, limit: int = 10) -> List[HeroMeta]:
        await self._refresh_if_needed()
        if kind == "win":
            return self._cache_win[:limit]
        if kind == "score":
            return self._cache_score[:limit]
        if kind == "delta_pick":
            return self._cache_delta_pick[:limit]
        if kind == "delta_win":
            return self._cache_delta_win[:limit]
        return self._cache_pick[:limit]

    async def get_hero(self, hero_query: str) -> Optional[HeroMeta]:
        await self._refresh_if_needed()
        q = (hero_query or "").strip().lower()
        if not q:
            return None

        for hero, h in self._by_hero.items():
            if hero.lower() == q:
                return h
        best: Optional[HeroMeta] = None
        for hero, h in self._by_hero.items():
            if q in hero.lower():
                best = h
                break
        return best

    async def list_heroes(self) -> List[str]:
        await self._refresh_if_needed()
        return sorted(self._by_hero.keys(), key=lambda x: x.lower())

    async def get_rank(self, kind: str, hero_name: str) -> Optional[int]:
        await self._refresh_if_needed()
        hero = (hero_name or "").strip()
        if not hero:
            return None

        if kind == "win":
            arr = self._cache_win
        elif kind == "score":
            arr = self._cache_score
        elif kind == "delta_pick":
            arr = self._cache_delta_pick
        elif kind == "delta_win":
            arr = self._cache_delta_win
        else:
            arr = self._cache_pick

        for i, h in enumerate(arr, start=1):
            if h.hero == hero:
                return i
        return None

    def is_cache_populated(self) -> bool:
        return bool(self._cache_pick or self._cache_win)


def format_hero_line(hero: HeroMeta) -> str:
    pick_part = f"{hero.pick_rate:.1f}%"
    if hero.pick_delta is not None:
        pick_part += f" ({hero.pick_delta:+.1f}%)"
    win_part = f"{hero.win_rate:.1f}%"
    if hero.win_delta is not None:
        win_part += f" ({hero.win_delta:+.1f}%)"
    return f"{hero.hero} — pick {pick_part}, win {win_part}"

