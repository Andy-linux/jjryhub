"""bridge.py 单元测试：全部用 httpx.MockTransport / tmp_path，不访问真实服务。"""

import asyncio
import hashlib
import io
import json
import zipfile

import httpx
import pytest
from PIL import Image
from mcp.server.fastmcp.exceptions import ToolError

import bridge

PKG_ID = "0123456789abcdef0123456789abcdef"
OTHER_ID = "fedcba9876543210fedcba9876543210"
TOKEN = "secret-token-value-123"
BASE = "http://127.0.0.1:8798"


def contents(media=False):
    entries, rows, annotations = {}, [], []
    for index, text in [("0004", "甲\n乙"), ("0001", "丙")]:
        name = f"items/{index}.txt"
        entries[name] = text.encode()
        preview = preview_sha = None
        if media:
            preview = f"items/{index}.webp"
            buf = io.BytesIO()
            Image.new("RGB", (int(index), 2)).save(buf, "WEBP")
            entries[preview] = buf.getvalue()
            preview_sha = hashlib.sha256(entries[preview]).hexdigest()
        rows.append(dict(index=index, file=name, text_sha256=hashlib.sha256(entries[name]).hexdigest(),
                         media=preview, media_sha256=preview_sha))
        annotations.append(dict(index=index, file=name, text=text))
    entries["annotations.jsonl"] = "".join(json.dumps(a) + "\n" for a in annotations)
    entries["manifest.json"] = json.dumps(dict(format="jjry-hub/bundle/1", label="tags", media=media,
                                          lane="A", rev=3, ready=2, total=5, items=rows))
    return entries


def build_zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


ZIP_BYTES = build_zip(contents())
ZIP_SHA = hashlib.sha256(ZIP_BYTES).hexdigest()
META = {
    "id": PKG_ID,
    "name": "JJRY · A",
    "lane": "A",
    "rev": 3,
    "ready": 2,
    "total": 5,
    "sha256": ZIP_SHA,
}


def make(tmp_path, handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)

    client = bridge.Bridge(base_url=BASE, token=TOKEN, inbox=tmp_path / "inbox",
                           transport=httpx.MockTransport(wrapped))
    return client, seen


def json_resp(data, status=200):
    return httpx.Response(status, json=data)


def shared_zip_handler(meta=None, body=None, header=None, requests_log=None):
    body = ZIP_BYTES if body is None else body
    header = hashlib.sha256(body).hexdigest() if header is None else header

    def handler(request):
        if request.url.path == "/api/shared":
            return json_resp(meta if meta is not None else META)
        if request.url.path == "/api/shared/zip":
            headers = {"Content-Type": "application/zip"}
            if header is not False:
                headers["X-Zip-SHA256"] = header
            return httpx.Response(200, content=body, headers=headers)
        return json_resp({"detail": "not found"}, 404)

    return handler


def test_default_config_uses_loopback_and_env(monkeypatch, tmp_path):
    monkeypatch.delenv("JJRY_URL", raising=False)
    monkeypatch.setenv("JJRY_TOKEN", " tok ")
    monkeypatch.setenv("JJRY_INBOX", str(tmp_path / "box"))
    b = bridge.Bridge()
    assert b.base_url == "http://127.0.0.1:8798"
    assert b._token == "tok"
    assert b.inbox == tmp_path / "box"


def test_default_inbox_is_home_jjry_inbox(monkeypatch, tmp_path):
    monkeypatch.delenv("JJRY_INBOX", raising=False)
    monkeypatch.delenv("JJRY_URL", raising=False)
    monkeypatch.setattr(bridge.Path, "home", classmethod(lambda cls: tmp_path))
    b = bridge.Bridge()
    assert b.inbox == tmp_path / ".jjry" / "inbox"


@pytest.mark.parametrize("url", [
    "http://localhost:8798",
    "http://192.168.1.5:8798",
    "https://example.com",
    "http://127.0.0.1.evil.test:8798",
    "http://user:pw@127.0.0.1:8798",
    "http://127.0.0.1:8798/sub",
    "http://127.0.0.1:8798/?x=1",
    "http://127.0.0.1:99999",
    "not-a-url",
])
def test_rejects_non_contract_urls(url):
    with pytest.raises(bridge.BridgeError):
        bridge.Bridge(base_url=url, token=TOKEN)


def test_list_packages_reads_single_shared_object(tmp_path):
    meta = dict(META, media=True, task_id="should-be-dropped")
    b, seen = make(tmp_path, shared_zip_handler(meta=meta))
    packages = b.list_packages()
    assert packages == [META]
    assert len(seen) == 1
    req = seen[0]
    assert req.url.path == "/api/shared"
    assert req.url.query == b""
    assert req.headers["authorization"] == f"Bearer {TOKEN}"
    assert req.headers["accept"] == "application/json"


def test_list_packages_rejects_malformed_metadata(tmp_path):
    b, _ = make(tmp_path, lambda r: json_resp({"detail": "x"}))  # noqa: ARG005
    with pytest.raises(bridge.BridgeError):
        b.list_packages()
    for bad in ({"id": "short"}, dict(META, id=OTHER_ID.upper()),
                dict(META, sha256="xyz"), dict(META, rev="3"),
                dict(META, ready=True), dict(META, lane="")):
        b2, _ = make(tmp_path, lambda r, bad=bad: json_resp(bad))  # noqa: ARG005
        with pytest.raises(bridge.BridgeError):
            b2.list_packages()


def test_fetch_package_downloads_validates_and_saves(tmp_path):
    b, seen = make(tmp_path, shared_zip_handler())
    result = b.fetch_package(PKG_ID)
    assert result["id"] == PKG_ID
    assert result["name"] == META["name"]
    assert result["lane"] == "A"
    assert (result["rev"], result["ready"], result["total"]) == (3, 2, 5)
    assert result["sha256"] == ZIP_SHA
    assert result["size"] == len(ZIP_BYTES)
    saved = tmp_path / "inbox" / f"jjry-{PKG_ID}.zip"
    assert result["path"] == str(saved)
    assert saved.read_bytes() == ZIP_BYTES
    assert [r.url.path for r in seen] == ["/api/shared", "/api/shared/zip"]
    assert all(r.url.query == b"" for r in seen)
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)
    assert seen[1].headers["accept"] == "application/zip"
    # 返回摘要而不是媒体字节
    text = json.dumps(result, ensure_ascii=False)
    assert "PK" not in text and ZIP_SHA in text
    # 没有遗留临时文件
    assert [p.name for p in (tmp_path / "inbox").iterdir()] == [f"jjry-{PKG_ID}.zip"]


def test_fetch_package_requires_matching_requested_id(tmp_path):
    b, seen = make(tmp_path, shared_zip_handler(meta=dict(META, id=OTHER_ID)))
    with pytest.raises(bridge.BridgeError, match="不一致"):
        b.fetch_package(PKG_ID)
    assert [r.url.path for r in seen] == ["/api/shared"]
    assert not (tmp_path / "inbox").exists()


@pytest.mark.parametrize("bad_id", ["", "abc", PKG_ID.upper(), "../" + PKG_ID, PKG_ID + "0"])
def test_fetch_package_rejects_non_contract_ids(tmp_path, bad_id):
    b, seen = make(tmp_path, shared_zip_handler())
    with pytest.raises(bridge.BridgeError, match="32 位"):
        b.fetch_package(bad_id)
    assert seen == []


def test_fetch_package_rejects_digest_header_mismatch(tmp_path):
    b, _ = make(tmp_path, shared_zip_handler(header="0" * 64))
    with pytest.raises(bridge.BridgeError, match="不一致"):
        b.fetch_package(PKG_ID)
    assert not (tmp_path / "inbox").exists()


def test_fetch_package_rejects_metadata_digest_mismatch(tmp_path):
    meta = dict(META, sha256="1" * 64)
    b, _ = make(tmp_path, shared_zip_handler(meta=meta))
    with pytest.raises(bridge.BridgeError, match="不一致"):
        b.fetch_package(PKG_ID)
    assert not (tmp_path / "inbox").exists()


def test_fetch_package_requires_digest_header(tmp_path):
    b, _ = make(tmp_path, shared_zip_handler(header=False))
    with pytest.raises(bridge.BridgeError, match="X-Zip-SHA256"):
        b.fetch_package(PKG_ID)
    assert not (tmp_path / "inbox").exists()


def test_fetch_package_rejects_invalid_zip_with_matching_hash(tmp_path):
    broken = b"not a zip"
    meta = dict(META, sha256=hashlib.sha256(broken).hexdigest())
    b, _ = make(tmp_path, shared_zip_handler(meta=meta, body=broken))
    with pytest.raises(bridge.BridgeError, match="ZIP"):
        b.fetch_package(PKG_ID)
    assert not (tmp_path / "inbox").exists()


def test_fetch_package_rejects_zip_without_manifest(tmp_path):
    entries = contents()
    del entries["manifest.json"]
    no_manifest = build_zip(entries)
    meta = dict(META, sha256=hashlib.sha256(no_manifest).hexdigest())
    b, _ = make(tmp_path, shared_zip_handler(meta=meta, body=no_manifest))
    with pytest.raises(bridge.BridgeError, match="manifest.json"):
        b.fetch_package(PKG_ID)
    assert not (tmp_path / "inbox").exists()


def test_fetch_decodes_ranked_webp_with_gaps(tmp_path):
    body = build_zip(contents(media=True))
    meta = dict(META, sha256=hashlib.sha256(body).hexdigest())
    b, _ = make(tmp_path, shared_zip_handler(meta, body))
    assert b.fetch_package(PKG_ID)["sha256"] == meta["sha256"]


@pytest.mark.parametrize("problem", ["lane", "rev", "total", "ready", "duplicate", "path", "txt", "jsonl",
                                      "missing", "extra", "swapped", "invalid_webp", "hidden_media"])
def test_reject_inconsistent_contents_even_with_fresh_outer_hash(tmp_path, problem):
    files = contents(media=True)
    manifest = json.loads(files["manifest.json"])
    first, last = manifest["items"]
    if problem in ("lane", "rev", "total", "ready"):
        manifest[problem] = "B" if problem == "lane" else 9
    elif problem == "duplicate":
        manifest["items"][1] = first
    elif problem == "path":
        last["media"] = first["media"]
    elif problem == "txt":
        files[last["file"]] = b"wrong text"
    elif problem == "jsonl":
        lines = files["annotations.jsonl"].splitlines()
        files["annotations.jsonl"] = lines[0] + "\n" + json.dumps(dict(json.loads(lines[1]), text="wrong"))
    elif problem == "missing":
        del files[last["media"]]
    elif problem == "extra":
        files["items/0002.txt"] = b"unlisted"
    elif problem == "swapped":
        files[last["media"]] = files[first["media"]]
    elif problem == "invalid_webp":
        files[last["media"]] = b"RIFF\x10\0\0\0WEBPbroken"
        last["media_sha256"] = hashlib.sha256(files[last["media"]]).hexdigest()
    elif problem == "hidden_media":
        manifest["media"] = False
    files["manifest.json"] = json.dumps(manifest)
    body = build_zip(files)
    meta = dict(META, sha256=hashlib.sha256(body).hexdigest())
    b, _ = make(tmp_path, shared_zip_handler(meta, body))
    with pytest.raises(bridge.BridgeError, match="ZIP"):
        b.fetch_package(PKG_ID)
    assert not b.inbox.exists()


def test_inbox_write_failure_is_reported(tmp_path):
    (tmp_path / "inbox").write_text("not a directory", encoding="utf-8")
    b, _ = make(tmp_path, shared_zip_handler())
    with pytest.raises(bridge.BridgeError, match="JJRY_INBOX"):
        b.fetch_package(PKG_ID)


def test_missing_token_does_not_hit_network(tmp_path):
    seen = []
    transport = httpx.MockTransport(lambda r: seen.append(r) or json_resp(META))
    b = bridge.Bridge(base_url=BASE, token="", inbox=tmp_path, transport=transport)
    for call in (b.list_packages, lambda: b.fetch_package(PKG_ID)):
        with pytest.raises(bridge.BridgeError, match="JJRY_TOKEN"):
            call()
    assert seen == []


def test_auth_error_is_mapped_and_token_never_leaks(tmp_path):
    def handler(request):
        return json_resp({"detail": f"需要单包授权 {TOKEN}"}, 401)

    b, seen = make(tmp_path, handler)
    with pytest.raises(bridge.BridgeError) as exc:
        b.list_packages()
    msg = str(exc.value)
    assert "HTTP 401" in msg
    assert TOKEN not in msg and "***" in msg
    assert TOKEN not in repr(b)
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_revoked_grant_403_message(tmp_path):
    b, _ = make(tmp_path, lambda r: json_resp({"detail": "授权已失效"}, 403))  # noqa: ARG005
    with pytest.raises(bridge.BridgeError) as exc:
        b.fetch_package(PKG_ID)
    msg = str(exc.value)
    assert "已撤销" in msg and "HTTP 403" in msg and "授权已失效" in msg


def test_not_found_404_message(tmp_path):
    b, _ = make(tmp_path, lambda r: json_resp({"detail": "交付版本不存在"}, 404))  # noqa: ARG005
    with pytest.raises(bridge.BridgeError) as exc:
        b.list_packages()
    assert "HTTP 404" in str(exc.value) and "交付版本不存在" in str(exc.value)


def test_redirect_not_followed_to_protect_token(tmp_path):
    def handler(request):
        return httpx.Response(307, headers={"Location": "http://192.168.1.9/steal"})

    b, seen = make(tmp_path, handler)
    with pytest.raises(bridge.BridgeError, match="重定向"):
        b.list_packages()
    assert len(seen) == 1


def test_connection_error_is_chinese(tmp_path):
    def boom(request):
        raise httpx.ConnectError("no route", request=request)

    b, _ = make(tmp_path, boom)
    with pytest.raises(bridge.BridgeError) as exc:
        b.list_packages()
    assert "无法连接本机 JJRY Hub" in str(exc.value)
    assert TOKEN not in str(exc.value)


def test_mcp_registers_exactly_two_tools():
    tools = asyncio.run(bridge.mcp.list_tools())
    assert sorted(t.name for t in tools) == ["fetch_package", "list_packages"]
    assert all(t.description for t in tools)


def test_tools_return_json_text_via_injected_bridge(tmp_path, monkeypatch):
    import json as _json

    def fake_bridge():
        client, _ = make(tmp_path, shared_zip_handler())
        return client

    monkeypatch.setattr(bridge, "_bridge", fake_bridge)
    listed = _json.loads(bridge.list_packages())
    assert listed == [META]
    fetched = _json.loads(bridge.fetch_package(PKG_ID))
    assert fetched["sha256"] == ZIP_SHA
    assert fetched["path"].endswith(f"jjry-{PKG_ID}.zip")
    assert "PK" not in bridge.fetch_package(PKG_ID)


def test_tool_errors_raise_tool_error_without_token(tmp_path, monkeypatch):
    def fake_bridge():
        client, _ = make(tmp_path, lambda r: json_resp({"detail": f"失效 {TOKEN}"}, 403))
        return client

    monkeypatch.setattr(bridge, "_bridge", fake_bridge)
    with pytest.raises(ToolError) as exc:
        bridge.fetch_package(PKG_ID)
    msg = str(exc.value)
    assert "已撤销" in msg and TOKEN not in msg

    monkeypatch.setattr(bridge, "_bridge", lambda: bridge.Bridge(base_url=BASE, token="", inbox=tmp_path))
    with pytest.raises(ToolError, match="JJRY_TOKEN"):
        bridge.list_packages()
