# coding: utf-8
"""数据源 provider 层：把外部数据源统一成项目内部的数据结构。

内部结构与爬虫版保持一致，视图与模板无需区分数据来自哪里：
    {"data_list": [{赛季, 球队, 出场, 得分, ...}], "name": ..., "game": ...,
     "color": ..., "summary": {...}, "source": "nba_api"}

当前实现官方数据源 stats.nba.com（通过开源库 nba_api 访问，无需密钥）；
虎扑 / stat-nba 爬虫保留在 app/spider 中作为 legacy 数据源。

注意（选型调研结论，详见 README「数据源说明」）：
- stats.nba.com 对部分机房 IP 段不响应且有限流，因此这里带进程内缓存
  （默认 1 小时），并支持用环境变量走代理：
    NBA_API_TIMEOUT  单次请求超时秒数，默认 30
    NBA_API_PROXY    代理地址，如 http://127.0.0.1:7890，默认不走代理
    NBA_API_CACHE_TTL 缓存秒数，默认 3600
- 球员 ID 查找走 nba_api 的静态名单（本地数据，不发网络请求）。
"""
__author__ = 'Jerry'

import logging
import math
import os
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import pandas as pd

from app.spider.nba import _to_number, summarize_career

logger = logging.getLogger(__name__)


class DataSourceError(Exception):
    """数据源不可用（超时、上游无响应等），视图层据此返回 502。"""


class PlayerNotFoundError(DataSourceError):
    """静态名单里查不到该球员，视图层据此返回 400。"""


class AmbiguousPlayerError(PlayerNotFoundError):
    """同名球员需要指定唯一 ID。"""

    def __init__(self, matches):
        super().__init__("有多名同名球员，请使用候选列表中的球员 ID 查询")
        self.candidates = [{"id": p["id"], "name": p["full_name"], "active": p["is_active"]}
                           for p in matches]


# stats.nba.com 字段 -> 项目内部中文字段
FIELD_MAP = [
    ("SEASON_ID", "赛季"),
    ("TEAM_ABBREVIATION", "球队"),
    ("GP", "出场"),
    ("GS", "首发"),
    ("MIN", "时间"),
    ("PTS", "得分"),
    ("REB", "篮板"),
    ("AST", "助攻"),
    ("STL", "抢断"),
    ("BLK", "盖帽"),
    ("TOV", "失误"),
    ("FG_PCT", "投篮命中率"),
    ("FG3_PCT", "三分命中率"),
    ("FT_PCT", "罚球命中率"),
    ("PF", "犯规"),
]

_PCT_FIELDS = {"FG_PCT", "FG3_PCT", "FT_PCT"}

_cache = {}
_cache_lock = threading.Lock()
# 锁仅按静态球员 ID 分配，同一个球员的并发请求共用首次加载结果。
_player_locks = {}
_comparison_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="nba-stats")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _format(en_key, value):
    """缺失统计保留为 JSON null，真实的零值仍参与统计。"""
    if pd.isna(value):
        return None
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if en_key in ("SEASON_ID", "TEAM_ABBREVIATION"):
        return str(value).strip()
    number = _to_number(value)
    if number is None:
        return None
    if isinstance(value, int):
        return value
    return round(number, 3 if en_key in _PCT_FIELDS else 1)


def _normalized(name):
    text = unicodedata.normalize("NFKD", " ".join(name.split()).casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


@lru_cache(maxsize=1)
def _player_index():
    from nba_api.stats.static import players

    by_name, by_id = {}, {}
    for player in players.get_players():
        by_name.setdefault(_normalized(player["full_name"]), []).append(player)
        by_id[str(player["id"])] = player
    return by_name, by_id


def _find_player(name):
    """按字面全名或 NBA ID 查找，拒绝模糊匹配和歧义。"""
    by_name, by_id = _player_index()
    key = _normalized(name)
    if key in by_id:
        return by_id[key]
    matches = by_name.get(key, [])
    if not matches:
        raise PlayerNotFoundError("未找到球员，请使用英文全名或 NBA 球员 ID")
    if len(matches) > 1:
        raise AmbiguousPlayerError(matches)
    return matches[0]


def _request_frames(player_id):
    """实际请求 stats.nba.com（无缓存），返回常规赛/季后赛两个表。"""
    from nba_api.stats.endpoints import PlayerCareerStats

    timeout = max(1, _env_int("NBA_API_TIMEOUT", 30))
    proxy = os.environ.get("NBA_API_PROXY") or None
    try:
        career = PlayerCareerStats(player_id=player_id, per_mode36="PerGame",
                                   timeout=timeout, proxy=proxy)
        return {
            "regular": career.season_totals_regular_season.get_data_frame(),
            "postseason": career.season_totals_post_season.get_data_frame(),
        }
    except Exception as exc:  # nba_api 对网络错误抛的异常类型不统一
        logger.warning("NBA stats request failed for player %s (%s)", player_id, type(exc).__name__)
        raise DataSourceError("官方数据源暂时不可用") from exc


def _fetch_frames(player_id):
    """带进程内缓存地拉逐赛季表：一次请求同时拿到常规赛与季后赛两个表，

    所以按球员 ID 缓存整包，默认 1 小时（NBA_API_CACHE_TTL 可调）。
    """
    ttl = _env_int("NBA_API_CACHE_TTL", 3600)
    if ttl <= 0:
        return _request_frames(player_id)
    with _cache_lock:
        lock = _player_locks.setdefault(player_id, threading.Lock())
    with lock:
        hit = _cache.get(player_id)
        if hit and 0 <= time.time() - hit[0] < ttl:
            return hit[1]
        frames = _request_frames(player_id)
        _cache[player_id] = (time.time(), frames)
        return frames


def _convert(frame):
    """把 stats.nba.com 的逐赛季表转成内部 data_list。

    同一赛季中途换队时上游会给多行（含一行 TEAM_ABBREVIATION=TOT 的
    合计行），这里按赛季去重、优先保留 TOT 行，和虎扑「汇总」行的
    处理口径一致。
    """
    if frame is None:
        raise DataSourceError("缺少球员数据表")
    if len(frame) == 0:
        return []
    by_season = {}
    for row in frame.to_dict("records"):
        season = _format("SEASON_ID", row.get("SEASON_ID"))
        if not season:
            raise DataSourceError("上游数据缺少赛季")
        data = {zh: _format(en, row.get(en)) for en, zh in FIELD_MAP if en in row}
        if season not in by_season or data.get("球队") == "TOT":
            by_season[season] = data
    return [by_season[season] for season in sorted(by_season)]


def _career(player, game, color=""):
    frames = _fetch_frames(player["id"])
    table = "postseason" if game == "1" else "regular"
    data_list = _convert(frames.get(table))
    game_label = "季后赛" if game == "1" else "常规赛"
    return {
        "data_list": data_list,
        "name": player["full_name"],
        "game": game_label,
        "color": color,
        "summary": summarize_career(data_list),
        "source": "nba_api",
        "player_id": player["id"],
    }


def get_career_by_name(name, game="0", color=""):
    """查询一名球员。尚无该比赛类型的记录时保留空数组。"""
    return _career(_find_player(name), game, color)


def get_comparison_players(first, second, game):
    """两人都通过本地校验后并行加载，避免串行等待两次网络超时。"""
    players = [_find_player(first), _find_player(second)]
    futures = [_comparison_pool.submit(_career, player, game) for player in players]
    return [future.result() for future in futures]
