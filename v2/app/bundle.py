"""冻结打包与原件核对（纯函数）：只交付本出口 ready 最终文本，不含原标注/另一出口/源名/原图 SHA/排除词。"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

BUNDLE_FORMAT = "jjry-hub/bundle/1"
_LABELS = {"entity": "tags", "image": "caption"}


def _sha(data: bytes) -> str: return hashlib.sha256(data).hexdigest()


def _json(obj: object) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _basename(name: str) -> str:
    return name.replace("\\", "/").rstrip("/").split("/")[-1]


def _lane_meta(task: dict, lane: str) -> tuple[str, str]:
    config = task.get("config")
    cfg = config.get(lane) if isinstance(config, dict) else None
    cfg = cfg if isinstance(cfg, dict) else {}
    label = _LABELS.get(cfg.get("kind"))
    if not label:
        raise ValueError("出口配置缺少有效的 kind（entity 或 image）")
    exclude = cfg.get("exclude")
    return label, exclude if isinstance(exclude, str) else ""


def _rows(task: dict, lane: str):
    if lane not in ("A", "B"):
        raise ValueError("lane 必须是 'A' 或 'B'")
    result = task.get("results", {}).get(lane) if isinstance(task, dict) else None
    items = task.get("items") if isinstance(task, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list) or not isinstance(items, list):
        raise ValueError(f"任务缺少 {lane} 出口结果或条目")
    by_id = {i["id"]: i for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)}
    ready = []
    for pos, row in enumerate(result["rows"]):
        if not isinstance(row, dict) or row.get("status") != "ready":
            continue
        item = by_id.get(row.get("id"))
        if item is None:
            raise ValueError(f"选中行引用的条目不存在：{row.get('id')}")
        rank = row.get("rank")
        ready.append(((rank if isinstance(rank, int) and not isinstance(rank, bool) else 10**9, pos), row, item))
    ready.sort(key=lambda entry: entry[0])
    return result, ready


def build_bundle(task: dict, lane: str, previews: dict[str, bytes], include_media: bool) -> bytes:
    if not isinstance(include_media, bool) or not isinstance(previews, dict):
        raise ValueError("include_media 必须是布尔值且 previews 必须是字典")
    result, ready = _rows(task, lane)
    if not ready:
        raise ValueError("当前出口没有 ready 的选中项，无法冻结")
    label, exclude = _lane_meta(task, lane)
    planner = str(task.get("planner") or "manual").strip() or "manual"
    edits = task["config"].get("edits") if isinstance(task.get("config"), dict) else None
    edits = edits if isinstance(edits, dict) else {}
    items, annotations, files = [], [], []
    # Files retain selection positions (including gaps), manifest order follows rank.
    for (_, pos), row, item in ready:
        item_id, index = row["id"], f"{pos+1:04d}"
        text = row.get("text", "")
        text_file, payload = f"items/{index}.txt", text.encode("utf-8")
        media = media_sha = None
        if include_media:
            preview = previews.get(item_id)
            if not isinstance(preview, (bytes, bytearray)) or not preview:
                raise ValueError(f"包含媒体时缺少选中项 {item_id} 的预览图")
            preview = bytes(preview)
            media, media_sha = f"items/{index}.webp", _sha(preview)
        state = item.get("state")
        items.append({
            "index": index, "file": text_file, "text_sha256": _sha(payload),
            "media": media, "media_sha256": media_sha,
            "observation": state if isinstance(state, str) else "",
            "edited": isinstance(edits.get(item_id), dict) and lane in edits[item_id],
        })
        annotations.append({"index": index, "file": text_file, "text": text})
        files.append((text_file, payload))
        if media:
            files.append((media, preview))
    gaps, counts = [], {"missing": 0, "excluded": 0, "review": 0, "other": 0}
    for pos, row in enumerate(result["rows"], 1):
        status = row.get("status")
        if status == "ready":
            continue
        reason = row.get("reason", "")
        reason = reason.replace(exclude, "…") if exclude and isinstance(reason, str) else reason
        gaps.append({"row": pos, "status": status if isinstance(status, str) else "",
                     "reason": reason if isinstance(reason, str) else ""})
        counts[status if status in ("missing", "excluded", "review") else "other"] += 1
    total, shortage, rev = result.get("total"), result.get("shortage"), task.get("rev")
    valid_int = lambda v: isinstance(v, int) and not isinstance(v, bool)
    manifest = {
        "format": BUNDLE_FORMAT, "lane": lane, "label": label, "planner": planner,
        "rev": rev if valid_int(rev) else 0, "media": include_media,
        "ready": len(items), "total": total if valid_int(total) and total >= 0 else len(result["rows"]),
        "shortage": shortage if valid_int(shortage) and shortage >= 0 else 0,
        "items": items, "gaps": gaps, "gap_counts": counts,
    }
    entries = [("manifest.json", _json(manifest)),
               ("annotations.jsonl", b"".join(_json(entry) for entry in annotations))]
    entries.extend(files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            zf.writestr(info, data)
    return buf.getvalue()


def verify_originals(task: dict, lane: str, files: list[tuple[str, bytes]]) -> bytes:
    if not isinstance(files, (list, tuple)):
        raise ValueError("原件列表无效")
    _, ready = _rows(task, lane)
    if not ready:
        raise ValueError("当前出口没有 ready 的选中项，无法核对原件")
    label, _ = _lane_meta(task, lane)
    available = set()
    for entry in files:
        ok = isinstance(entry, (tuple, list)) and len(entry) == 2
        fname, data = entry if ok else ("", None)
        if not ok or not isinstance(fname, str) or not isinstance(data, (bytes, bytearray)):
            raise ValueError("原件列表项必须是 (文件名, 字节) 对")
        available.add((_basename(fname), _sha(bytes(data))))
    lines, unmatched = [], []
    for _, row, item in ready:
        sha, name = item.get("sha"), item.get("name")
        base = _basename(name) if isinstance(name, str) else ""
        if not isinstance(sha, str) or not base:
            raise ValueError(f"选中项 {row['id']} 缺少原件名称或 SHA-256")
        key = (base, sha.lower())
        if key not in available:
            unmatched.append(base)
            continue
        lines.append({"image": base, "sha256": key[1], "text": row.get("text", ""), "format": label})
    if unmatched:
        shown = "、".join(unmatched[:3]) + (" 等" if len(unmatched) > 3 else "")
        raise ValueError(f"有 {len(unmatched)} 个选中项未匹配到原件（文件名与 SHA-256 需一致）：{shown}")
    return "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines).encode("utf-8")
