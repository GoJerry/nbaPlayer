# -*- coding: utf-8 -*-
"""参数错误返回 400，上游故障返回 502，图表成功时直接返回 ECharts 配置。"""
import json

from flask import jsonify, render_template, request
from flask.views import MethodView
from werkzeug.datastructures import ImmutableMultiDict

from app.forms import GetPlayerForm, GetTeamForm, RetirePlayerForm
from app.spider.mapping import all_retired_players, all_teams
from app.spider.nba import METRICS, Nba


def _error(message="参数错误", data=None):
    return jsonify(code=400, data=data or {}, message=message), 400


def _chart_options(data):
    line = Nba.line_base(data["data_list"], data.get("name", ""),
                         data.get("game", ""), data.get("color", ""))
    return json.loads(line.dump_options())


def _player_page(data):
    return render_template("player.html", result_json=data, chart_options=_chart_options(data))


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


if __name__ == "__main__":
    pass
