import ast
import json
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from app.spider.nba import Nba, summarize_career
from tests.support import LocalCase, rows


class Foundation(LocalCase):
    def test_debug_default_off(self):
        self.assertFalse(self.app.debug)

    def test_no_eval_in_views(self):
        tree = ast.parse(Path("app/api/views.py").read_text(encoding="utf-8"))
        self.assertFalse(any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                             and x.func.id == "eval" for x in ast.walk(tree)))

    def test_home(self):
        self.assertEqual(self.client.get("/").status_code, 200)

    def test_discovery(self):
        self.assertEqual(len(self.status(self.client.get("/api/teams"), 200)), 30)
        self.assertEqual(len(self.status(self.client.get("/api/players/retired"), 200)), 14)

    def test_bad_team(self):
        self.status(self.client.get("/nba/team?name=UnknownTeam"), 400)

    def test_game_validation(self):
        self.status(self.client.get("/nba/player?player=demo&game=2"), 400)
        self.status(self.client.get("/retire/player?retire=demo&game=3"), 400)

    def test_mocked_roster(self):
        html = ('<table class="players_table"><tr><th>Name</th></tr>'
                '<tr><td>1</td><td><b><a href="/players/demo.html">Demo</a></b></td></tr></table>')
        with patch("app.spider.nba.requests.get", return_value=Mock(text=html)) as get:
            data = self.status(self.client.get("/nba/team", query_string={"name": "湖人"}), 200)
            self.assertEqual(data.get("Demo"), "demo.html")
            self.assertEqual(get.call_args.kwargs.get("timeout"), 10)

    def test_both_legacy_player_pages(self):
        for path, player, method in [("/nba/player", {"player": "demo"}, "spider"),
                                      ("/retire/player", {"retire": "乔丹"}, "history_player")]:
            data = {"name": "Demo", "game": "常规赛", "data_list": rows([10, 20, 18]),
                    "summary": {"seasons": 3}, "color": ""}
            with patch.object(Nba, method, return_value=data):
                r = self.client.get(path, query_string={**player, "game": "0"})
                self.assertEqual(r.status_code, 200)
                self.assertIn("2020-21", r.text)
                self.assertIn("得分趋势", r.text)
                self.assertIn(".setOption(", r.text)
                self.assertNotIn("/lineChart", r.text)

    def chart(self, raw):
        return self.client.get("/lineChart", query_string={"result": raw})

    def test_invalid_json_and_container(self):
        for raw in ("", "not JSON", "{'data_list': []}", "null", "[]", '{"data_list":{}}'):
            self.status(self.chart(raw), 400)

    def test_chart_values(self):
        r = self.chart(json.dumps({"data_list": rows(["8.2", "9.6"])}))
        self.assertEqual(r.status_code, 200)
        cfg = json.loads(r.data)
        self.assertEqual(len(cfg["series"]), 5)
        self.assertEqual(cfg["series"][0]["data"][0][-1], 8.2)

    def test_summary(self):
        s = summarize_career(rows([10, 12, 8]))
        self.assertEqual((s["points_avg"], s["points_peak_season"]), (10, "2021-22"))

    def test_chart_bad_row_is_400(self):
        self.status(self.chart('{"data_list":[null]}'), 400)

    def test_chart_json_media_type(self):
        self.assertTrue(self.chart(json.dumps({"data_list": rows([8])})).is_json,
                        "Expected application/json for chart options")

    def test_zero_is_valid_peak(self):
        s = summarize_career(rows([None, 0]))
        self.assertEqual((s["points_peak"], s["points_peak_season"]), (0.0, "2021-22"))

    def test_chart_validation_and_limits(self):
        for obj in ({"data_list": [0]}, {"data_list": [{"赛季": {}}]},
                    {"data_list": [{}] * 101}, {"data_list": [], "name": []},
                    {"data_list": [{"得分": float("nan")}]},
                    {"data_list": [], "name": "A" * 65537}):
            with self.subTest(key=next(iter(obj))):
                self.status(self.chart(json.dumps(obj)), 400)

    def test_unavailable_legacy_source(self):
        with patch("app.spider.nba.requests.get", side_effect=requests.Timeout("private")):
            for path, params in [("/nba/team", {"name": "湖人"}),
                                 ("/nba/player", {"player": "demo-1.html", "game": "0"}),
                                 ("/retire/player", {"retire": "乔丹", "game": "1"})]:
                r = self.client.get(path, query_string=params)
                self.status(r, 502)
                self.assertNotIn("private", r.text)

    def test_traded_season_prefers_aggregate_and_shows_zero(self):
        def tr(*cells):
            return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"

        raw = (tr("赛季", "球队", "得分", "命中率")
               + tr("2023-24", "A", 3, "30%") + tr("2023-24", "汇总", 0, "0%")
               + tr("2023-24", "B", 1, "10%"))
        html = ('<div id="in_box"><div class="all_tables_check"><div class="list_table_box J_p_l">'
                f'<table></table><table>{raw}</table></div></div></div>')
        with patch("app.spider.nba.requests.get", return_value=Mock(text=html)):
            result = Nba.spider(player="demo-1.html", game="0")
            self.assertEqual(result["summary"]["seasons"], 1)
            self.assertEqual(result["summary"]["points_peak"], 0)
            r = self.client.get("/nba/player?player=demo-1.html&game=0")
            self.assertIn("得分巅峰", r.text)
            self.assertIn("<b>0.0</b>", r.text)

    def test_malformed_legacy_response(self):
        with patch("app.spider.nba.requests.get", return_value=Mock(text="<html></html>")):
            self.status(self.client.get("/nba/team", query_string={"name": "湖人"}), 502)
            self.status(self.client.get("/nba/player?player=demo-1.html&game=0"), 502)
