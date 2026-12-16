import hashlib
import io
import json
import zipfile

import pytest
from PIL import Image

from app.bundle import build_bundle, verify_originals

PNG_1 = b"\x89PNG\r\n\x1a\n" + b"first-png-payload"
PNG_2 = b"\x89PNG\r\n\x1a\n" + b"second-png-payload"
JPEG_2 = b"\xff\xd8\xff\xe0" + b"jpeg-payload"
PREVIEW_1 = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"preview-i1"
PREVIEW_2 = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"preview-i2"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sample_task() -> dict:
    return {
        "id": "task-1",
        "name": "我的任务名称",
        "rev": 7,
        "items": [
            {
                "id": "i1",
                "name": "私密目录/第一张.png",
                "sha": sha(PNG_1),
                "post_id": "post-777",
                "author_id": "author-hidden",
                "state": "gbc",
                "annotations": [
                    {
                        "kind": "entity",
                        "text": "原始标注句子",
                        "vertex": "水印原句",
                        "bbox": [0, 0, 4, 4],
                        "links": [{"target": "水印原句", "text": "水印原句"}],
                        "secret": "不应出现",
                    }
                ],
                "raw": {"secret": "raw-private"},
            },
            {
                "id": "i2",
                "name": "第二张.jpg",
                "sha": sha(JPEG_2),
                "post_id": "post-888",
                "author_id": "author-hidden",
                "state": "imported",
                "annotations": [],
                "raw": None,
            },
            {
                "id": "i3",
                "name": "水印图.webp",
                "sha": sha(b"webp-3"),
                "state": "gbc",
                "annotations": [{"kind": "entity", "text": "含排除词水印的原句", "vertex": "", "bbox": None, "links": []}],
            },
            {
                "id": "i4",
                "name": "第四张.png",
                "sha": sha(PNG_2),
                "state": "imported",
                "annotations": [{"kind": "entity", "text": "未交付原标", "vertex": "", "bbox": None, "links": []}],
            },
        ],
        "config": {
            "selection": None,
            "A": {"kind": "entity", "exclude": "水印", "query": "", "exact": False},
            "B": {"kind": "image", "exclude": "", "query": "", "exact": False},
            "edits": {"i1": {"A": "最终标签甲（改）"}, "i2": {"B": "狗"}},
        },
        "planner": "manual",
        "results": {
            "A": {
                "total": 4,
                "ready": 2,
                "shortage": 0,
                "rows": [
                    {"id": "i1", "status": "ready", "reason": "", "text": "最终标签甲", "rank": 2},
                    {"id": "i2", "status": "ready", "reason": "", "text": "最终标签乙", "rank": 1},
                    {"id": "i3", "status": "excluded", "reason": "entity均含排除词「水印」", "text": "", "rank": None},
                    {"id": "i4", "status": "missing", "reason": "缺少分组", "text": "", "rank": None},
                ],
                "steps": ["步骤"],
            },
            "B": {
                "total": 2,
                "ready": 1,
                "shortage": 0,
                "rows": [
                    {"id": "i1", "status": "ready", "reason": "", "text": "B出口最终文本", "rank": 1},
                    {"id": "i2", "status": "excluded", "reason": "种类不符", "text": "", "rank": None},
                ],
                "steps": [],
            },
        },
    }


def previews_for_task() -> dict[str, bytes]:
    return {"i1": PREVIEW_1, "i2": PREVIEW_2}


def read_zip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def test_build_bundle_layout_manifest_and_order():
    task = sample_task()
    data = build_bundle(task, "A", previews_for_task(), True)
    files = read_zip(data)
    assert list(files) == [
        "manifest.json",
        "annotations.jsonl",
        "items/0002.txt",
        "items/0002.webp",
        "items/0001.txt",
        "items/0001.webp",
    ]
    # rank 顺序：i2(rank 1) -> 0002，i1(rank 2) -> 0001
    assert files["items/0002.txt"].decode("utf-8") == "最终标签乙"
    assert files["items/0001.txt"].decode("utf-8") == "最终标签甲"
    assert files["items/0002.webp"] == PREVIEW_2
    assert files["items/0001.webp"] == PREVIEW_1

    manifest = json.loads(files["manifest.json"])
    assert manifest["format"] == "jjry-hub/bundle/1"
    assert manifest["lane"] == "A"
    assert manifest["label"] == "tags"
    assert manifest["rev"] == 7
    assert manifest["planner"] == "manual"
    assert manifest["media"] is True
    assert manifest["ready"] == 2
    assert manifest["total"] == 4
    assert manifest["shortage"] == 0
    first, second = manifest["items"]
    assert first == {
        "index": "0002",
        "file": "items/0002.txt",
        "text_sha256": sha("最终标签乙".encode("utf-8")),
        "media": "items/0002.webp",
        "media_sha256": sha(PREVIEW_2),
        "observation": "imported",
        "edited": False,
    }
    assert second["index"] == "0001"
    assert second["text_sha256"] == sha("最终标签甲".encode("utf-8"))
    assert second["media_sha256"] == sha(PREVIEW_1)
    assert second["observation"] == "gbc"
    assert second["edited"] is True
    assert manifest["gaps"] == [
        {"row": 3, "status": "excluded", "reason": "entity均含排除词「…」"},
        {"row": 4, "status": "missing", "reason": "缺少分组"},
    ]
    assert manifest["gap_counts"] == {"missing": 1, "excluded": 1, "review": 0, "other": 0}


def test_annotations_jsonl_only_has_lane_final_text():
    files = read_zip(build_bundle(sample_task(), "A", previews_for_task(), True))
    lines = files["annotations.jsonl"].decode("utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {"index": "0002", "file": "items/0002.txt", "text": "最终标签乙"},
        {"index": "0001", "file": "items/0001.txt", "text": "最终标签甲"},
    ]


def test_bundle_lane_a_has_no_original_annotations_or_exclude_word_or_other_lane():
    files = read_zip(build_bundle(sample_task(), "A", previews_for_task(), True))
    blob = b"".join(files.values()) + "\n".join(files).encode("utf-8")
    for forbidden in [
        "原始标注句子".encode("utf-8"),
        "未交付原标".encode("utf-8"),
        "水印".encode("utf-8"),
        "含排除词水印的原句".encode("utf-8"),
        "私密目录".encode("utf-8"),
        "第一张.png".encode("utf-8"),
        "第二张.jpg".encode("utf-8"),
        "水印图.webp".encode("utf-8"),
        "post-777".encode("utf-8"),
        "author-hidden".encode("utf-8"),
        "raw-private".encode("utf-8"),
        "不应出现".encode("utf-8"),
        "我的任务名称".encode("utf-8"),
        "task-1".encode("utf-8"),
        "B出口最终文本".encode("utf-8"),
        sha(PNG_1).encode("utf-8"),
        sha(JPEG_2).encode("utf-8"),
    ]:
        assert forbidden not in blob


def test_bundle_lane_b_caption_and_no_lane_a_leak():
    files = read_zip(build_bundle(sample_task(), "B", previews_for_task(), True))
    assert files["items/0001.txt"].decode("utf-8") == "B出口最终文本"
    manifest = json.loads(files["manifest.json"])
    assert manifest["label"] == "caption"
    assert manifest["lane"] == "B"
    assert manifest["ready"] == 1 and manifest["total"] == 2
    assert manifest["items"][0]["edited"] is False  # edits 只有 A 出口，B 不算改过
    assert manifest["items"][0]["observation"] == "gbc"
    assert manifest["gaps"] == [{"row": 2, "status": "excluded", "reason": "种类不符"}]
    blob = b"".join(files.values())
    assert "最终标签甲".encode("utf-8") not in blob
    assert "最终标签乙".encode("utf-8") not in blob
    assert "原始标注句子".encode("utf-8") not in blob


def test_build_bundle_without_media():
    task = sample_task()
    files = read_zip(build_bundle(task, "A", {}, False))
    assert list(files) == ["manifest.json", "annotations.jsonl", "items/0002.txt", "items/0001.txt"]
    manifest = json.loads(files["manifest.json"])
    assert manifest["media"] is False
    assert manifest["items"][0]["media"] is None
    assert manifest["items"][0]["media_sha256"] is None


def test_build_bundle_planner_passthrough():
    task = sample_task()
    task["planner"] = "rules"
    manifest = json.loads(read_zip(build_bundle(task, "A", previews_for_task(), True))["manifest.json"])
    assert manifest["planner"] == "rules"


def test_build_bundle_is_deterministic_and_order_independent():
    task = sample_task()
    first = build_bundle(task, "A", previews_for_task(), True)
    assert first == build_bundle(task, "A", {"i2": PREVIEW_2, "i1": PREVIEW_1}, True)
    task2 = sample_task()
    task2["items"] = list(reversed(task2["items"]))
    assert first == build_bundle(task2, "A", previews_for_task(), True)


def test_build_bundle_missing_rank_sorts_last():
    task = sample_task()
    task["results"]["A"]["rows"][0]["rank"] = None
    files = read_zip(build_bundle(task, "A", previews_for_task(), True))
    assert files["items/0002.txt"].decode("utf-8") == "最终标签乙"
    assert files["items/0001.txt"].decode("utf-8") == "最终标签甲"


def test_build_bundle_errors():
    task = sample_task()
    with pytest.raises(ValueError, match="lane"):
        build_bundle(task, "C", {}, False)
    with pytest.raises(ValueError, match="没有 ready"):
        build_bundle({
            "items": task["items"], "config": task["config"], "planner": "manual",
            "results": {"A": {"total": 0, "ready": 0, "shortage": 0, "rows": []}},
        }, "A", {}, False)
    with pytest.raises(ValueError, match="缺少 B 出口"):
        build_bundle({"items": task["items"], "results": {"A": task["results"]["A"]}}, "B", {}, False)
    with pytest.raises(ValueError, match="include_media"):
        build_bundle(task, "A", previews_for_task(), "yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="previews"):
        build_bundle(task, "A", [], True)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="预览图"):
        build_bundle(task, "A", {"i1": PREVIEW_1}, True)
    with pytest.raises(ValueError, match="条目不存在"):
        broken = sample_task()
        broken["results"]["A"]["rows"][0]["id"] = "ghost"
        build_bundle(broken, "A", previews_for_task(), False)
    with pytest.raises(ValueError, match="kind"):
        broken = sample_task()
        broken["config"]["A"] = {}
        build_bundle(broken, "A", previews_for_task(), False)


def test_verify_originals_a_tags_and_basename_sha_match():
    task = sample_task()
    files = [
        ("C:\\tmp\\第一张.png", PNG_1),
        ("/home/user/第二张.jpg", JPEG_2),
        ("额外未选中.png", PNG_2),
    ]
    out = verify_originals(task, "A", files)
    lines = out.decode("utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [
        {"image": "第二张.jpg", "sha256": sha(JPEG_2), "text": "最终标签乙", "format": "tags"},
        {"image": "第一张.png", "sha256": sha(PNG_1), "text": "最终标签甲", "format": "tags"},
    ]
    assert out.endswith(b"\n")


def test_train_jsonl_alone_resolves_originals_in_rank_order(tmp_path):
    task = sample_task()
    files = []
    for item, size in zip(task['items'][:2], [(37, 21), (18, 32)], strict=True):
        path = tmp_path / item['name'].split('/')[-1]
        Image.new('RGB', size).save(path)
        original = path.read_bytes()
        item['sha'] = sha(original)
        files.append((path.name, original))
    train = tmp_path / 'train.jsonl'
    train.write_bytes(verify_originals(task, 'A', files))

    # 消费者只读交付文件和同目录原图，不能按上传顺序配对或依赖预览图。
    samples = []
    with train.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            source = train.parent / row['image']
            assert sha(source.read_bytes()) == row['sha256']
            with Image.open(source) as image:
                image.load()
                samples.append((image.format, image.size, row['format'], row['text']))
    assert samples == [('JPEG', (18, 32), 'tags', '最终标签乙'), ('PNG', (37, 21), 'tags', '最终标签甲')]


def test_verify_originals_b_caption():
    out = verify_originals(sample_task(), "B", [("第一张.png", PNG_1)])
    assert [json.loads(line) for line in out.decode("utf-8").splitlines()] == [
        {"image": "第一张.png", "sha256": sha(PNG_1), "text": "B出口最终文本", "format": "caption"},
    ]


def test_verify_originals_reuses_original_for_duplicate_selected_rows():
    task = sample_task()
    task["items"] = [
        {"id": "d1", "name": "重复.png", "sha": sha(PNG_1), "state": "imported", "annotations": []},
        {"id": "d2", "name": "重复.png", "sha": sha(PNG_1), "state": "imported", "annotations": []},
    ]
    task["results"]["A"] = {
        "total": 2, "ready": 2, "shortage": 0,
        "rows": [
            {"id": "d1", "status": "ready", "reason": "", "text": "第一份", "rank": 1},
            {"id": "d2", "status": "ready", "reason": "", "text": "第二份", "rank": 2},
        ],
        "steps": [],
    }
    out = verify_originals(task, "A", [("重复.png", PNG_1)])
    lines = [json.loads(line) for line in out.decode("utf-8").splitlines()]
    assert [line["text"] for line in lines] == ["第一份", "第二份"]
    assert all(line["format"] == "tags" and line["image"] == "重复.png" for line in lines)


def test_verify_originals_errors():
    task = sample_task()
    with pytest.raises(ValueError, match="未匹配到原件"):
        verify_originals(task, "A", [("改名.png", PNG_1), ("第二张.jpg", JPEG_2)])
    with pytest.raises(ValueError, match="未匹配到原件"):
        verify_originals(task, "A", [("第一张.png", PNG_1), ("第二张.jpg", PNG_1)])
    with pytest.raises(ValueError, match="未匹配到原件"):
        verify_originals(task, "A", [])
    with pytest.raises(ValueError, match="对"):
        verify_originals(task, "A", [("第一张.png", "文本")])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="lane"):
        verify_originals(task, "Z", [("第一张.png", PNG_1)])
    with pytest.raises(ValueError, match="没有 ready"):
        verify_originals({
            "items": task["items"], "config": task["config"], "planner": "manual",
            "results": {"A": {"total": 0, "ready": 0, "shortage": 0, "rows": []}},
        }, "A", [("第一张.png", PNG_1)])
    with pytest.raises(ValueError, match="原件名称或 SHA-256"):
        broken = sample_task()
        broken["items"][0]["name"] = ""
        verify_originals(broken, "A", [("第一张.png", PNG_1), ("第二张.jpg", JPEG_2)])
