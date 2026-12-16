"""JJRY Hub 只读 MCP 领取客户端（stdio；无参数启动，python bridge.py stdio 同样可用）。

环境变量：JJRY_URL（默认 http://127.0.0.1:8798，只允许 127.0.0.1）、JJRY_TOKEN（Bearer，
不出现在输出/错误/日志中）、JJRY_INBOX（落盘目录，默认 Path.home()/.jjry/inbox）。
只读 GET /api/shared 与 GET /api/shared/zip（单令牌单包，无参数），不返回媒体字节。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
import zlib
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

DEFAULT_URL = "http://127.0.0.1:8798"
_HEX64 = re.compile(r"[0-9a-f]{64}")
_PACKAGE_ID = re.compile(r"[0-9a-f]{32}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")


class BridgeError(Exception):
    """面向用户的中文错误；绝不包含令牌。"""


def _check_base_url(url: str) -> str:
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https") or parts.hostname != "127.0.0.1":
        raise BridgeError("JJRY_URL 只允许 http(s)://127.0.0.1[:端口]")
    if parts.username or parts.password or parts.path not in ("", "/") or parts.query or parts.fragment:
        raise BridgeError("JJRY_URL 应为 127.0.0.1 的服务根地址")
    try:
        _ = parts.port  # accessing the property validates the port
    except ValueError:
        raise BridgeError("JJRY_URL 的端口无效") from None
    return url.strip().rstrip("/")


def _normalize_package(data: object) -> dict:
    if not isinstance(data, dict):
        raise BridgeError("共享取件应为对象")
    try:
        pid, name, lane, sha = data["id"], data["name"], data["lane"], data["sha256"]
        numbers = (data["rev"], data["ready"], data["total"])
    except KeyError:
        raise BridgeError("共享取件字段不完整") from None
    if not isinstance(pid, str) or not _PACKAGE_ID.fullmatch(pid):
        raise BridgeError("共享取件 id 应为 32 位小写十六进制")
    if not isinstance(name, str) or not isinstance(lane, str) or not lane.strip():
        raise BridgeError("共享取件缺少有效的 name/lane")
    if not isinstance(sha, str) or not _HEX64.fullmatch(sha):
        raise BridgeError("共享取件 sha256 应为 64 位小写十六进制")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in numbers):
        raise BridgeError("共享取件 rev/ready/total 应为整数")
    rev, ready, total = numbers
    if lane not in ('A', 'B') or not 0 < ready <= total:
        raise BridgeError("共享取件出口或数量无效")
    return {"id": pid, "name": _CONTROL.sub(" ", name).strip()[:300] or pid,
            "lane": lane.strip(), "rev": rev, "ready": ready, "total": total, "sha256": sha}


def _validate_contents(zf: zipfile.ZipFile, meta: dict) -> None:
    # 独立读取 bundle/1；只按行号构造路径，保留排名顺序与未交付行留下的空位。
    names = zf.namelist()
    expected = {"manifest.json", "annotations.jsonl"}
    if len(set(names)) != len(names) or not expected.issubset(names):
        raise BridgeError("取件 ZIP 有重名文件或缺少 manifest.json / annotations.jsonl")
    manifest = json.loads(zf.read("manifest.json").decode())
    if (manifest["format"] != "jjry-hub/bundle/1" or manifest["label"] not in ("tags", "caption")
            or type(manifest["media"]) is not bool or manifest["lane"] != meta["lane"]
            or any(type(manifest[k]) is not int or manifest[k] != meta[k] for k in ("rev", "ready", "total"))):
        raise BridgeError("取件 ZIP 清单格式错误或与授权元数据不一致")
    items = manifest["items"]
    lines = zf.read("annotations.jsonl").splitlines()
    if not isinstance(items, list) or len(items) != meta["ready"] or len(lines) != len(items):
        raise BridgeError("取件 ZIP 清单与标注数量不一致")
    for row, line in zip(items, lines):
        index = row["index"]
        if not 1 <= int(index) <= meta["total"] or index != f"{int(index):04d}":
            raise BridgeError("取件 ZIP 行号无效")
        text_file = f"items/{index}.txt"
        media = f"items/{index}.webp" if manifest["media"] else None
        if text_file in expected or row["file"] != text_file or row["media"] != media:
            raise BridgeError("取件 ZIP 行号重复或文件名不匹配")
        expected.add(text_file)
        text = zf.read(text_file)
        annotation = {"index": index, "file": text_file, "text": text.decode()}
        if hashlib.sha256(text).hexdigest() != row["text_sha256"] or json.loads(line.decode()) != annotation:
            raise BridgeError("取件 ZIP 文本与清单或标注不一致")
        if media:
            expected.add(media)
            payload = zf.read(media)
            if hashlib.sha256(payload).hexdigest() != row["media_sha256"]:
                raise BridgeError("取件 ZIP 媒体与清单不一致")
            with Image.open(io.BytesIO(payload), formats=["WEBP"]) as image:
                image.load()
        elif row["media_sha256"] is not None:
            raise BridgeError("纯文本取件 ZIP 不应有媒体摘要")
    if set(names) != expected:
        raise BridgeError("取件 ZIP 含清单以外的文件")


def _validate_zip(data: bytes, meta: dict) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            _validate_contents(zf, meta)
    except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, Image.DecompressionBombError,
            KeyError, TypeError, ValueError, OverflowError):
        raise BridgeError("下载内容不是有效的 JJRY 取件 ZIP") from None


class Bridge:
    """只读访客：只访问 127.0.0.1 的 /api/shared 与 /api/shared/zip。"""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 inbox: str | os.PathLike[str] | None = None,
                 transport: httpx.BaseTransport | None = None, timeout: float = 30.0) -> None:
        url = base_url if base_url is not None else (os.environ.get("JJRY_URL") or DEFAULT_URL)
        self.base_url = _check_base_url(url)
        raw_token = token if token is not None else os.environ.get("JJRY_TOKEN", "")
        self._token = (raw_token or "").strip()
        raw_inbox = inbox if inbox is not None else os.environ.get("JJRY_INBOX", "")
        self.inbox = Path(raw_inbox).expanduser() if str(raw_inbox).strip() else Path.home() / ".jjry" / "inbox"
        self._transport = transport
        self._timeout = timeout

    def __repr__(self) -> str:
        return f"Bridge(base_url={self.base_url!r}, token={'***' if self._token else '未设置'}, inbox={self.inbox!r})"

    def _scrub(self, text: str) -> str:
        return text.replace(self._token, "***") if self._token else text

    def _get(self, path: str, accept: str) -> httpx.Response:
        if not self._token:
            raise BridgeError("未设置 JJRY_TOKEN，无法访问共享取件")
        headers = {"Authorization": f"Bearer {self._token}", "Accept": accept}
        try:
            with httpx.Client(base_url=self.base_url, timeout=self._timeout, follow_redirects=False,
                              trust_env=False, transport=self._transport) as client:
                resp = client.get(path, headers=headers)
        except httpx.TimeoutException:
            raise BridgeError(f"连接本机 JJRY Hub 超时：{self.base_url}") from None
        except httpx.ConnectError:
            raise BridgeError(f"无法连接本机 JJRY Hub（{self.base_url}），请确认服务已启动") from None
        except httpx.HTTPError as exc:
            raise BridgeError(f"请求本机 JJRY Hub 失败：{type(exc).__name__}") from None
        if 300 <= resp.status_code < 400:
            raise BridgeError("本机 JJRY Hub 返回了重定向，已拒绝跟随以保护令牌")
        if resp.status_code >= 400:
            raise BridgeError(self._http_error(resp))
        return resp

    def _http_error(self, resp: httpx.Response) -> str:
        try:
            data = resp.json()
        except ValueError:
            data = None
        detail = data.get("detail") if isinstance(data, dict) else ""
        detail = self._scrub(_CONTROL.sub(" ", detail).strip()[:200]) if isinstance(detail, str) else ""
        suffix = f"：{detail}" if detail else ""
        prefix = {401: "令牌无效或已失效", 403: "取件授权已撤销", 404: "取件不存在或已撤销"}
        return f"{prefix.get(resp.status_code, '本机 JJRY Hub 返回错误')}（HTTP {resp.status_code}）{suffix}"

    def _metadata(self) -> dict:
        resp = self._get("/api/shared", "application/json")
        try:
            return _normalize_package(resp.json())
        except ValueError:
            raise BridgeError("本机 JJRY Hub 返回的共享信息不是有效 JSON") from None

    def list_packages(self) -> list[dict]:
        return [self._metadata()]

    def fetch_package(self, package: str) -> dict:
        if not isinstance(package, str) or not _PACKAGE_ID.fullmatch(package.strip()):
            raise BridgeError("package 应为 32 位小写十六进制取件 id")
        package = package.strip()
        meta = self._metadata()
        if meta["id"] != package:
            raise BridgeError("请求的取件 id 与当前令牌授权取件不一致")
        resp = self._get("/api/shared/zip", "application/zip")
        data = resp.content
        digest = hashlib.sha256(data).hexdigest()
        header = resp.headers.get("X-Zip-SHA256", "").strip().lower()
        if not _HEX64.fullmatch(header):
            raise BridgeError("响应缺少有效的 X-Zip-SHA256 校验头，已拒绝保存")
        if digest != header or digest != meta["sha256"]:
            raise BridgeError("取件 ZIP 摘要与元数据/响应头不一致，已拒绝保存")
        _validate_zip(data, meta)
        inbox = self.inbox
        tmp = inbox / f".jjry-{package}.{os.getpid()}.tmp"
        try:
            inbox.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
            target = inbox / f"jjry-{package}.zip"
            os.replace(tmp, target)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise BridgeError("写入 JJRY_INBOX 失败") from None
        return {"id": package, "name": meta["name"], "lane": meta["lane"], "rev": meta["rev"],
                "ready": meta["ready"], "total": meta["total"], "sha256": digest,
                "size": len(data), "path": str(target)}


mcp = FastMCP(
    "jjry-bridge",
    instructions="JJRY Hub 只读领取客户端：只连接本机 127.0.0.1，令牌来自 JJRY_TOKEN，不返回媒体字节。",
    log_level="WARNING",
)


def _bridge() -> Bridge:
    return Bridge()


def _call(fn) -> str:
    try:
        return fn()
    except BridgeError as exc:
        raise ToolError(str(exc)) from None


@mcp.tool()
def list_packages() -> str:
    """列出当前单包令牌对应的共享取件元数据（JSON 数组）。"""
    return _call(lambda: json.dumps(_bridge().list_packages(), ensure_ascii=False))


@mcp.tool()
def fetch_package(package: str) -> str:
    """下载并校验指定 id 的取件 ZIP，落盘后返回摘要与路径（不返回媒体字节）。"""
    return _call(lambda: json.dumps(_bridge().fetch_package(package), ensure_ascii=False))


if __name__ == "__main__":
    mcp.run(transport="stdio")
