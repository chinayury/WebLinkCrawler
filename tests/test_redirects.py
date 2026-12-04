# Copyright (C) 2026 智维ITMSKY
# SPDX-License-Identifier: AGPL-3.0-or-later

"""重定向后的 robots 复检与 Cookie 主机隔离回归。"""

from __future__ import annotations

import unittest
from unittest import mock

import requests

from weblinkcrawler.config import ConfigManager
from weblinkcrawler.crawler import CrawlerEngine


def _response(status, url, location=None):
    response = requests.Response()
    response.status_code = status
    response.url = url
    if location is not None:
        response.headers["Location"] = location
    return response


class RedirectPolicyTest(unittest.TestCase):
    def setUp(self):
        self.engine = CrawlerEngine(ConfigManager(), db=None)

    def test_final_url_is_checked_against_robots_before_body_read(self):
        origin = "https://example.com/start"
        final = "https://example.com/private/page"
        response = _response(200, final)
        with mock.patch.object(self.engine, "_request", return_value=response), \
                mock.patch.object(self.engine, "robots_allows", return_value=False) as allows, \
                mock.patch.object(self.engine, "_read_body") as read_body:
            self.assertIsNone(self.engine._perform(origin))
        allows.assert_called_once_with(final)
        read_body.assert_not_called()

    def test_allowed_final_url_continues_to_body_read(self):
        origin = "https://example.com/start"
        final = "https://example.com/public/page"
        response = _response(200, final)
        with mock.patch.object(self.engine, "_request", return_value=response), \
                mock.patch.object(self.engine, "robots_allows", return_value=True) as allows, \
                mock.patch.object(self.engine, "_read_body", return_value=response) as read_body:
            self.assertIs(response, self.engine._perform(origin))
        allows.assert_called_once_with(final)
        read_body.assert_called_once()

    def test_unredirected_url_does_not_repeat_robots_check(self):
        url = "https://example.com/page"
        response = _response(200, url)
        with mock.patch.object(self.engine, "_request", return_value=response), \
                mock.patch.object(self.engine, "robots_allows") as allows, \
                mock.patch.object(self.engine, "_read_body", return_value=response):
            self.assertIs(response, self.engine._perform(url))
        allows.assert_not_called()

    def test_same_host_redirect_keeps_configured_cookies(self):
        origin = "https://example.com/start"
        final = "https://example.com/next"
        cookies = {"session": "configured"}
        with mock.patch.object(self.engine, "_request", return_value=_response(200, final)) as request:
            response = self.engine._follow_redirects(
                _response(302, origin, "/next"), "GET", origin, {}, None,
                cookies, 1, 3, block_private=False,
            )
        self.assertIsNotNone(response)
        self.assertEqual(cookies, request.call_args.args[4])

    def test_cross_host_redirect_drops_configured_cookies(self):
        origin = "https://example.com/start"
        final = "https://other.example/next"
        with mock.patch.object(self.engine, "_request", return_value=_response(200, final)) as request:
            response = self.engine._follow_redirects(
                _response(302, origin, final), "GET", origin, {}, None,
                {"session": "configured"}, 1, 3, block_private=False,
            )
        self.assertIsNotNone(response)
        self.assertIsNone(request.call_args.args[4])


if __name__ == "__main__":
    unittest.main()
