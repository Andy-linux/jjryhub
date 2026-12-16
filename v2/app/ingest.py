"""图片导入与标注正规化（无数据库）。

parse_files：解析一次导入的文件列表（1-20 张图片 + 同词干 .json/.jsonl 旁注，
或 manifest.jsonl 清单），真实解码静图生成 WebP 预览，按出现顺序输出条目；
重复图片（同 sha、不同业务来源）保留为独立条目，不做去重。
normalize：把真实 GBC（graph）、原生标注数组（annotations）、caption 正规化为 Ann 列表。
支持的 kind 仅 image/entity/relation/composition；文字保留原文前后空格。
所有用户可见错误以中文 ValueError 抛出，不静默吞掉。
"""
from __future__ import annotations

import hashlib
import io
import json
import os

from PIL import Image, ImageOps, UnidentifiedImageError

__all__ = ["normalize", "parse_files"]

KINDS = ("image", "entity", "relation", "composition")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
SIDECAR_EXTS = {".json", ".jsonl"}
MANIFEST_NAME = "manifest.jsonl"
MAX_IMAGES = 20
WEBP_QUALITY = 80
_DIGITS = 4
_BBOX_FIELDS = ("left", "top", "right", "bottom")


# ---------------------------------------------------------------------------
# 标注正规化
# ---------------------------------------------------------------------------


def _norm_kind(value, where: str) -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise ValueError(f"{where}的 kind 不支持：{value!r}（可用 {'/'.join(KINDS)}）")
    return value


def _require_text(value, where: str) -> str:
    """返回标注原文（不裁剪空格），空或纯空白视为缺少文字。"""
    if not isinstance(value, str):
        raise ValueError(f"{where}的 text 应为文字")
    if not value.strip():
        raise ValueError(f"{where}缺少文字内容")
    return value


def _norm_bbox(raw, where: str):
    """正规化为 [left, top, right, bottom]，坐标必须在 0..1 内且面积为正。"""
    if raw is None:
        return None
    if isinstance(raw, dict):
        missing = [key for key in _BBOX_FIELDS if key not in raw]
        if missing:
            raise ValueError(f"{where}的 bbox 缺少字段：{'、'.join(missing)}")
        raw = [raw[key] for key in _BBOX_FIELDS]
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError(f"{where}的 bbox 应为 [left, top, right, bottom] 或 {{left, top, right, bottom}}")
    values: list[float] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{where}的 bbox 坐标须为 0..1 的数字")
        number = float(value)
        if not 0.0 <= number <= 1.0:
            raise ValueError(f"{where}的 bbox 坐标须在 0..1 内：{value}")
        values.append(number)
    left, top, right, bottom = values
    if right <= left or bottom <= top:
        raise ValueError(f"{where}的 bbox 需满足 left<right 且 top<bottom")
    return [round(left, _DIGITS), round(top, _DIGITS), round(right, _DIGITS), round(bottom, _DIGITS)]


def _norm_links(raw, where: str) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{where}的 links 应为列表")
    links: list[dict] = []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ValueError(f"{where}的 links 第 {index} 项应为对象")
        target = entry.get("target")
        text = entry.get("text")
        if not isinstance(target, str) or not isinstance(text, str):
            raise ValueError(f"{where}的 links 第 {index} 项需含文字 target 与 text")
        links.append({"target": target, "text": text})
    return links


def _norm_ann(item, where: str) -> dict:
    if not isinstance(item, dict):
        raise ValueError(f"{where}应为对象")
    kind = _norm_kind(item.get("kind"), where)
    text = _require_text(item.get("text"), where)
    vertex = item.get("vertex", "")
    if not isinstance(vertex, str):
        raise ValueError(f"{where}的 vertex 应为文字（根标注用 ''）")
    return {
        "kind": kind,
        "text": text,
        "vertex": vertex,
        "bbox": _norm_bbox(item.get("bbox"), where),
        "links": _norm_links(item.get("links"), where),
    }


def _gbc_links(vertex: dict, where: str) -> list[dict]:
    """GBC 顶点 out_edges → Ann.links（边只作结构链接，不单独成为 relation 标注）。"""
    edges = vertex.get("out_edges", [])
    if not isinstance(edges, list):
        raise ValueError(f"{where}的 out_edges 应为列表")
    links: list[dict] = []
    for index, edge in enumerate(edges, 1):
        edge_where = f"{where}第 {index} 条 out_edge"
        if not isinstance(edge, dict):
            raise ValueError(f"{edge_where}应为对象")
        target = edge.get("target")
        text = edge.get("text", "")
        if not isinstance(target, str) or not isinstance(text, str):
            raise ValueError(f"{edge_where}需含文字 target 与 text")
        links.append({"target": target, "text": text})
    return links


def _gbc_annotations(graph, out: list[dict]) -> None:
    if not isinstance(graph, dict):
        raise ValueError("graph 应为对象")
    vertices = graph.get("vertices")
    if not isinstance(vertices, list):
        raise ValueError("graph.vertices 应为列表")
    seen: set[str] = set()
    for index, vertex in enumerate(vertices, 1):
        where = f"graph 第 {index} 个顶点"
        if not isinstance(vertex, dict):
            raise ValueError(f"{where}应为对象")
        vid = vertex.get("vertex_id")
        if not isinstance(vid, str):
            raise ValueError(f"{where}的 vertex_id 应为文字（根顶点用 ''）")
        if vid in seen:
            raise ValueError(f"graph 顶点 vertex_id 重复：{vid!r}")
        seen.add(vid)
        kind = _norm_kind(vertex.get("label"), where)
        bbox = _norm_bbox(vertex.get("bbox"), where)
        links = _gbc_links(vertex, where)
        descs = vertex.get("descs")
        if not isinstance(descs, list) or not descs:
            raise ValueError(f"{where}缺少 descs")
        for desc_index, desc in enumerate(descs, 1):
            desc_where = f"{where}第 {desc_index} 条 desc"
            if not isinstance(desc, dict):
                raise ValueError(f"{desc_where}应为对象")
            text = _require_text(desc.get("text"), desc_where)
            out.append(
                {
                    "kind": kind,
                    "text": text,
                    "vertex": vid,
                    "bbox": list(bbox) if bbox is not None else None,
                    "links": [dict(link) for link in links],
                }
            )


def _caption_annotations(caption, out: list[dict]) -> None:
    if not isinstance(caption, str):
        raise ValueError("caption 应为文字")
    # 保留 caption 原文空格；纯空白视为没有文字。
    if caption.strip():
        out.append({"kind": "composition", "text": caption, "vertex": "", "bbox": None, "links": []})


def normalize(record: dict) -> list[dict]:
    """把一条标注记录正规化为 Ann 列表。

    支持 record.annotations（原生 Ann 数组）、record.graph（真实 GBC vertices）、
    record.caption（整图文字）。
    """
    if not isinstance(record, dict):
        raise ValueError("标注数据格式不正确：应为 JSON 对象")
    out: list[dict] = []
    annotations = record.get("annotations")
    if annotations is not None:
        if not isinstance(annotations, list):
            raise ValueError("annotations 应为标注列表")
        for index, item in enumerate(annotations, 1):
            out.append(_norm_ann(item, f"annotations 第 {index} 条"))
    graph = record.get("graph")
    if graph is not None:
        _gbc_annotations(graph, out)
    caption = record.get("caption")
    if caption is not None:
        _caption_annotations(caption, out)
    return out


# ---------------------------------------------------------------------------
# 导入解析
# ---------------------------------------------------------------------------


def _clean_name(raw: str) -> str:
    name = raw.replace("\\", "/").split("/")[-1].strip()
    if not name or name in {".", ".."}:
        raise ValueError(f"文件名无效：{raw}")
    return name


def _meta(value, where: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    raise ValueError(f"{where}应为文字或整数")


def _decode_image(name: str, data: bytes) -> tuple[int, int, bytes]:
    if not data:
        raise ValueError(f"图片内容为空：{name}")
    try:
        if len(data) > 10 * 1024**2:
            raise ValueError('单张图片请控制在 10 MiB 内')
        with Image.open(io.BytesIO(data), formats=['PNG','JPEG','WEBP','BMP','GIF','TIFF']) as image:
            if image.width * image.height > 24_000_000 or getattr(image, 'is_animated',False):
                raise ValueError('仅支持不超过 2400 万像素的单帧图片')
            image.load()
            frame = ImageOps.exif_transpose(image)
            width, height = frame.size
            has_alpha = frame.mode in ("RGBA", "LA", "PA") or (
                frame.mode == "P" and "transparency" in frame.info
            )
            target = frame.convert("RGBA" if has_alpha else "RGB")
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
    ) as exc:
        raise ValueError(f"图片无法解码：{name}（{exc}）") from exc
    if width <= 0 or height <= 0:
        raise ValueError(f"图片尺寸无效：{name}")
    buffer = io.BytesIO()
    try:
        target.thumbnail((1280,1280),Image.Resampling.LANCZOS)
        target.info.clear()
        target.save(buffer, format="WEBP", quality=WEBP_QUALITY, method=4)
    except Exception as exc:  # Pillow 内部编码错误，转成用户可见信息
        raise ValueError(f"图片无法转换为 WebP：{name}（{exc}）") from exc
    preview = buffer.getvalue()
    if not preview:
        raise ValueError(f"图片无法转换为 WebP：{name}（生成内容为空）")
    return width, height, preview


def _parse_records(name: str, data: bytes) -> list[tuple[int, dict]]:
    """解析 .json/.jsonl 文本为 (行号或序号, 记录对象) 列表。"""
    if len(data) > 2 * 1024**2:
        raise ValueError('单份标注或清单请控制在 2 MiB 内')
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"旁注文件不是有效的 UTF-8 文本：{name}") from exc
    records: list[tuple[int, dict]] = []
    if name.lower().endswith(".jsonl"):
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    f"旁注文件 JSON 解析失败：{name} 第 {lineno} 行：{exc.msg}"
                ) from exc
            if not isinstance(obj, dict):
                raise ValueError(f"旁注文件第 {lineno} 行格式不正确：应为 JSON 对象：{name}")
            records.append((lineno, obj))
        if not records:
            raise ValueError(f"旁注文件没有可用的记录：{name}")
        return records
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"旁注文件 JSON 解析失败：{name}：{exc.msg}") from exc
    if isinstance(obj, dict):
        return [(0, obj)]
    if isinstance(obj, list):
        if not obj:
            raise ValueError(f"旁注文件没有可用的记录：{name}")
        for index, item in enumerate(obj, 1):
            if not isinstance(item, dict):
                raise ValueError(f"旁注文件第 {index} 项格式不正确：应为 JSON 对象：{name}")
            records.append((index, item))
        return records
    raise ValueError(f"旁注文件格式不正确：应为 JSON 对象或数组：{name}")


def _raw_value(manifest_record, sidecar_records: list[dict]):
    sidecar_raw = None
    if len(sidecar_records) == 1:
        sidecar_raw = sidecar_records[0]
    elif sidecar_records:
        sidecar_raw = {"records": list(sidecar_records)}
    if manifest_record is None:
        return sidecar_raw
    if sidecar_raw is None:
        return manifest_record
    return {"manifest": manifest_record, "sidecar": sidecar_raw}


def parse_files(files: list[tuple[str, bytes]]) -> list[dict]:
    """解析导入文件：1-20 张图片 + 可选的同词干 .json/.jsonl 旁注或 manifest.jsonl。"""
    if not isinstance(files, (list, tuple)) or not files:
        raise ValueError("请选择至少 1 张图片")
    images: list[tuple[str, bytes]] = []
    sidecars: list[tuple[str, bytes]] = []
    manifests: list[tuple[str, bytes]] = []
    seen_names: set[str] = set()
    for index, entry in enumerate(files, 1):
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError(f"第 {index} 个文件项格式不正确：应为 (文件名, 内容)")
        raw_name, data = entry
        if not isinstance(raw_name, str) or not isinstance(data, (bytes, bytearray)):
            raise ValueError(f"第 {index} 个文件项格式不正确：文件名应为文字、内容应为字节")
        name = _clean_name(raw_name)
        if name.casefold() in seen_names:
            raise ValueError(f"文件名重复：{name}")
        seen_names.add(name.casefold())
        payload = bytes(data)
        lower = name.lower()
        if lower == MANIFEST_NAME:
            manifests.append((name, payload))
            continue
        ext = os.path.splitext(lower)[1]
        if ext in IMAGE_EXTS:
            images.append((name, payload))
        elif ext in SIDECAR_EXTS:
            sidecars.append((name, payload))
        else:
            raise ValueError(f"不支持的文件类型：{name}（仅支持图片与 .json/.jsonl 旁注）")
    if not images:
        raise ValueError(f"需要 1-{MAX_IMAGES} 张图片，但未找到任何图片文件")
    if len(images) > MAX_IMAGES:
        raise ValueError(f"一次最多导入 {MAX_IMAGES} 张图片，当前 {len(images)} 张")

    decoded: list[dict] = []
    for name, payload in images:
        width, height, preview = _decode_image(name, payload)
        decoded.append(
            {
                "name": name,
                "sha": hashlib.sha256(payload).hexdigest(),
                "width": width,
                "height": height,
                "preview": preview,
            }
        )

    by_name: dict[str, int] = {item["name"].lower(): i for i, item in enumerate(decoded)}
    by_stem: dict[str, list[int]] = {}
    for i, item in enumerate(decoded):
        by_stem.setdefault(os.path.splitext(item["name"].lower())[0], []).append(i)

    def locate(base: str, label: str, source: str, missing: str) -> int:
        key = base.lower()
        if key in by_name:
            return by_name[key]
        hits = by_stem.get(key, [])
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            names = "、".join(decoded[i]["name"] for i in hits)
            raise ValueError(f"{label} {source} 对应多个同名图片：{names}")
        raise ValueError(missing)

    annotations: list[list[dict]] = [[] for _ in decoded]
    post_ids = [""] * len(decoded)
    author_ids = [""] * len(decoded)
    manifest_records: list[dict | None] = [None] * len(decoded)
    sidecar_records: list[list[dict]] = [[] for _ in decoded]

    for manifest_name, payload in manifests:
        seen_files: set[str] = set()
        for lineno, record in _parse_records(manifest_name, payload):
            where = f"清单第 {lineno} 行" if lineno else "清单记录"
            raw_file = record.get("file")
            if not isinstance(raw_file, str) or not raw_file.strip():
                raise ValueError(f"{where}缺少 file 文件名：{manifest_name}")
            try:
                fname = _clean_name(raw_file)
            except ValueError as exc:
                raise ValueError(f"{where}的 file 文件名无效：{raw_file}") from exc
            if fname.lower() in seen_files:
                raise ValueError(f"清单重复引用同一文件：{fname}")
            seen_files.add(fname.lower())
            index = locate(fname, "清单", f"{manifest_name} {where} 中的 {fname}",
                           f"清单引用的文件不存在：{fname}")
            if manifest_records[index] is not None:
                raise ValueError(f"清单重复引用同一文件：{fname}")
            manifest_records[index] = record
            post_ids[index] = _meta(record.get("post_id"), f"{where}的 post_id")
            author_ids[index] = _meta(record.get("author_id"), f"{where}的 author_id")
            annotations[index].extend(normalize(record))

    for sidecar_name, payload in sidecars:
        records = _parse_records(sidecar_name, payload)
        ext = os.path.splitext(sidecar_name)[1]
        base = sidecar_name[: -len(ext)]
        index = locate(base, "旁注文件", sidecar_name, f"旁注文件找不到对应图片：{sidecar_name}")
        for _, record in records:
            annotations[index].extend(normalize(record))
            sidecar_records[index].append(record)
            if not post_ids[index]:
                post_ids[index] = _meta(record.get("post_id"), f"旁注 {sidecar_name} 的 post_id")
            if not author_ids[index]:
                author_ids[index] = _meta(record.get("author_id"), f"旁注 {sidecar_name} 的 author_id")

    results: list[dict] = []
    for index, item in enumerate(decoded):
        results.append(
            {
                "name": item["name"],
                "sha": item["sha"],
                "width": item["width"],
                "height": item["height"],
                "preview": item["preview"],
                "post_id": post_ids[index],
                "author_id": author_ids[index],
                "annotations": annotations[index],
                "raw": _raw_value(manifest_records[index], sidecar_records[index]),
            }
        )
    return results
