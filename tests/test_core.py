# Copyright (C) 2026 智维ITMSKY
# SPDX-License-Identifier: AGPL-3.0-or-later

"""核心层单元测试（无网络、无 tkinter 依赖）。

覆盖：版本元数据一致性、security 私有地址判定（含 CGNAT / IPv4-mapped
回归项 F-02）、config URL 归一化与去重键、crawler 纯函数与导出回退。
运行：``python -m unittest discover -s tests``（CI 与本机一致）。
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path

from weblinkcrawler import (
    APP_COPYRIGHT,
    APP_LICENSE,
    APP_NAME_EN,
    APP_VERSION,
)
from weblinkcrawler.config import ConfigManager, canonical_key, normalize_url
from weblinkcrawler.crawler import CrawlerEngine, _csv_cell, same_domain
from weblinkcrawler.security import is_ip_literal, is_private_host

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYPROJECT = _REPO_ROOT / "pyproject.toml"


class VersionMetadataTest(unittest.TestCase):
    """版本号单一来源：APP_VERSION 必须与 pyproject.toml 严格一致。"""

    def test_app_version_matches_pyproject(self):
        self.assertTrue(_PYPROJECT.exists(), "pyproject.toml 不在仓库根目录")
        text = _PYPROJECT.read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
        self.assertIsNotNone(match, "pyproject.toml 未找到 version 字段")
        self.assertEqual(APP_VERSION, match.group(1))

    def test_license_and_copyright_constants(self):
        self.assertEqual("AGPL-3.0-or-later", APP_LICENSE)
        self.assertTrue(APP_NAME_EN)
        self.assertTrue(APP_COPYRIGHT)


class SecurityTest(unittest.TestCase):
    """私有/回环地址判定（docs/04 安全设计 §3 的纯函数回归）。"""

    def test_private_hosts(self):
        for host in (
            "127.0.0.1", "10.0.0.5", "172.16.0.1", "192.168.1.1",
            "100.64.0.1",  # CGNAT（F-02 回归）
            "::ffff:127.0.0.1",  # IPv4-mapped 回环（映射绕过回归）
            "64:ff9b::7f00:1",  # NAT64 回环
            "64:ff9b::a00:1",  # NAT64 RFC1918
            "64:ff9b::c0a8:101",  # NAT64 192.168.1.1
            "localhost", "::1", "169.254.1.1",
        ):
            with self.subTest(host=host):
                self.assertTrue(is_private_host(host))

    def test_public_hosts(self):
        for host in ("8.8.8.8", "1.1.1.1", "64:ff9b::808:808", "example.com", ""):
            with self.subTest(host=host):
                self.assertFalse(is_private_host(host))

    def test_ip_literal(self):
        self.assertTrue(is_ip_literal("8.8.8.8"))
        self.assertTrue(is_ip_literal("[2001:db8::1]"))
        self.assertFalse(is_ip_literal("example.com"))
        self.assertFalse(is_ip_literal(""))


class ConfigNormalizeTest(unittest.TestCase):
    """URL 归一化与去重键（config.py 纯函数）。"""

    def test_normalize_bare_host_gets_scheme(self):
        self.assertEqual("https://example.com/path", normalize_url("example.com/path"))

    def test_normalize_keeps_non_http_scheme_untouched(self):
        self.assertEqual("javascript:alert(1)", normalize_url("javascript:alert(1)"))
        self.assertEqual("mailto:a@b.com", normalize_url("mailto:a@b.com"))

    def test_normalize_strips_credentials_and_fragment(self):
        self.assertEqual(
            "http://example.com/Page",
            normalize_url("HTTP://User:Pass@example.com/Page#sec"),
        )

    def test_normalize_empty_input(self):
        self.assertEqual("", normalize_url(None))
        self.assertEqual("", normalize_url("   "))

    def test_canonical_key_dedup_semantics(self):
        key = canonical_key(
            "https://example.com/list?b=1&id=2&utm_source=x#frag",
            strip_params=["utm_source"],
            keep_params=[],
        )
        self.assertEqual("https://example.com/list?b=1&id=2", key)

    def test_canonical_key_bad_input_returns_text(self):
        # 解析失败退回原文，保证去重键始终可用
        self.assertEqual("::not-a-url::", canonical_key("::not-a-url::"))


class CrawlerPureFunctionTest(unittest.TestCase):
    """crawler 模块纯函数与导出回退（无网络请求）。"""

    def test_same_domain(self):
        self.assertTrue(same_domain("https://a.com/x", "http://a.com/y"))
        self.assertFalse(same_domain("https://a.com", "https://b.com"))
        self.assertFalse(same_domain("https://a.com", "https://a.com:8443"))

    def test_first_base_resolves_links_and_each_base_uses_response_url(self):
        engine = CrawlerEngine(ConfigManager())
        links = engine.extract_links(
            '<base target="_blank"><base href="media/"><base href="other/">'
            '<a href="guide">Guide</a><img src="a.png" srcset="b.png 2x">',
            "https://example.org/docs/index.html",
        )
        self.assertEqual(links, [
            "https://example.org/docs/media/guide",
            "https://example.org/docs/media/",
            "https://example.org/docs/other/",
            "https://example.org/docs/media/a.png",
            "https://example.org/docs/media/b.png",
        ])

    def test_base_in_template_svg_math_is_not_document_base(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/docs/index.html"
        for html in (
            '<svg><base href="/baz/"></svg><base href="/foo/"><a href="g">g</a>',
            '<template><base href="/tpl/"></template><base href="/foo/"><a href="g">g</a>',
            '<math><base href="/m/"></math><base href="/foo/"><a href="g">g</a>',
        ):
            with self.subTest(html=html):
                links = engine.extract_links(html, page)
                self.assertIn("https://example.org/foo/g", links)
                self.assertNotIn("https://example.org/baz/g", links)
                self.assertNotIn("https://example.org/tpl/g", links)
                self.assertNotIn("https://example.org/m/g", links)

    def test_base_inside_html_integration_point_is_kept(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/docs/index.html"
        html = ('<svg><foreignObject><base href="/fo/"></foreignObject></svg>'
                '<a href="g">g</a>')
        links = engine.extract_links(html, page)
        self.assertIn("https://example.org/fo/g", links)

    def test_selected_content_uses_document_base(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/docs/index.html"
        for href, expected in (
            ("https://cdn.example.org/files/", "https://cdn.example.org/files/guide"),
            ("", "https://example.org/docs/guide"),
            ("data:text/plain,hello", "https://example.org/docs/guide"),
            ("https://[", "https://example.org/docs/guide"),
            ("https://example.org:bad/", "https://example.org/docs/guide"),
        ):
            with self.subTest(href=href):
                html = (f'<base href="{href}"><base href="/ignored/">'
                        '<a href="outside">Skip</a><main><a href="guide">Guide</a></main>')
                self.assertEqual(engine.extract_links(html, page, "main"), [expected])

    def test_selected_elements_contribute_their_own_links(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/docs/index.html"
        html = ('<base href="media/"><a href="outside">Skip</a>'
                '<a class="pick" href="guide"><img src="cover.png" '
                'srcset="cover.png 1x, large.png 2x"></a>')
        media = "https://example.org/docs/media/"
        for selector, expected in (
            ("a.pick", ["guide", "cover.png", "large.png"]),
            ("img", ["cover.png", "large.png"]),
            ("base[href]", [""]),
            ("a.pick, img", ["guide", "cover.png", "large.png"]),
        ):
            with self.subTest(selector=selector):
                self.assertEqual(engine.extract_links(html, page, selector),
                                 [media + entry for entry in expected])

    def test_srcset_preserves_commas_inside_candidate_urls(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/gallery/"
        for tag in ("img", "source"):
            with self.subTest(tag=tag):
                html = (f'<{tag} srcset="data:image/png;base64,AAAA 1x,'
                        ' media/card,blue.png 2x, /large?size=640,480 3x">')
                self.assertEqual(engine.extract_links(html, page, tag), [
                    page + "media/card,blue.png",
                    "https://example.org/large?size=640,480",
                ])

    def test_srcset_recognizes_candidate_boundaries(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/"
        for srcset, names in (
            ("a.png,b.png", ["a.png,b.png"]),
            ("a.png,\tb.png 2x,c.png 3x", ["a.png", "b.png", "c.png"]),
            ("a.png future(x,y), b.png 2x", ["a.png", "b.png"]),
            (", ,\n", []),
        ):
            with self.subTest(srcset=srcset):
                self.assertEqual(engine.extract_links(f'<img srcset="{srcset}">', page),
                                 [page + name for name in names])

    def test_lazy_loading_attributes_preferred_over_placeholders(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/gallery/"
        html = (
            '<img src="placeholder.gif" data-src="real.png" '
            'data-srcset="real-1x.png 1x, real-2x.png 2x">'
        )
        self.assertEqual(engine.extract_links(html, page), [
            page + "real.png",
            page + "real-1x.png",
            page + "real-2x.png",
        ])

    def test_lazy_loading_attribute_variants_and_fallback(self):
        engine = CrawlerEngine(ConfigManager())
        page = "https://example.org/"
        for attr in ("data-src", "data-lazy-src", "data-original"):
            with self.subTest(attr=attr):
                html = f'<img src="placeholder.gif" {attr}="lazy.png">'
                self.assertEqual(engine.extract_links(html, page), [page + "lazy.png"])
        self.assertEqual(
            engine.extract_links('<img src="normal.png">', page),
            [page + "normal.png"],
        )
        self.assertEqual(
            engine.extract_links('<img src="normal.png" data-src="  ">', page),
            [page + "normal.png"],
        )
        self.assertEqual(
            engine.extract_links(
                '<source srcset="placeholder.png 1x" '
                'data-srcset="real.png 1x, real@2x.png 2x">', page,
            ),
            [page + "real.png", page + "real@2x.png"],
        )

    def test_csv_cell_neutralizes_formula_injection(self):
        # F-01：以 = + - @ 或制表/回车开头的单元格统一加单引号前缀
        for raw in ("=cmd|' /c calc'!A1", "+1", "-x", "@SUM(A1)", "\tTab", "\rCR"):
            with self.subTest(raw=raw):
                self.assertEqual("'" + raw, _csv_cell(raw))

    def test_csv_cell_plain_values_untouched(self):
        self.assertEqual("https://example.com", _csv_cell("https://example.com"))
        self.assertEqual("", _csv_cell(None))

    def test_export_unsupported_fmt_falls_back_to_txt(self):
        engine = CrawlerEngine(config=None)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nested", "report.xml")
            written = engine.export([], path, fmt="xml")
            self.assertTrue(os.path.isfile(written))
            self.assertEqual("report.xml", os.path.basename(written))


if __name__ == "__main__":
    unittest.main()
