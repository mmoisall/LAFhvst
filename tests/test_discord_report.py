"""Tests for periodic Discord status reporting and [RESCUED] image uploads."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PIL import Image

import server
from core import discord_report, models, notifier, post_audit
from core.database import get_session
from tests.conftest import pair_device
from tests.test_remote_access import auth
from tests.test_remote_stop import make_source


class MultipartReceiver:
    """Local HTTP receiver capturing raw headers and body (JSON or multipart)."""

    def __init__(self, status: int = 204):
        self.requests: list[dict] = []
        self.status = status
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(length) if length else b""
                receiver.requests.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                self.send_response(receiver.status)
                self.send_header("content-length", "0")
                self.end_headers()

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/webhook"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def receiver():
    inst = MultipartReceiver()
    yield inst
    inst.close()


@pytest.fixture(autouse=True)
def _reset_report_settings():
    discord_report.reset_runtime_state()
    notifier.clear_recent()
    server.SETTINGS.update(
        {
            "notifyWebhookUrl": "",
            "notifyPreset": "json",
            "discordReportEnabled": False,
            "discordReportWebhookUrl": "",
            "discordReportIntervalMinutes": 60,
            "discordReportIncludeRescued": True,
            "discordReportMaxRescuedImages": 4,
            "discordReportSpoiler": True,
            "discordReportSkipEmpty": False,
            "discordReportLastAt": "",
        }
    )
    yield
    discord_report.reset_runtime_state()


def _make_png(path: str, size: tuple[int, int] = (32, 32), color=(120, 80, 200)) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img = Image.new("RGB", size, color=color)
    img.save(path, format="PNG")
    return path


# --- Unit tests ------------------------------------------------------------


def test_encode_multipart_form_structure():
    payload = {"embeds": [{"title": "hello"}]}
    body, content_type = notifier.encode_multipart_form(
        payload,
        [("SPOILER_rescued_1_abc.png", b"\x89PNGdata", "image/png")],
    )
    assert content_type.startswith("multipart/form-data; boundary=")
    boundary = content_type.split("boundary=", 1)[1]
    assert f"--{boundary}\r\n".encode("utf-8") in body
    assert b'name="payload_json"' in body
    assert b'"title": "hello"' in body
    assert b'name="files[0]"; filename="SPOILER_rescued_1_abc.png"' in body
    assert b"\x89PNGdata" in body
    assert f"--{boundary}--\r\n".encode("utf-8") in body


def test_resolve_webhook_url_priority_and_fallback():
    assert (
        discord_report.resolve_webhook_url(
            {
                "discordReportWebhookUrl": "https://discord.com/api/webhooks/1/a",
                "notifyPreset": "discord",
                "notifyWebhookUrl": "https://discord.com/api/webhooks/2/b",
            }
        )
        == "https://discord.com/api/webhooks/1/a"
    )
    assert (
        discord_report.resolve_webhook_url(
            {
                "discordReportWebhookUrl": "",
                "notifyPreset": "discord",
                "notifyWebhookUrl": "https://discord.com/api/webhooks/2/b",
            }
        )
        == "https://discord.com/api/webhooks/2/b"
    )
    assert (
        discord_report.resolve_webhook_url(
            {
                "discordReportWebhookUrl": "",
                "notifyPreset": "json",
                "notifyWebhookUrl": "https://example.com/hook",
            }
        )
        == ""
    )


def test_is_report_due_timing():
    base = {
        "discordReportEnabled": True,
        "discordReportWebhookUrl": "http://127.0.0.1:9999/hook",
        "discordReportIntervalMinutes": 60,
        "discordReportLastAt": "",
    }
    now = datetime(2026, 12, 30, 12, 0, 0)
    assert discord_report.is_report_due(base, now=now) is True

    recent = dict(base, discordReportLastAt=(now - timedelta(minutes=30)).isoformat())
    assert discord_report.is_report_due(recent, now=now) is False

    elapsed = dict(base, discordReportLastAt=(now - timedelta(minutes=61)).isoformat())
    assert discord_report.is_report_due(elapsed, now=now) is True

    disabled = dict(base, discordReportEnabled=False)
    assert discord_report.is_report_due(disabled, now=now) is False


def test_prepare_rescued_attachments_spoiler_and_filter(tmp_path):
    img1 = _make_png(str(tmp_path / "a.png"))
    img2 = _make_png(str(tmp_path / "b.png"))
    vid = str(tmp_path / "c.mp4")
    with open(vid, "wb") as fh:
        fh.write(b"fake mp4")

    items = [
        {"post_id": "111", "label": "twitter - artistA", "file_path": img1, "sensitive": False},
        {"post_id": "222", "label": "pixiv - artistB", "file_path": vid, "sensitive": False},
        {"post_id": "333", "label": "twitter - artistC", "file_path": img2, "sensitive": True},
    ]

    # spoiler_all=False: only sensitive item gets SPOILER_
    files, meta = discord_report.prepare_rescued_attachments(
        items, max_images=4, spoiler_all=False
    )
    assert len(files) == 2
    assert files[0][0] == "rescued_1_111.png"
    assert meta[0]["spoiler"] is False
    assert files[1][0] == "SPOILER_rescued_2_333.png"
    assert meta[1]["spoiler"] is True

    # spoiler_all=True: all items get SPOILER_
    files_all, meta_all = discord_report.prepare_rescued_attachments(
        items, max_images=1, spoiler_all=True
    )
    assert len(files_all) == 1
    assert files_all[0][0].startswith("SPOILER_")
    assert meta_all[0]["spoiler"] is True


def test_prepare_rescued_attachments_compresses_oversized_image(tmp_path, monkeypatch):
    # Force a tiny max-bytes limit to verify Pillow re-encoding path without creating a huge file.
    big_path = _make_png(str(tmp_path / "big.png"), size=(400, 400))
    monkeypatch.setattr(discord_report, "MAX_DISCORD_FILE_BYTES", 500)
    # Create an image whose PNG is > 500 bytes (noisy pixels)
    rng = Image.effect_noise((256, 256), 100.0).convert("RGB")
    rng.save(big_path, format="PNG")
    assert os.path.getsize(big_path) > 500

    # Set limit large enough for compressed JPEG but smaller than noisy PNG
    png_size = os.path.getsize(big_path)
    monkeypatch.setattr(discord_report, "MAX_DISCORD_FILE_BYTES", png_size - 10)

    items = [{"post_id": "big1", "label": "twitter - big", "file_path": big_path, "sensitive": False}]
    files, meta = discord_report.prepare_rescued_attachments(
        items, max_images=4, spoiler_all=False
    )
    assert len(files) == 1
    assert files[0][0].endswith(".jpg")
    assert files[0][2] == "image/jpeg"
    assert len(files[0][1]) <= png_size - 10


def test_build_discord_payload_inline_vs_spoiler():
    snapshot = {
        "since": "2026-12-30T11:00:00",
        "now": "2026-12-30T12:00:00",
        "window_minutes": 60,
        "runs": {"total": 3, "ok": 2, "error": 1, "new_files": 12, "top_sources": [{"source_id": 1, "label": "twitter - A", "new_files": 12}]},
        "sources": {"total": 5, "active": 4, "error_count": 1, "deleted_unconfirmed_count": 0, "problem_sources": [{"source_id": 2, "label": "pixiv - B", "kind": "error", "reason": "429"}]},
        "rescued": {"new_gone_count": 2, "total_gone_count": 10, "items": [{"label": "twitter - A", "post_id": "9001", "post_url": "https://x.com/a/status/9001"}]},
        "system": {"scheduler_enabled": True, "disk_free_bytes": 10 * 1024**3, "disk_total_bytes": 100 * 1024**3},
        "is_empty": False,
    }
    attached_meta = [
        {"filename": "rescued_1_9001.png", "spoiler": False, "item": {"label": "twitter - A", "post_id": "9001", "post_url": "https://x.com/a/status/9001"}},
        {"filename": "SPOILER_rescued_2_9002.png", "spoiler": True, "item": {"label": "twitter - A", "post_id": "9002", "post_url": ""}},
    ]
    payload, summary = discord_report.build_discord_payload(snapshot, attached_meta)
    assert len(payload["embeds"]) == 2  # main + 1 non-spoiler image embed
    assert payload["embeds"][1]["image"]["url"] == "attachment://rescued_1_9001.png"
    assert "첨부 2건" in summary


def test_ssrf_blocked_in_report():
    server.SETTINGS["discordReportWebhookUrl"] = "http://169.254.169.254/latest/meta-data"
    res = discord_report.send_report(settings=server.SETTINGS, force=True)
    assert res["ok"] is False
    assert res["error"] == "invalid-url"


# --- API & Integration tests -----------------------------------------------


def test_report_send_uploads_rescued_image_and_updates_last_at(local_client, receiver, tmp_path):
    server.SETTINGS["discordReportWebhookUrl"] = receiver.url
    server.SETTINGS["discordReportSpoiler"] = False

    # Create a source + folder with a rescued image in [RESCUED]
    root_dir = tmp_path / "[HVST]"
    root_dir.mkdir()
    source_id = make_source(local_client, name="GAMOU")

    session = get_session()
    try:
        folder = models.Folder(name=str(root_dir))
        session.add(folder)
        session.flush()
        src = session.get(models.Source, source_id)
        src.folder_id = folder.id
        src.site = "twitter"
        src.run_status = "done"
        session.commit()
        src_dict = models.source_to_dict(session, src)
        source_dir = src_dict["download_directory"]
        save_path = src_dict["save_path"]
        root_name = src_dict["root_name"]

        rescued_rel = "2026-12-30 - GAMOU - twitter - 123456.png"
        rescued_abs = post_audit.archive_target(source_dir, save_path, rescued_rel, root_name)
        _make_png(rescued_abs)

        now = datetime.now()
        session.add(
            models.RunHistory(
                source_id=source_id,
                site="twitter",
                name="GAMOU",
                status="ok",
                started_at=now - timedelta(minutes=2),
                finished_at=now - timedelta(minutes=1),
                new_files=5,
                attempts=1,
            )
        )
        session.add(
            models.PostMissing(
                site="twitter",
                source_id=source_id,
                post_id="123456",
                post_url="https://x.com/gamou/status/123456",
                media_rel=rescued_rel,
                archived_rel=rescued_rel,
                archive_method="link",
                state=post_audit.STATE_GONE,
                checks=2,
                gone_at=now - timedelta(minutes=5),
            )
        )
        session.commit()
    finally:
        session.close()

    # Preview endpoint sees the rescued attachment
    preview = local_client.get("/api/notify/report/preview").json()
    assert preview["snapshot"]["runs"]["new_files"] == 5
    assert preview["snapshot"]["rescued"]["new_gone_count"] == 1
    assert len(preview["attachments"]) == 1

    # Send report
    resp = local_client.post("/api/notify/report/send", json={})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True, body
    assert body["attached_count"] == 1
    assert server.SETTINGS["discordReportLastAt"] == body["sent_at"]

    assert len(receiver.requests) == 1
    req = receiver.requests[0]
    assert req["headers"]["content-type"].startswith("multipart/form-data;")
    assert b"rescued_1_123456.png" in req["body"]
    assert b"twitter - GAMOU" in req["body"]

    # Recorded in recent notifications as event="report"
    events = local_client.get("/api/notify/recent").json()["events"]
    assert any(e["event"] == "report" and e["webhook"]["ok"] is True for e in events)


def test_report_tick_skips_empty_when_configured(local_client, receiver):
    session = get_session()
    try:
        session.query(models.RunHistory).delete()
        session.query(models.PostMissing).delete()
        session.commit()
    finally:
        session.close()

    server.SETTINGS["discordReportEnabled"] = True
    server.SETTINGS["discordReportWebhookUrl"] = receiver.url
    server.SETTINGS["discordReportSkipEmpty"] = True
    server.SETTINGS["discordReportLastAt"] = ""

    asyncio.run(server._discord_report_tick())
    assert receiver.requests == []
    # Empty skip still advances last_at so it doesn't spin every 30s tick
    assert server.SETTINGS["discordReportLastAt"] != ""


def test_report_remote_permissions_and_local_only_setting(local_client, remote_client, receiver):
    server.SETTINGS["discordReportWebhookUrl"] = receiver.url
    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]

    # Remote cannot modify discordReportWebhookUrl via /api/settings
    post_resp = remote_client.post(
        "/api/settings",
        json={"discordReportWebhookUrl": "http://127.0.0.1:1/evil"},
        headers=auth(token),
    )
    assert post_resp.status_code in (200, 403), post_resp.text
    assert server.SETTINGS["discordReportWebhookUrl"] == receiver.url

    # /api/notify/report/send requires control auth
    assert remote_client.post("/api/notify/report/send", json={}).status_code == 401
    ok_resp = remote_client.post(
        "/api/notify/report/send", json={}, headers=auth(token)
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["ok"] is True
