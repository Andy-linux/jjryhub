"""在项目根目录运行 python examples/four_outputs.py。只整理现有标注，不调用模型。"""
import sys
from pathlib import Path


# 手写结构化计划，后两次只提交改动，不重写四条分支。
entity = {"op": "kinds", "keep": ["entity"]}
plans = [
    {
        "summary": "分成四路。第 4 路只取整条等于 XL 或 M 的物品标签，保留顺序和重复。",
        "outputs": [
            [{"op": "kinds", "keep": ["image"]}],
            [entity],
            [{"op": "kinds", "keep": ["relation"]}],
            [entity, {"op": "exact", "terms": ["XL", "M"]}],
        ],
    },
    {
        "summary": "只改第 4 路：筛选后，每图最多保留 1 条。",
        "change": {"mode": "append", "output": 4},
        "outputs": [{"op": "limit", "per_image": 1}],
    },
    {
        "summary": "保留第 4 路的筛选，把每图上限从 1 条改为 2 条。",
        "change": {"mode": "step", "output": 4, "step": 3},
        "outputs": [{"op": "limit", "per_image": 2}],
    },
]


def main():
    examples = Path(__file__).resolve().parent
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(examples.parent))
    import hub
    import planner

    rows = hub.normalize((examples / "sample.jsonl").read_text(encoding="utf-8"))
    print("本地示例 · sample.jsonl · 区分大小写，空格也算字符，[] 表示未命中。")
    names = ["整图描述", "物品标签", "关系", "尺码"]
    branches = []
    previous = {}
    for version, plan in enumerate(plans, 1):
        reply, spec = planner.chat_response(plan, branches)
        if spec is None:
            raise ValueError(reply["message"])
        errors, graph = hub.validate(planner.compile_graph(spec))
        if errors:
            raise ValueError(errors)
        run = hub.run(graph, rows)
        print(f"\nV{version}  {reply['message']}")
        for i, sink in enumerate(run["sinks"], 1):
            result = run["results"][sink["id"]]
            label = f"  {i}. {names[i - 1]}（{sink['annotations']} 条）"
            if result == previous.get(sink["id"]):
                print(label, "与上一版相同")
                continue
            print(label)
            for row in result:
                print("    ", row["key"], [a["text"] for a in row["annotations"]])
        previous = run["results"]
        branches = planner.output_chains(graph)


if __name__ == "__main__":
    main()
