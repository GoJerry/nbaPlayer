# -*- coding: utf-8 -*-
"""参数错误返回 400，姓名歧义返回 409，上游故障返回 502，图表成功时直接返回 ECharts 配置。"""
import json

from flask import jsonify, render_template, request
from flask.views import MethodView
from werkzeug.datastructures import ImmutableMultiDict

from app.analysis import analyze_career, build_compare_charts, compare_careers
from app.data.provider import get_career_by_name, get_comparison_players
from app.forms import (CompareForm, GetPlayerForm, GetTeamForm,
                       RetirePlayerForm, StatsPlayerForm)
from app.spider.mapping import all_retired_players, all_teams
from app.spider.nba import METRICS, Nba


def _error(message="参数错误", data=None):
    return jsonify(code=400, data=data or {}, message=message), 400


def _with_analysis(data):
    data["analysis"] = analyze_career(data["data_list"])
    return data


def _comparison(args):
    first, second = get_comparison_players(args["player1"], args["player2"], args["game"])
    # 同名球员按 ID 标注，避免雷达图图例和表格领先者混淆。
    if first["name"] == second["name"] and first["player_id"] != second["player_id"]:
        for player in (first, second):
            player["name"] += f" (#{player['player_id']})"
    comparison = compare_careers(first["name"], first["data_list"],
                                 second["name"], second["data_list"])
    return _with_analysis(first), _with_analysis(second), comparison


def _chart_options(data):
    line = Nba.line_base(data["data_list"], data.get("name", ""),
                         data.get("game", ""), data.get("color", ""))
    return json.loads(line.dump_options())


def _player_page(data):
    options = _chart_options(data) if data["data_list"] else None
    return render_template("player.html", result_json=_with_analysis(data), chart_options=options)


class GetTeam(MethodView):
    """GET /nba/team?name=湖人 -> 球队现役球员名单"""

    @staticmethod
    def get():
        args = request.args.to_dict()
        form = GetTeamForm(ImmutableMultiDict(args))
        if not form.validate():
            return _error()
        spider = Nba()
        result = spider.get_player(args["name"])
        if isinstance(result, dict) and result.get("error"):
            return _error(message="失败", data=result)
        return jsonify(code=200, data=result, message="成功")


class Player(MethodView):
    """GET /nba/player?player=lebronjames-650.html&game=0 -> 球员生涯曲线页"""

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = GetPlayerForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        spider = Nba()
        data = spider.spider(**kwargs)
        if data.get("error"):
            return _error(message="失败", data=data)
        return _player_page(data)


class RetirePlayer(MethodView):
    """GET /retire/player?retire=乔丹&game=1 -> 退役球星生涯曲线页"""

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = RetirePlayerForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        spider = Nba()
        data = spider.history_player(**kwargs)
        if data.get("error"):
            return _error(message="失败", data=data)
        return _player_page(data)


def _reject_constant(value):
    raise ValueError("非法 JSON 常量")


class Line(MethodView):
    """兼容旧客户端。新球员页由服务端内嵌配置，避免超长查询字符串。"""

    @staticmethod
    def get():
        raw = request.args.get("result", "")
        if len(raw) > 65536:
            return _error("图表数据过长")
        try:
            result = json.loads(raw, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            return _error("result 不是合法的 JSON")
        if not isinstance(result, dict) or not isinstance(result.get("data_list"), list):
            return _error("result 缺少 data_list")
        rows = result["data_list"]
        if len(rows) > 100 or any(not isinstance(row, dict) for row in rows):
            return _error("data_list 最多包含 100 个赛季对象")
        if any(not isinstance(result.get(key, ""), str) for key in ("name", "game", "color")):
            return _error("球员、比赛类型和颜色必须为字符串")
        for row in rows:
            if not isinstance(row.get("赛季", ""), (str, int)):
                return _error("赛季格式不正确")
            if any(isinstance(row.get(key), (list, dict, bool)) for key in METRICS):
                return _error("统计值必须为数字、字符串或空值")
        try:
            return jsonify(_chart_options(result))
        except (TypeError, ValueError, OverflowError):
            return _error("图表数据格式不正确")


class Teams(MethodView):
    """GET /api/teams -> 全部支持的球队（中文名 -> 虎扑 slug）"""

    @staticmethod
    def get():
        return jsonify(code=200, data=all_teams(), message="成功")


class RetiredPlayers(MethodView):
    """GET /api/players/retired -> 全部支持查询的退役球星"""

    @staticmethod
    def get():
        return jsonify(code=200, data=all_retired_players(), message="成功")


class StatsPlayer(MethodView):
    """GET /nba/player2?name=LeBron James&game=0 -> 官方数据源生涯曲线页。

    按英文全名或 ID 查询，数据来自 stats.nba.com
    （经 nba_api），覆盖现役与历史球员，不依赖虎扑页面结构。
    """

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = StatsPlayerForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        result = get_career_by_name(kwargs["name"], kwargs["game"], kwargs.get("color", ""))
        return _player_page(result)


class PlayerAnalysis(MethodView):
    """GET /api/analysis/player?name=LeBron James&game=0 -> 数据 + 概要 + 分析（JSON）"""

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = StatsPlayerForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        result = _with_analysis(get_career_by_name(kwargs["name"], kwargs["game"]))
        message = "成功" if result["data_list"] else "该球员暂无此类比赛数据"
        return jsonify(code=200, data=result, message=message)


class CompareApi(MethodView):
    """GET /api/analysis/compare?player1=&player2=&game=0 -> 双人对比（JSON）"""

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = CompareForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        first, second, data = _comparison(kwargs)
        data["player1_id"] = first["player_id"]
        data["player2_id"] = second["player_id"]
        data["game"] = first["game"]
        data["source"] = "nba_api"
        data["analysis1"] = first["analysis"]
        data["analysis2"] = second["analysis"]
        return jsonify(code=200, data=data, message="成功")


class ComparePage(MethodView):
    """GET /compare?player1=LeBron James&player2=Stephen Curry&game=0 -> 双人对比页"""

    @staticmethod
    def get():
        kwargs = request.args.to_dict()
        form = CompareForm(ImmutableMultiDict(kwargs))
        if not form.validate():
            return _error()
        first, second, comparison = _comparison(kwargs)
        line_options, radar_options = build_compare_charts(
            first["name"], first["data_list"], second["name"], second["data_list"])
        return render_template("compare.html", comparison=comparison,
                               line_options=line_options, radar_options=radar_options,
                               analysis1=first["analysis"], analysis2=second["analysis"],
                               game=first["game"])


class Sources(MethodView):
    """GET /api/sources -> 当前接入的数据源清单与各自的角色"""

    @staticmethod
    def get():
        sources = [
            {
                "id": "nba_api",
                "name": "stats.nba.com（经开源库 nba_api）",
                "role": "主数据源",
                "auth": "无需密钥",
                "coverage": "现役与历史球员逐赛季常规赛/季后赛场均",
                "endpoints": ["/nba/player2", "/api/analysis/player",
                              "/api/analysis/compare", "/compare"],
                "notes": "stats.nba.com 对部分机房 IP 不响应且有限流；provider 内置 "
                         "1 小时进程内缓存，可用 NBA_API_PROXY 走代理、NBA_API_TIMEOUT 调超时",
            },
            {
                "id": "hupu",
                "name": "虎扑 NBA",
                "role": "legacy（现役球员名单与曲线）",
                "auth": "无需密钥",
                "coverage": "现役球员逐赛季数据",
                "endpoints": ["/nba/team", "/nba/player"],
                "notes": "页面结构变化时可能失效",
            },
            {
                "id": "stat-nba",
                "name": "stat-nba",
                "role": "legacy（退役球星）",
                "auth": "无需密钥",
                "coverage": "14 位退役球星逐赛季数据",
                "endpoints": ["/retire/player"],
                "notes": "页面结构变化时可能失效",
            },
        ]
        return jsonify(code=200, data=sources, message="成功")


if __name__ == "__main__":
    pass
