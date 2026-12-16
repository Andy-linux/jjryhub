"""从任务快照重新计算两个独立出口，不回写原标注。"""

from collections import Counter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Lane(BaseModel):
    model_config = ConfigDict(title="出口规则", strict=True, extra="forbid", validate_assignment=True)

    kind: Literal["entity", "image"] = "entity"
    exclude: str = ""
    query: str = ""
    exact: bool = False
    take: int = Field(default=0, ge=0)
    group: Literal["post_id", "author_id", ""] = ""
    per_group: int = Field(default=1, ge=1)
    per_image: int = Field(default=0, ge=0)
    dedupe: bool = False
    sort: Literal["input", "name"] = "input"


class Config(BaseModel):
    model_config = ConfigDict(title="选材配置", strict=True, extra="forbid", validate_assignment=True)

    selection: list[str] | None = None
    A: Lane = Lane(exclude="水印")
    B: Lane = Lane(kind="image")
    edits: dict[str, dict[Literal["A", "B"], str]] = Field(default_factory=dict)

    @field_validator("A", "B", mode="before")
    @classmethod
    def lane_defaults(cls, value, info):
        if isinstance(value, dict):
            defaults = cls.model_fields[info.field_name].default
            return defaults.model_dump() | value
        return value


_KIND = {"entity": "实体标签", "image": "整图描述"}
_GROUP = {"post_id": "帖子", "author_id": "作者"}


def _matches(text: str, lane: Lane) -> bool:
    # 查询完整原文，不能以清洗后的标签或人工文本命中。
    return text == lane.query if lane.exact else lane.query in text


def _candidate(item: dict, lane: Lane, edit: str | None) -> tuple[str, str, str]:
    if item.get('state') in ('unknown','running'):
        return 'review', '视觉请求待核实', ''
    annotations = [a for a in item["annotations"] if a["text"].strip()]
    if lane.query:
        if not annotations:
            return "missing", "暂无标注，无法筛选", ""
        if not any(_matches(a["text"], lane) for a in annotations):
            return "excluded", "已有标注未命中筛选条件", ""
    if edit is not None:
        return "ready", "人工修改", edit

    kind = _KIND[lane.kind]
    texts = [a["text"] for a in annotations if a["kind"] == lane.kind]
    tags = lane.kind == "entity"
    if tags:
        tags_raw = (tag for text in texts for tag in text.replace("，", ",").split(","))
        texts = [tag.strip() for tag in tags_raw if tag.strip()]
    if not texts:
        return "missing", f"缺少{kind}标注", ""

    reasons = [kind]
    if lane.exclude:
        kept = [text for text in texts if lane.exclude not in text]
        if not kept:
            return "excluded", f"{kind}均含排除词", ""
        if len(kept) < len(texts):
            reasons.append(f"排除含「{lane.exclude}」的内容")
        texts = kept
    if tags:
        unique = list(dict.fromkeys(texts))
        if len(unique) < len(texts):
            reasons.append("合并重复标签")
        texts = unique
    if lane.per_image and len(texts) > lane.per_image:
        texts = texts[:lane.per_image]
        reasons.append(f"取前 {lane.per_image} 条")
    return "ready", "，".join(reasons), (", " if tags else "\n").join(texts)


def _steps(lane: Lane, total: int, edits: int) -> list[str]:
    steps = [f"范围 {total} 张", "按文件名排序" if lane.sort == "name" else "按输入顺序"]
    if lane.query:
        mode = "精确匹配" if lane.exact else "包含"
        steps.append(f"任一标注原文{mode}「{lane.query}」")
    steps.append("实体标签按逗号拆分去重" if lane.kind == "entity" else "整图描述保留原句")
    if lane.exclude:
        steps.append(f"排除含「{lane.exclude}」的条目")
    if lane.per_image:
        steps.append(f"每图最多 {lane.per_image} 条")
    if edits:
        steps.append(f"人工替换 {edits} 张")
    if lane.dedupe:
        steps.append("相同原图只取一次")
    if lane.group:
        steps.append(f"每个{_GROUP[lane.group]}最多 {lane.per_group} 张")
    if lane.take:
        steps.append(f"目标 {lane.take} 张")
    return steps


def _run_lane(items: list[dict], lane: Lane, edits: dict[str, str]) -> dict:
    ordered = items
    if lane.sort == "name":
        ordered = sorted(items, key=lambda item: item["name"].casefold())
    rows = {}
    ready = edited = 0
    groups = Counter()
    seen = set()
    for item in ordered:
        slot = item["id"]
        status, reason, text = _candidate(item, lane, edits.get(slot))
        group = item[lane.group] if lane.group else ""
        rank = None
        if status == "ready":
            if lane.group and not group.strip():
                status, reason = "review", f"缺少{_GROUP[lane.group]}编号，无法分组"
            elif lane.dedupe and item["sha"] in seen:
                status, reason = "excluded", "相同原图已入选"
            elif lane.group and groups[group] >= lane.per_group:
                status, reason = "excluded", f"同一{_GROUP[lane.group]}名额已满"
            elif lane.take and ready >= lane.take:
                status, reason = "excluded", "已达到目标张数"
            else:
                # 只有实际入选才占用原图和组名额。
                seen.add(item["sha"])
                groups[group] += 1
                ready += 1
                rank = ready
                edited += slot in edits
        rows[slot] = dict(id=slot, status=status, reason=reason, text=text if rank else "", rank=rank)

    return dict(total=len(items), ready=ready, shortage=max(0, lane.take - ready),
                rows=[rows[item["id"]] for item in items], steps=_steps(lane, len(items), edited))


def run(items: list[dict], config: Config) -> dict:
    """范围按输入顺序展示，每个出口的 rank 表示实际入选顺序。"""
    ids = {item["id"] for item in items}
    if len(ids) != len(items) or "" in ids:
        raise ValueError("图片编号不能为空或重复")
    selected = ids if config.selection is None else set(config.selection)
    if config.selection is not None and len(selected) != len(config.selection):
        raise ValueError("选材范围含重复编号")
    if selected - ids or config.edits.keys() - ids:
        raise ValueError("选材范围或人工修改中有不属于本任务的图片")
    if any(not text.strip() for edit in config.edits.values() for text in edit.values()):
        raise ValueError("人工文本不能为空，请删除修改以恢复自动结果")
    scope = [item for item in items if item["id"] in selected]
    results = {}
    for name, lane in (("A", config.A), ("B", config.B)):
        edits = {slot: edit[name] for slot, edit in config.edits.items() if name in edit}
        results[name] = _run_lane(scope, lane, edits)
    return results
