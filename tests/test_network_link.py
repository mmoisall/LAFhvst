"""Tests for LAF Gallery network deep-link resolution (`core/network_link.py` & `/api/remote/network-link`)."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from core import network_link
from tests.conftest import pair_device


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_match_smb_share_longest_prefix_and_boundary():
    shares = [
        ("D$", r"D:\ "),
        ("LAF", r"D:\LAF"),
        ("HVST", r"D:\LAF\[HVST]"),
        ("볼거", r"D:\[[볼거]]"),
    ]
    # Exact share root
    assert network_link.match_smb_share(r"D:\LAF", shares) == ("LAF", "")
    # Longest prefix wins over parent share
    assert network_link.match_smb_share(
        r"D:\LAF\[HVST]\작가 A\소스 B", shares
    ) == ("HVST", "작가 A/소스 B")
    # Boundary check: D:\LAF2 must NOT match D:\LAF
    assert network_link.match_smb_share(r"D:\LAF2\other", shares) == ("", "")
    # Case-insensitive drive/prefix match preserves original subpath casing
    assert network_link.match_smb_share(
        r"d:\laf\SubDir\Item", [("LAF", r"D:\LAF")]
    ) == ("LAF", "SubDir/Item")
    # Admin share ending with $ is ignored
    assert network_link.match_smb_share(r"D:\unrelated", shares) == ("", "")


def test_build_laf_gallery_link_encodes_spaces_and_unicode():
    res = network_link.build_laf_gallery_link(
        r"D:\LAF\[HVST]\작가 A\소스 B",
        shares=[("LAF", r"D:\LAF")],
        hosts=["100.74.214.63", "huncom.tail1c1cb6.ts.net", "huncom"],
    )
    assert res["share"] == "LAF"
    assert res["subpath"] == "[HVST]/작가 A/소스 B"
    uri = res["deep_link"]
    assert uri is not None
    assert uri.startswith("lafgallery://open-network?")
    # Spaces must be percent-encoded (%20), never '+'
    assert "+" not in uri
    parsed = urlsplit(uri)
    assert parsed.scheme == "lafgallery"
    assert parsed.netloc == "open-network"
    qs = parse_qs(parsed.query)
    assert qs["hosts"] == ["100.74.214.63,huncom.tail1c1cb6.ts.net,huncom"]
    assert qs["share"] == ["LAF"]
    assert qs["path"] == ["[HVST]/작가 A/소스 B"]


def test_build_laf_gallery_link_none_when_no_hosts():
    res = network_link.build_laf_gallery_link(
        r"D:\LAF\[HVST]",
        shares=[("LAF", r"D:\LAF")],
        hosts=[],
    )
    assert res["deep_link"] is None
    assert res["share"] == "LAF"
    assert res["subpath"] == "[HVST]"


def test_collect_host_candidates_dedupes_and_skips_loopback(monkeypatch):
    monkeypatch.setattr(
        network_link,
        "_cached_tailscale_hosts",
        lambda force_refresh=False: [
            "100.74.214.63",
            "huncom.tail1c1cb6.ts.net",
            "huncom",
        ],
    )
    monkeypatch.setattr(network_link.socket, "gethostname", lambda: "HUNCOM")
    hosts = network_link.collect_host_candidates("127.0.0.1:17363")
    assert hosts == ["100.74.214.63", "huncom.tail1c1cb6.ts.net", "huncom"]

    hosts_with_req = network_link.collect_host_candidates("100.74.214.63:17363")
    assert hosts_with_req == ["100.74.214.63", "huncom.tail1c1cb6.ts.net", "huncom"]

    hosts_with_lan = network_link.collect_host_candidates("192.168.0.10:17363")
    assert hosts_with_lan == [
        "100.74.214.63",
        "huncom.tail1c1cb6.ts.net",
        "huncom",
        "192.168.0.10",
    ]


def test_remote_network_link_endpoint_for_remote_device(
    local_client, remote_client, monkeypatch, tmp_path
):
    share_root = tmp_path / "LAF"
    target_dir = share_root / "[HVST]" / "ArtistA"
    target_dir.mkdir(parents=True)

    explorer_calls = []
    monkeypatch.setattr("server._open_in_explorer", lambda p: explorer_calls.append(p))
    monkeypatch.setattr("server._source_directory", lambda sid: str(target_dir) if sid == 42 else None)
    monkeypatch.setattr(network_link, "list_smb_shares", lambda force_refresh=False: [("LAF", str(share_root))])
    monkeypatch.setattr(
        network_link,
        "collect_host_candidates",
        lambda request_host=None, force_refresh=False: ["100.74.214.63", "huncom.tail1c1cb6.ts.net"],
    )

    claimed = pair_device(local_client, remote_client)
    token = claimed["device_token"]

    resp = remote_client.get(
        "/api/remote/network-link?kind=source&id=42",
        headers=auth(token),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["ok"] is True
    assert data["share"] == "LAF"
    assert data["subpath"] == "[HVST]/ArtistA"
    assert data["deep_link"].startswith("lafgallery://open-network?")
    # Must NEVER launch Windows Explorer on PC
    assert explorer_calls == []

    # 404 for unknown source
    missing = remote_client.get(
        "/api/remote/network-link?kind=source&id=999999",
        headers=auth(token),
    )
    assert missing.status_code == 404

    # 422 when id missing for source/folder
    bad = remote_client.get(
        "/api/remote/network-link?kind=source",
        headers=auth(token),
    )
    assert bad.status_code == 422
