"""mf watch / mf notify: webhook bodies per format, where the webhook comes from, and which alerts are pushed when."""

from __future__ import annotations

import contextlib
import io
import json
import os
import time
import unittest
import urllib.error
from unittest import mock

from test_myflow import Base, mf

from myflow import notify
from myflow.core import append_event

URL = "https://hooks.example/secret-token"


class Reply:
    def __init__(self, body=b"ok"):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.body


class NotifyBase(Base):
    def setUp(self):
        super().setUp()
        for k in ("MF_NOTIFY_URL", "MF_NOTIFY_FORMAT"):  # never the user's real webhook
            os.environ.pop(k, None)


class SendTest(NotifyBase):
    def test_bodies_per_format(self):
        text = "mf t1：等待你确认【push:ab】"
        for fmt, want in (("json", {"text": text}), ("slack", {"text": text}),
                          ("feishu", {"msg_type": "text", "content": {"text": text}}),
                          ("wecom", {"msgtype": "text", "text": {"content": text}})):
            body, ctype = notify.payload(text, fmt)
            self.assertEqual(json.loads(body.decode("utf-8")), want, fmt)
            self.assertEqual(ctype, "application/json; charset=utf-8")
        self.assertEqual(notify.payload(text, "ntfy"), (text.encode("utf-8"), "text/plain; charset=utf-8"))

    def test_send_posts_once_and_never_raises(self):
        seen = []

        def post(req, timeout):
            seen.append((req.full_url, req.get_method(), req.get_header("Content-type"), req.data, timeout))
            return Reply(b'{"code":0,"msg":"success"}')

        with mock.patch.object(notify.urllib.request, "urlopen", post):
            self.assertTrue(notify.send("你好", {"url": URL, "format": "feishu"}))
        body = json.dumps({"msg_type": "text", "content": {"text": "你好"}}, ensure_ascii=False).encode("utf-8")
        self.assertEqual(seen, [(URL, "POST", "application/json; charset=utf-8", body, 10)])

        def down(req, timeout):
            raise urllib.error.URLError("unreachable")

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with mock.patch.object(notify.urllib.request, "urlopen", down):
                self.assertFalse(notify.send("x", {"url": URL, "format": "json"}))
            with mock.patch.object(notify.urllib.request, "urlopen", lambda req, timeout: Reply(
                    b'{"errcode":93000,"errmsg":"invalid webhook url"}')):
                self.assertFalse(notify.send("x", {"url": URL, "format": "wecom"}))  # HTTP 200, refused in the body
            self.assertFalse(notify.send("x", {"url": "file:///etc/passwd", "format": "json"}))
            self.assertFalse(notify.send("x", {"url": URL, "format": "teams"}))
        self.assertIn("对方拒收：93000 invalid webhook url", err.getvalue())
        self.assertNotIn("secret-token", err.getvalue())  # webhook urls carry their token

    def test_environment_wins_over_the_file(self):
        self.assertEqual(notify.config(), {"url": "", "format": "json"})
        notify.config_path().parent.mkdir(parents=True, exist_ok=True)
        notify.config_path().write_text(json.dumps({"url": URL, "format": "WeCom"}))
        self.assertEqual(notify.config(), {"url": URL, "format": "wecom"})
        os.environ["MF_NOTIFY_URL"] = "https://ntfy.example/t"
        self.assertEqual(notify.config()["format"], "json")  # the file's format belongs to the file's url
        os.environ["MF_NOTIFY_FORMAT"] = "ntfy"
        self.assertEqual(notify.config(), {"url": "https://ntfy.example/t", "format": "ntfy"})


class WatchTest(NotifyBase):
    def test_crit_and_ask_once_per_window_again_when_back(self):
        tdir = self.ready()
        sent = []

        def push(text, cfg=None):
            sent.append(text)
            return True

        cfg, t0 = {"url": URL, "format": "json"}, time.time()
        stale = t0 + 3 * 3600  # 3 h without any activity: crit
        with mock.patch.object(notify, "send", push):
            self.assertEqual(notify.scan(cfg, 7200, t0), [])  # nothing needs a person
            self.assertEqual(notify.scan(cfg, 7200, t0 + 45 * 60), [])  # 45 min idle is only a warning
            self.assertEqual([al["code"] for _, al, _ in notify.scan(cfg, 7200, stale)], ["stale"])
            self.assertTrue(sent[-1].startswith("mf t1：agent 3.0h 无任何活动"), sent[-1])
            self.assertIn("mf status t1", sent[-1])
            self.assertEqual(notify.scan(cfg, 7200, stale + 600), [])  # the age in the text moved on: same alert
            self.assertEqual(len(notify.scan(cfg, 7200, stale + 7300)), 1)  # still there after --repeat-h: again
            self.assertEqual(notify.scan(cfg, 7200, t0 + 60), [])  # cleared ...
            self.assertEqual(len(notify.scan(cfg, 7200, stale + 7400)), 1)  # ... and back: pushed at once
        append_event(tdir, "brief", "confirm the push target", by="mf", phase="push:x", round=1, ask=True)
        with mock.patch.object(notify, "send", lambda text, cfg=None: False):
            out = notify.scan(cfg, 7200, stale + 7500)  # stale is not due; the question (ask + crit) is new
        self.assertEqual(sorted((al["code"], ok) for _, al, ok in out), [("gate", False), ("gate_unasked", False)])
        with mock.patch.object(notify, "send", push):
            out = notify.scan(cfg, 7200, stale + 7560)  # failed pushes are not remembered: retried
            self.assertEqual(sorted(al["code"] for _, al, _ in out), ["gate", "gate_unasked"])
            self.assertIn("mf t1：等待你确认【push:x】", "\n".join(sent[-2:]))
            append_event(tdir, "phase", "完成", by="agent", phase="done")
            self.assertEqual(notify.scan(cfg, 7200, stale + 99999), [])  # finished tasks are left alone
        self.assertEqual(json.loads(notify.state_path().read_text()), {})

    def test_digest_every_few_hours_not_again_when_the_same(self):
        """用户 12-20: mf watch pushes each unfinished task's digest every --digest-h hours (since the last report or
        pushed digest), not again while its text is the last one pushed; mf digest then starts from that push."""
        tdir = self.ready()
        sent = []

        def push(text, cfg=None):
            sent.append(text)
            return True

        cfg, t0 = {"url": URL, "format": "json"}, time.time()
        with mock.patch.object(notify, "send", push):
            self.assertEqual([tid for tid, _, ok in notify.scan_digests(cfg, 7200, t0) if ok], ["t1"])
            self.assertTrue(sent[-1].startswith("mf t1 简报（"), sent[-1])
            self.assertIn("\n无新进展\n状态：mf status t1", sent[-1])
            self.assertEqual(notify.scan_digests(cfg, 7200, t0 + 600), [])  # not due yet
            self.assertEqual(notify.scan_digests(cfg, 7200, t0 + 7300), [])  # due, but the same text
            self.edit(tdir, "L1", r"^SPEED = .*", "SPEED = 1.3")
            self.ok("try", "t1", "--lane", "L1", "--idea", "1.3")
            self.assertEqual(notify.scan_digests(cfg, 7200, t0 + 7400), [])  # looked at 100 s ago
            self.assertEqual(len(notify.scan_digests(cfg, 7200, t0 + 14600)), 1)
            self.assertIn("\n自测：L1 —→1.", sent[-1])
            self.assertEqual(len(sent), 2)
            self.assertEqual(self.ok("digest", "t1").strip(), "无新进展")  # the user has seen it
            rc, out = mf("watch", "--once", "--digest-h", "0")
            self.assertEqual(rc, 2, out)  # no webhook configured
            os.environ["MF_NOTIFY_URL"] = URL
            self.assertIn("每 2 小时推一次各任务的简报", self.ok("watch", "--once"))
            self.assertNotIn("简报", self.ok("watch", "--once", "--digest-h", "0"))
            append_event(tdir, "phase", "完成", by="agent", phase="done")
            self.assertEqual(notify.scan_digests(cfg, 7200, t0 + 99999), [])  # finished tasks are left alone

    def test_commands_need_a_webhook(self):
        self.ready()
        rc, out = mf("watch", "--once")
        self.assertEqual(rc, 2, out)
        self.assertIn("MF_NOTIFY_URL", out)
        self.assertEqual(mf("notify", "测试")[0], 2)
        os.environ["MF_NOTIFY_URL"] = URL
        with mock.patch.object(notify, "send", lambda text, cfg=None: True):
            rc, out = mf("notify", "测试")
            self.assertEqual(rc, 0, out)
            self.assertIn("已发送", out)
            rc, out = mf("watch", "--once")
            self.assertEqual(rc, 0, out)
            self.assertIn("mf watch：每 60 秒", out)
        with mock.patch.object(notify, "send", lambda text, cfg=None: False):
            rc, out = mf("notify", "测试")
            self.assertEqual(rc, 1, out)
            self.assertIn("发送失败", out)
        os.environ["MF_NOTIFY_FORMAT"] = "teams"
        rc, out = mf("watch", "--once")
        self.assertEqual(rc, 2, out)
        self.assertIn("可选 json / slack / feishu / wecom / ntfy", out)


if __name__ == "__main__":
    unittest.main()
