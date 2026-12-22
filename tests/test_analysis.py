import json
import os
from unittest.mock import patch

import pandas as pd

from app.analysis import analyze_career, build_compare_charts
from app.data import provider
from tests.support import LocalCase, rows


def frame(n=3):
    return pd.DataFrame([
        dict(SEASON_ID=f"{2000+i}-{i+1:02d}", TEAM_ABBREVIATION="ABC", GP=70,
             GS=64, MIN=30.2, PTS=20+i % 4, REB=5.2, AST=6.1, STL=1.6,
             BLK=0.4, TOV=3.1, FG_PCT=.456, FG3_PCT=.356, FT_PCT=.831, PF=1.8)
        for i in range(n)])


class Analysis(LocalCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"NBA_API_CACHE_TTL": "3600"}))
        provider._cache.clear()
        self.addCleanup(provider._cache.clear)
        self.duo = dict(player1="LeBron James", player2="Stephen Curry", game="0")
        self.fixtures = {"regular": frame(), "postseason": frame(1)}

    def player(self, name="LeBron James", game="0"):
        return self.client.get("/api/analysis/player", query_string=dict(name=name, game=game))

    def test_sources(self):
        self.assertEqual({s["id"] for s in self.status(self.client.get("/api/sources"), 200)},
                         {"nba_api", "hupu", "stat-nba"})

    def test_unknown_and_bad_game(self):
        with patch.object(provider, "_request_frames") as get:
            self.status(self.player("No Such Player Test Fixture"), 400)
            self.status(self.player(game="2"), 400)
            self.status(self.client.get("/api/analysis/compare?game=0"), 400)
            get.assert_not_called()

    def test_season_types_and_cache(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            a = self.status(self.player(), 200)
            b = self.status(self.player(game="1"), 200)
            self.assertEqual((len(a["data_list"]), len(b["data_list"])), (3, 1))
            self.assertEqual(a["player_id"], 2544)
            self.assertEqual(a["analysis"]["trend"], "上升")
            get.assert_called_once_with(2544)

    def test_cache_expiry(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            with patch.object(provider.time, "time", return_value=100.0):
                provider._fetch_frames(2544)
            with patch.object(provider.time, "time", return_value=3800.0):
                provider._fetch_frames(2544)
            self.assertEqual(get.call_count, 2)

    def test_tot_and_sort(self):
        raw = pd.DataFrame([("2021-22", "C", 25), ("2020-21", "A", 12),
                            ("2020-21", "TOT", 16), ("2020-21", "B", 20)],
                           columns=["SEASON_ID", "TEAM_ABBREVIATION", "PTS"])
        data = provider._convert(raw)
        self.assertEqual([(d["球队"], d["得分"]) for d in data], [("TOT", 16), ("C", 25)])

    def test_two_player_api_and_page(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            d = self.status(self.client.get("/api/analysis/compare", query_string=self.duo), 200)
            self.assertEqual(len(d["metrics"]), 5)
            self.assertEqual(d["player2"], "Stephen Curry")
            r = self.client.get("/compare", query_string=self.duo)
            self.assertEqual(r.status_code, 200)
            self.assertIn('id="radar"', r.text)
            self.assertIn('id="line"', r.text)

    def test_stats_page_and_query_length(self):
        with patch.object(provider, "_request_frames", return_value={"regular": frame(20)}):
            r = self.client.get("/nba/player2", query_string={"name": "LeBron James", "game": "0"})
            self.assertEqual(r.status_code, 200)
            self.assertIn("2019-20", r.text)
            self.assertNotIn("/lineChart", r.text)
            self.assertIn(".setOption(", r.text)

    def test_upstream_failure(self):
        with patch.object(provider, "_request_frames", side_effect=provider.DataSourceError("offline")):
            self.status(self.player(), 502)

    def test_timeout_message_is_generic(self):
        with patch("nba_api.stats.endpoints.PlayerCareerStats", side_effect=TimeoutError("mock-detail")):
            r = self.player()
            self.status(r, 502)
            self.assertNotIn("mock-detail", r.json["message"])

    def test_no_silent_first_match(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            r = self.player("Curry")
            self.assertEqual(r.status_code, 400, (r.json or {}).get("data", {}).get("name"))
            get.assert_not_called()

    def test_duplicate_full_name_needs_disambiguation(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            r = self.player("George Johnson")
            self.assertEqual(r.status_code, 409)
            self.assertGreater(len(r.json["data"]["candidates"]), 1)
            get.assert_not_called()

    def test_name_typo_returns_client_error(self):
        self.status(self.player("Stephen Curry ("), 400)

    def test_nan_is_not_json(self):
        self.fixtures["regular"].loc[1, "STL"] = float("nan")
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            r = self.player()
            self.status(r, 200)
            json.loads(r.data, parse_constant=lambda value: self.fail(f"Invalid JSON: {value}"))

    def test_missing_points(self):
        self.fixtures["regular"]["PTS"] = [10.0, float("nan"), 12.0]
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            self.status(self.player(), 200)

    def test_missing_steals_radar(self):
        self.fixtures["regular"].loc[1, "STL"] = float("nan")
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            r = self.client.get("/compare", query_string=self.duo)
            self.assertEqual(r.status_code, 200)

    def test_no_positive_drop(self):
        d = analyze_career(rows([10, 12, 14]))
        self.assertNotIn("biggest_drop", d)
        self.assertEqual(d["biggest_jump"]["delta"], 2)

    def test_no_negative_jump(self):
        d = analyze_career(rows([14, 12, 10]))
        self.assertNotIn("biggest_jump", d)
        self.assertEqual(d["biggest_drop"]["delta"], -2)

    def test_no_window_over_gap(self):
        d = analyze_career(rows([10, None, 12, 14]))
        self.assertLess((d.get("prime_window") or {}).get("size", 0), 3)

    def test_chart_holds_place_for_missing_year(self):
        line, _ = build_compare_charts("A", rows([10, None, 12]), "B", rows([5, 6, 7]))
        self.assertEqual([p[-1] for p in line["series"][0]["data"]], [10, None, 12])

    def test_name_normalization_and_numeric_id(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            regular = self.status(self.player("  lebron   JAMES  "), 200)
            self.assertEqual(regular["player_id"], 2544)
            self.assertEqual(self.status(self.player("2544"), 200), regular)
            get.assert_called_once_with(2544)
            self.assertEqual(self.status(self.player("Nikola Jokic"), 200)["player_id"], 203999)

    def test_compare_ambiguous_or_invalid_name_before_fetch(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            for name, code in (("Curry", 400), ("George Johnson", 409)):
                r = self.client.get("/api/analysis/compare",
                                    query_string={**self.duo, "player2": name})
                self.status(r, code)
            get.assert_not_called()
            a, b = r.json["data"]["candidates"][:2]
            ids = dict(player1=a["id"], player2=b["id"], game=0)
            data = self.status(self.client.get("/api/analysis/compare", query_string=ids), 200)
            self.assertNotEqual(data["player1"], data["player2"])
            self.assertEqual((data["player1_id"], data["player2_id"]), (a["id"], b["id"]))

    def test_no_playoffs_is_not_an_upstream_error(self):
        self.fixtures["postseason"] = frame(0)
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            result = self.status(self.player(game="1"), 200)
            self.assertEqual(result["data_list"], [])
            self.assertEqual(result["summary"], {"seasons": 0})
            page = self.client.get("/nba/player2?name=2544&game=1")
            self.assertEqual(page.status_code, 200)
            self.assertIn("暂无季后赛数据", page.text)
            comparison = self.client.get("/compare", query_string={**self.duo, "game": "1"})
            self.assertEqual(comparison.status_code, 200)
            self.assertNotIn(".setOption(", comparison.text)

    def test_missing_column_does_not_draw_zero_radar(self):
        self.fixtures["regular"] = frame().drop(columns=["STL"])
        with patch.object(provider, "_request_frames", return_value=self.fixtures):
            page = self.client.get("/compare", query_string=self.duo)
            self.assertIn('id="line"', page.text)
            self.assertNotIn('id="radar"', page.text)
            self.assertIn("雷达图暂不显示", page.text)

    def test_numeric_missing_and_zero(self):
        data = provider._convert(pd.DataFrame([dict(SEASON_ID="2023-24", PTS=0,
            AST=pd.NA, REB=float("inf"), STL=float("-inf"), FG_PCT=float("nan"))]))
        self.assertEqual(data[0]["得分"], 0)
        for key in ("助攻", "篮板", "抢断", "投篮命中率"):
            self.assertIsNone(data[0][key])
        json.dumps(data, allow_nan=False)

    def test_whole_year_gap_affects_slope_and_alignment(self):
        skipped = rows([10, 11, 14])[::2]
        d = analyze_career(skipped)
        self.assertEqual(d["points_slope"], 2)
        self.assertNotIn("prime_window", d)
        self.assertNotIn("biggest_jump", d)
        line, _ = build_compare_charts("A", skipped, "B", rows([5, 6]))
        self.assertEqual([p[-1] for p in line["series"][0]["data"]], [10, None, 14])
        self.assertEqual([p[-1] for p in line["series"][1]["data"]], [5, 6, None])

    def test_consecutive_three_seasons_and_signed_deltas(self):
        d = analyze_career(rows([30, 31, None, 12, 18, 15, 3]))
        self.assertEqual(d["prime_window"], {"size": 3, "points_avg": 15, "seasons": "2023-24 ~ 2025-26"})
        self.assertEqual(d["biggest_drop"]["delta"], -12)
        self.assertEqual(d["biggest_jump"]["delta"], 6)

    def test_same_player_loads_once_on_parallel_comparison(self):
        with patch.object(provider, "_request_frames", return_value=self.fixtures) as get:
            a, b = provider.get_comparison_players("LeBron James", "2544", "0")
            self.assertEqual(a, b)
            get.assert_called_once_with(2544)

    def test_bad_upstream_shape_is_502(self):
        with patch.object(provider, "_request_frames", return_value={"regular": pd.DataFrame([{"PTS": 3}])}):
            self.status(self.player(), 502)
