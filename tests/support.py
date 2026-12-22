import unittest
from unittest.mock import patch

from app import create_app


def rows(points):
    return [{"赛季": f"{2020+i}-{21+i}", "得分": v} for i, v in enumerate(points)]


class LocalCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()
        cls.app.config["TESTING"] = True

    def setUp(self):
        self.client = self.app.test_client()
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline tests only")))

    def status(self, response, expected):
        self.assertEqual(response.status_code, expected)
        self.assertTrue(response.is_json)
        self.assertEqual(response.json["code"], expected)
        return response.json["data"]
