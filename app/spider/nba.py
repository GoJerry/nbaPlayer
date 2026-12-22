# coding: utf-8
"""NBA 球员数据抓取与生涯曲线生成。

现役球员数据来自虎扑球员页，退役球星数据来自 stat-nba。
所有外发请求统一带超时，避免上游站点无响应时把请求挂死。
"""
__author__ = 'Jerry'

import math

import requests
from scrapy import Selector

from pyecharts import options as opts
from pyecharts.charts import Line

from .mapping import verification, retire_verify

# 所有外发请求的统一超时（秒）
REQUEST_TIMEOUT = 10

# 曲线包含的五项场均指标
METRICS = ["得分", "篮板", "助攻", "抢断", "失误"]


class LegacySourceError(Exception):
    """旧数据源的网络或响应格式异常。"""


def _to_number(value):
    """把表格里的字符串数字转成 float，转不了返回 None（图表留空）。"""
    try:
        number = float(str(value).strip())
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def summarize_career(data_list):
    """根据逐赛季数据计算生涯概要。

    返回赛季数，以及得分/篮板/助攻的赛季场均平均值与得分巅峰赛季。
    数据缺失的字段自动跳过，不抛异常。
    """
    summary = {"seasons": len(data_list)}
    for key, prefix in (("得分", "points"), ("篮板", "rebounds"), ("助攻", "assists")):
        pairs = [(row.get("赛季", ""), value) for row in data_list
                 if (value := _to_number(row.get(key))) is not None]
        if not pairs:
            continue
        summary[f"{prefix}_avg"] = round(sum(value for _, value in pairs) / len(pairs), 1)
        if key == "得分":
            season, peak = max(pairs, key=lambda pair: pair[1])
            summary.update(points_peak=peak, points_peak_season=season)
    return summary


def _hupu_seasons(selector, game):
    sections = selector.css("#in_box .all_tables_check .list_table_box.J_p_l")
    try:
        rows = sections[int(game)].css("table")[1].css("tr")
        headers = [td.xpath("string(.)").get().strip() for td in rows[0].css("td, th")]
    except (IndexError, ValueError) as exc:
        raise LegacySourceError() from exc
    if not {"赛季", "球队", "得分"}.issubset(headers):
        raise LegacySourceError()
    seasons = {}
    for row in rows[1:]:
        cells = [td.xpath("string(.)").get().strip() for td in row.css("td")]
        if len(cells) != len(headers):
            raise LegacySourceError()
        data = dict(zip(headers, cells))
        data.pop("命中率", None)
        season = data["赛季"]
        if season not in seasons or data["球队"] in ("汇总", "TOT"):
            seasons[season] = data
    return [seasons[year] for year in sorted(seasons)]


class Nba(object):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 6.1; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/71.0.3578.98 Safari/537.36"
    }

    @staticmethod
    def get_player(name):
        team = verification(name)

        if not team:
            return {"error": "请输入正确的球队"}

        url = f"https://nba.hupu.com/players/{team}"
        try:
            response = requests.get(url, headers=Nba.headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise LegacySourceError() from exc

        roster = {}
        for row in Selector(text=response.text).css(".players_table tr")[1:]:
            cells = row.css("td")
            if len(cells) < 2:
                continue
            player = cells[1].css("b ::text").get()
            href = cells[1].css("b a::attr(href)").get()
            if player and href:
                roster[player.strip()] = href.rsplit("/", 1)[-1]
        if not roster:
            raise LegacySourceError()
        return roster

    @staticmethod
    def spider(**kwargs):
        slug = kwargs["player"]
        game = kwargs["game"]
        name = slug.split("-")[0].capitalize()
        url = "https://nba.hupu.com/players/" + slug
        try:
            response = requests.get(url, headers=Nba.headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise LegacySourceError() from exc
        data_list = _hupu_seasons(Selector(text=response.text), game)
        return {"data_list": data_list, "name": name, "game": "季后赛" if game == "1" else "常规赛",
                "color": kwargs.get("color", ""), "summary": summarize_career(data_list)}

    @staticmethod
    def line_base(rows, name, game, color) -> Line:
        c = (
            Line(init_opts=opts.InitOpts(bg_color=color, width="1000px", height="600px"))
                .add_xaxis([y.get("赛季", "") for y in rows])
                .set_global_opts(
                    title_opts=opts.TitleOpts(title=name, subtitle=game,
                                              subtitle_textstyle_opts={"color": "red"}),
                    tooltip_opts=opts.TooltipOpts(trigger="axis"),
                    legend_opts=opts.LegendOpts(pos_top="8%"),
                    toolbox_opts=opts.ToolboxOpts(),
                    datazoom_opts=[opts.DataZoomOpts()],
                )
        )
        # 五项指标共用同一套画法，数值先转 float，缺失值留空而不是画成 0
        for metric in METRICS:
            c.add_yaxis(metric, [_to_number(y.get(metric)) for y in rows], is_smooth=True,
                        markpoint_opts=opts.MarkPointOpts(data=[opts.MarkPointItem(type_="max")]))
        return c

    def history_player(self, **kwargs):
        """
        已退役的球星
        :return:
        """
        name = kwargs.get("retire")
        game = kwargs.get("game")
        color = kwargs.get("color", "")

        number = retire_verify(name)
        if not number:
            return {"error": f"暂不支持退役球星{name}的查询，请联系公众号: Python编程与实战"}

        season = "playoff" if game == "1" else "season"
        url = f"http://www.stat-nba.com/player/stat_box/{number}_{season}.html"
        try:
            response = requests.get(url, headers=self.headers, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            selector = Selector(text=response.content.decode("utf-8"))
        except (requests.RequestException, UnicodeError) as exc:
            raise LegacySourceError() from exc
        headers = [th.xpath("string(.)").get().strip()
                   for th in selector.css("#stat_box_avg thead tr th")]
        if len(headers) < 2:
            raise LegacySourceError()
        data_list = []
        for career in reversed(selector.css("#stat_box_avg tr.sort")):
            cells = career.css("td")
            if len(cells) < len(headers):
                raise LegacySourceError()
            data = {headers[i]: cells[i].xpath("string(.)").get().strip()
                    for i in range(1, len(headers))}
            season = cells[1].css("a::attr(href)").re_first(r"\d{4}")
            if season:
                data[headers[1]] = season
            data_list.append(data)

        return {"data_list": data_list, "name": name, "game": "季后赛" if game == "1" else "常规赛",
                "color": color, "summary": summarize_career(data_list)}


if __name__ == '__main__':
    pass
