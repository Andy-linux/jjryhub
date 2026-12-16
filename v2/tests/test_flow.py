from copy import deepcopy

import pytest

from app.flow import Config, run


def ann(kind, text):
    return dict(kind=kind, text=text, vertex="", bbox=None, links=[])


def item(slot, *annotations, **attrs):
    return dict(id=slot, sha=slot, name=f"{slot}.png", post_id="", author_id="",
                annotations=list(annotations)) | attrs


def test_h1_replay_without_mutation():
    captions = ["夜色里，纸船漂过石桥。", "只有整图描述, 没有标签。", " 逆光下的花束。 "]
    items = [
        item("01", ann("entity", "纸船， 石桥, 纸船"), ann("entity", "角落水印,夜景,"),
             ann("image", captions[0])),
        item("02", ann("image", captions[1])),
        item("03", ann("entity", "花束, 逆光"), ann("image", captions[2])),
    ]
    config = Config()
    original = deepcopy(items)
    result = run(items, config)
    a, b = result["A"], result["B"]
    assert [r["text"] for r in a["rows"]] == ["纸船, 石桥, 夜景", "", "花束, 逆光"]
    assert [r["rank"] for r in a["rows"]] == [1, None, 2]
    assert "水印" in a["rows"][0]["reason"] and "重复" in a["rows"][0]["reason"]
    assert a["rows"][1]["status"] == "missing" and "实体" in a["rows"][1]["reason"]
    assert (a["total"], a["ready"], a["shortage"]) == (3, 2, 0)
    assert [r["text"] for r in b["rows"]] == captions
    assert b["ready"] == 3
    assert items == original and config == Config()
    assert run(items, Config.model_validate_json(config.model_dump_json())) == result


def test_exact_searches_raw_whole_annotation_across_types_not_filename_or_cleaned_tags():
    items = [item(str(i), ann("entity", text))
             for i, text in enumerate(["XL", "XXL", " XL", "XL,大号", "xl"])]
    items += [item("a", ann("relation", "XL"), ann("entity", "衣服")),
              item("b", ann("image", "普通"), name="XL.png"),
              item("c", ann("composition", "XL")), item("d")]
    result = run(items, Config(A={"query": "XL", "exact": True}, B={"query": "XL"}))
    rows = result["A"]["rows"]
    assert [r["status"] for r in rows] == [
        "ready", "excluded", "excluded", "excluded", "excluded", "ready", "excluded", "missing", "missing"]
    assert rows[5]["text"] == "衣服"
    assert "未命中" in rows[6]["reason"]
    assert "实体" in rows[7]["reason"] and "无法筛选" in rows[8]["reason"]
    assert result["B"]["rows"][1]["status"] == "missing"  # 子串命中 XXL，但没有整图描述
    assert "精确" in "".join(result["A"]["steps"])


def test_clean_before_per_image_limit_and_never_split_captions():
    items = [item("1", ann("entity", "水印, 山,山,河,树"), ann("image", "山, 河"), ann("image", "树")),
             item("2", ann("entity", "角落水印"))]
    result = run(items, Config(A={"per_image": 2}, B={"per_image": 1}))
    assert result["A"]["rows"][0]["text"] == "山, 河"
    assert result["A"]["rows"][1]["status"] == "excluded"
    assert result["B"]["rows"][0]["text"] == "山, 河"


def test_same_file_different_slots_edit_only_one_outlet():
    first = item("1", ann("entity", "原标签"), ann("image", "原句"))
    items = [first, first | {"id": "2"}]
    original = run(items, Config())
    config = Config(edits={"2": {"A": "改, 改"}})
    result = run(items, config)
    assert result["B"] == original["B"]
    assert [r["text"] for r in result["A"]["rows"]] == ["原标签", "改, 改"]
    assert "人工" in result["A"]["rows"][1]["reason"]
    assert "人工" in "".join(result["A"]["steps"])
    config.A.dedupe = True
    duplicate = run(items, config)["A"]["rows"][1]
    assert duplicate["status"] == "excluded" and duplicate["text"] == ""
    config.selection = ["2"]
    assert [r["id"] for r in run(items, config)["A"]["rows"]] == ["2"]
    config.selection = []
    config.B.take = 4
    empty = run(items, config)["B"]
    assert (empty["total"], empty["ready"], empty["shortage"], empty["rows"]) == (0, 0, 4, [])
    assert run(items, Config()) == original


def test_edit_can_supply_text_but_is_not_query_evidence():
    items = [item("1"), item("2", ann("image", "其他"))]
    config = Config(edits={"1": {"A": "XL"}, "2": {"A": "XL"}})
    assert run(items, config)["A"]["ready"] == 2
    config.A.query = "XL"
    assert [r["status"] for r in run(items, config)["A"]["rows"]] == ["missing", "excluded"]


def test_name_order_quota_dedupe_and_shortage_only_count_accepted_slots():
    tag = ann("entity", "花束")
    items = [item("b", tag, post_id="P", sha="X"), item("a", tag, post_id="P"),
             item("c", tag, post_id="Q", sha="X"), item("d", tag, author_id="P"),
             item("e", tag, post_id="R", sha="X"), item("f", tag, post_id="R")]
    config = Config(A={"sort": "name", "group": "post_id", "dedupe": True, "take": 5})
    result = run(items, config)["A"]
    assert (result["total"], result["ready"], result["shortage"]) == (6, 3, 2)
    rows = result["rows"]
    assert [r["rank"] for r in rows] == [None, 1, 2, None, None, 3]
    assert "名额" in rows[0]["reason"] and "相同原图" in rows[4]["reason"]
    assert rows[3]["status"] == "review" and "帖子" in rows[3]["reason"]
    assert all(r["text"] == "" for r in rows if r["rank"] is None)
    assert all(word in "".join(result["steps"]) for word in ("文件名", "帖子", "原图", "目标 5"))
    config.A.take = 2
    limited = run(items, config)["A"]
    assert limited["ready"] == 2 and "目标" in limited["rows"][-1]["reason"]


def test_author_limit_and_stable_name_ties():
    items = [item(i, ann("image", i), name="same.png", author_id="A") for i in "321"]
    config = Config(selection=["1", "2", "3"], B={"group": "author_id", "per_group": 2, "sort": "name"})
    rows = run(items, config)["B"]["rows"]
    assert [(r["id"], r["rank"]) for r in rows] == [("3", 1), ("2", 2), ("1", None)]
    assert "作者" in rows[-1]["reason"]


@pytest.mark.parametrize("options", [
    {"A": {"take": -1}}, {"A": {"per_group": 0}}, {"B": {"per_image": False}},
    {"A": {"kind": "relation"}}, {"A": {"unknown": 1}}, {"edits": {"1": {"C": "x"}}},
    {"selection": ["1", "1"]}, {"selection": ["2"]}, {"edits": {"2": {"A": "x"}}},
    {"edits": {"1": {"B": "  "}}},
])
def test_reject_invalid_config_or_foreign_slots(options):
    with pytest.raises(ValueError):
        run([item("1")], Config(**options))
