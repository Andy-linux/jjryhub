import hashlib
import io
import json

import pytest
from PIL import Image

from app.ingest import normalize, parse_files


def png_bytes(size=(8, 6), color=(255, 0, 0), mode="RGB"):
    buf = io.BytesIO()
    img = Image.new(mode, size, color)
    img.save(buf, format="PNG")
    return buf.getvalue()


def jpeg_bytes(size=(10, 5)):
    buf = io.BytesIO()
    Image.new("RGB", size, (0, 128, 255)).save(buf, format="JPEG")
    return buf.getvalue()


def json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


def gbc_graph():
    """与 tests/test_vision.py success 相同的真实 GBC 形状（根 vertex_id=''）。"""
    edge = {"source": "", "target": "cat", "text": "猫"}
    root = {
        "vertex_id": "",
        "label": "image",
        "descs": [{"text": "窗边的猫"}],
        "in_edges": [],
        "out_edges": [edge],
    }
    cat = {
        "vertex_id": "cat",
        "label": "entity",
        "descs": [{"text": "猫"}],
        "in_edges": [edge],
        "out_edges": [],
        "bbox": {"left": 0.1, "top": 0, "right": 1, "bottom": 0.5},
    }
    return {"img_path": None, "vertices": [root, cat]}


def test_single_png_decoded_to_webp():
    data = png_bytes(size=(8, 6))
    out = parse_files([("photo.png", data)])
    assert len(out) == 1
    rec = out[0]
    assert rec["name"] == "photo.png"
    assert rec["sha"] == hashlib.sha256(data).hexdigest()
    assert (rec["width"], rec["height"]) == (8, 6)
    assert rec["preview"][:4] == b"RIFF" and rec["preview"][8:12] == b"WEBP"
    with Image.open(io.BytesIO(rec["preview"])) as preview:
        assert preview.format == "WEBP"
        assert preview.size == (8, 6)
        preview.load()
        red, green, blue = preview.convert("RGB").getpixel((0, 0))
        assert red > 200 and green < 60 and blue < 60
    assert rec["post_id"] == ""
    assert rec["author_id"] == ""
    assert rec["annotations"] == []
    assert rec["raw"] is None


def test_jpeg_and_rgba_png_preserved():
    rgba = io.BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(rgba, format="PNG")
    out = parse_files([("a.jpg", jpeg_bytes(size=(10, 5))), ("b.png", rgba.getvalue())])
    assert (out[0]["width"], out[0]["height"]) == (10, 5)
    with Image.open(io.BytesIO(out[0]["preview"])) as preview:
        assert preview.format == "WEBP"
        assert preview.size == (10, 5)
    with Image.open(io.BytesIO(out[1]["preview"])) as preview:
        assert preview.format == "WEBP"
        assert preview.mode == "RGBA"


def test_duplicate_sha_and_order_preserved():
    data = png_bytes()
    out = parse_files([("b.png", data), ("a.png", data)])
    assert [r["name"] for r in out] == ["b.png", "a.png"]
    assert out[0]["sha"] == out[1]["sha"] == hashlib.sha256(data).hexdigest()


def test_name_stripped_to_basename():
    out = parse_files([("dir\\sub/photo.png", png_bytes())])
    assert out[0]["name"] == "photo.png"


def test_normalize_real_gbc():
    anns = normalize({"graph": gbc_graph()})
    assert {a["kind"] for a in anns} == {"image", "entity"}
    assert anns == [
        {
            "kind": "image",
            "text": "窗边的猫",
            "vertex": "",
            "bbox": None,
            "links": [{"target": "cat", "text": "猫"}],
        },
        {
            "kind": "entity",
            "text": "猫",
            "vertex": "cat",
            "bbox": [0.1, 0.0, 1.0, 0.5],
            "links": [],
        },
    ]


def test_normalize_real_gbc_multiple_descs_keep_whitespace():
    graph = {
        "vertices": [
            {
                "vertex_id": "",
                "label": "image",
                "descs": [{"text": "  第一句 "}, {"text": "第二句"}],
                "out_edges": [],
            }
        ]
    }
    anns = normalize({"graph": graph})
    assert [a["text"] for a in anns] == ["  第一句 ", "第二句"]
    assert all(a["vertex"] == "" and a["kind"] == "image" for a in anns)


def test_sidecar_caption_preserves_whitespace():
    out = parse_files(
        [
            ("a.png", png_bytes()),
            ("a.json", json_bytes({"caption": " 一只猫趴在垫子上 "})),
        ]
    )
    assert out[0]["annotations"] == [
        {"kind": "composition", "text": " 一只猫趴在垫子上 ", "vertex": "", "bbox": None, "links": []}
    ]
    assert out[0]["raw"] == {"caption": " 一只猫趴在垫子上 "}


def test_sidecar_gbc_graph():
    out = parse_files([("cat.png", png_bytes()), ("cat.json", json_bytes({"graph": gbc_graph()}))])
    anns = out[0]["annotations"]
    assert [a["kind"] for a in anns] == ["image", "entity"]
    assert anns[1]["bbox"] == [0.1, 0.0, 1.0, 0.5]
    assert out[0]["raw"] == {"graph": gbc_graph()}


def test_sidecar_native_annotations_array():
    record = {
        "annotations": [
            {
                "kind": "entity",
                "text": " 猫 ",
                "vertex": "cat",
                "bbox": [0.1, 0.2, 0.5, 0.6],
                "links": [{"target": "", "text": "整图"}],
            },
            {"kind": "relation", "text": "趴在", "vertex": "", "bbox": None, "links": []},
        ]
    }
    out = parse_files([("a.png", png_bytes()), ("a.json", json_bytes(record))])
    assert out[0]["annotations"] == record["annotations"]


def test_normalize_annotations_roundtrip():
    anns = normalize({"graph": gbc_graph()})
    assert normalize({"annotations": anns}) == anns


def test_sidecar_jsonl_accumulates_records():
    lines = "\n".join(
        [
            json.dumps({"caption": "第一行"}, ensure_ascii=False),
            "",
            json.dumps({"caption": "第二行"}, ensure_ascii=False),
        ]
    )
    out = parse_files([("a.png", png_bytes()), ("a.jsonl", lines.encode("utf-8"))])
    assert [a["text"] for a in out[0]["annotations"]] == ["第一行", "第二行"]
    assert out[0]["raw"] == {"records": [{"caption": "第一行"}, {"caption": "第二行"}]}


def test_sidecar_full_image_name_json():
    out = parse_files(
        [
            ("a.png", png_bytes()),
            ("a.png.json", json_bytes({"annotations": [{"kind": "image", "text": "整图"}]})),
        ]
    )
    assert out[0]["annotations"] == [
        {"kind": "image", "text": "整图", "vertex": "", "bbox": None, "links": []}
    ]
    assert out[0]["raw"] == {"annotations": [{"kind": "image", "text": "整图"}]}


def test_manifest_metadata_and_annotations():
    manifest = "\n".join(
        [
            json.dumps(
                {
                    "file": "a.png",
                    "post_id": 100,
                    "author_id": "u1",
                    "annotations": [
                        {"kind": "entity", "text": "猫", "vertex": "v1", "bbox": [0, 0, 1, 1]}
                    ],
                },
                ensure_ascii=False,
            ),
            json.dumps({"file": "sub/b.png", "caption": "第二张"}, ensure_ascii=False),
        ]
    )
    out = parse_files(
        [
            ("a.png", png_bytes()),
            ("b.png", png_bytes(color=(0, 0, 255))),
            ("manifest.jsonl", manifest.encode("utf-8")),
        ]
    )
    assert out[0]["post_id"] == "100"
    assert out[0]["author_id"] == "u1"
    assert out[0]["annotations"] == [
        {"kind": "entity", "text": "猫", "vertex": "v1", "bbox": [0.0, 0.0, 1.0, 1.0], "links": []}
    ]
    assert out[0]["raw"]["post_id"] == 100
    assert out[1]["post_id"] == "" and out[1]["author_id"] == ""
    assert out[1]["annotations"] == [
        {"kind": "composition", "text": "第二张", "vertex": "", "bbox": None, "links": []}
    ]


def test_manifest_and_sidecar_combine():
    manifest = json.dumps({"file": "a.png", "post_id": "p1"}).encode("utf-8") + b"\n"
    out = parse_files(
        [
            ("a.png", png_bytes()),
            ("manifest.jsonl", manifest),
            ("a.json", json_bytes({"caption": "旁注"})),
        ]
    )
    assert [a["text"] for a in out[0]["annotations"]] == ["旁注"]
    assert out[0]["post_id"] == "p1"
    assert out[0]["raw"] == {
        "manifest": {"file": "a.png", "post_id": "p1"},
        "sidecar": {"caption": "旁注"},
    }


def test_normalize_rejects_bad_records():
    with pytest.raises(ValueError, match="JSON 对象"):
        normalize([])
    with pytest.raises(ValueError, match="kind 不支持"):
        normalize({"annotations": [{"kind": "weird", "text": "x"}]})
    with pytest.raises(ValueError, match="缺少文字内容"):
        normalize({"annotations": [{"kind": "entity", "text": "   "}]})
    with pytest.raises(ValueError, match="bbox"):
        normalize({"annotations": [{"kind": "entity", "text": "x", "bbox": [0.1, 0.2]}]})
    with pytest.raises(ValueError, match="bbox"):
        normalize({"annotations": [{"kind": "entity", "text": "x", "bbox": [0, 0, 0, 0]}]})
    with pytest.raises(ValueError, match="bbox"):
        normalize({"annotations": [{"kind": "entity", "text": "x", "bbox": [0, 0, 2, 1]}]})
    with pytest.raises(ValueError, match="vertex_id"):
        normalize({"graph": {"vertices": [{"vertex_id": 1, "label": "entity"}]}})
    with pytest.raises(ValueError, match="descs"):
        normalize({"graph": {"vertices": [{"vertex_id": "", "label": "image", "descs": []}]}})
    with pytest.raises(ValueError, match="vertex_id 重复"):
        normalize({"graph": {"vertices": [{"vertex_id": "", "label": "image", "descs": [{"text": "a"}]}] * 2}})
    with pytest.raises(ValueError, match="kind 不支持"):
        normalize({"graph": {"vertices": [{"vertex_id": "", "label": "object", "descs": [{"text": "a"}]}]}})
    with pytest.raises(ValueError, match="out_edge"):
        # out_edges 条目需含文字 target 与 text
        normalize(
            {
                "graph": {
                    "vertices": [
                        {
                            "vertex_id": "",
                            "label": "image",
                            "descs": [{"text": "a"}],
                            "out_edges": [{"source": "", "target": 1}],
                        }
                    ]
                }
            }
        )
    with pytest.raises(ValueError, match="links"):
        normalize({"annotations": [{"kind": "entity", "text": "x", "links": [{"target": "v"}]}]})
    with pytest.raises(ValueError, match="caption"):
        normalize({"caption": 3})


def test_error_broken_image():
    with pytest.raises(ValueError, match="bad.png"):
        parse_files([("bad.png", b"not an image")])


def test_error_no_images():
    with pytest.raises(ValueError, match="至少 1 张图片"):
        parse_files([])


def test_error_too_many_images():
    files = [(f"{i}.png", png_bytes(size=(1, 1))) for i in range(21)]
    with pytest.raises(ValueError, match="20"):
        parse_files(files)


def test_error_duplicate_name():
    with pytest.raises(ValueError, match="文件名重复"):
        parse_files([("a.png", png_bytes()), ("a.png", png_bytes())])


def test_error_unsupported_extension():
    with pytest.raises(ValueError, match="不支持的文件类型"):
        parse_files([("a.png", png_bytes()), ("note.txt", b"hi")])


def test_error_orphan_sidecar():
    with pytest.raises(ValueError, match="找不到对应图片"):
        parse_files([("a.png", png_bytes()), ("orphan.json", json_bytes({"caption": "x"}))])


def test_error_ambiguous_sidecar():
    with pytest.raises(ValueError, match="多个同名图片"):
        parse_files(
            [
                ("a.png", png_bytes()),
                ("a.jpg", jpeg_bytes()),
                ("a.json", json_bytes({"caption": "x"})),
            ]
        )


def test_error_invalid_sidecar_json():
    with pytest.raises(ValueError, match="JSON 解析失败"):
        parse_files([("a.png", png_bytes()), ("a.json", b"{")])
    with pytest.raises(ValueError, match="JSON 解析失败"):
        parse_files([("a.png", png_bytes()), ("a.jsonl", b'{"caption":"x"}\nnot-json\n')])


def test_error_manifest_missing_file():
    manifest = json.dumps({"file": "missing.png"}).encode("utf-8") + b"\n"
    with pytest.raises(ValueError, match="清单引用的文件不存在"):
        parse_files([("a.png", png_bytes()), ("manifest.jsonl", manifest)])


def test_error_manifest_missing_file_field():
    manifest = json.dumps({"caption": "x"}).encode("utf-8") + b"\n"
    with pytest.raises(ValueError, match="缺少 file"):
        parse_files([("a.png", png_bytes()), ("manifest.jsonl", manifest)])


def test_error_manifest_duplicate_reference():
    line = json.dumps({"file": "a.png"}).encode("utf-8") + b"\n"
    with pytest.raises(ValueError, match="重复引用"):
        parse_files([("a.png", png_bytes()), ("manifest.jsonl", line * 2)])
