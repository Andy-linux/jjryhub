# JJRY Hub · 暗房 V2

本机优先的静图标注与选材工作台。**同一批素材，A 路交付物品标签，B 路筛选整图描述。改变用途时先复用已有证据，最后交付可核对的文件，而不是聊天记录。**

Windows · Python 3.13 · FastAPI / SQLite · React / TypeScript · 可选本机 GBC / OpenAI 兼容模型 · MCP stdio

## 快速试用

已安装环境：双击 `start.cmd` 离线整理；有视觉环境可改用 `vision.cmd`。两者操作同一个本机工作区，不要同时启动。浏览器自动打开；如未弹出，复制终端本次的完整入口，勿转发。按 Ctrl+C 结束。

全新检出：在 **v2 目录**用 PowerShell 执行，准备 Python 3.13 和 Node 24。无需模型、密钥或旧站数据即可走通示例。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -I -m pip install -r requirements.txt
cd web
npm ci
npm run build
cd ..
.\start.cmd
```

1. **工作台 → 浏览示例 · 午后静物**。九张合成图配有演示标注，并非模型实测。A 路 7/9，B 路 8/9。点击蓝杯，查看物体框和杯勺关系；点「待核对」连续检查缺项。手改文字只影响本任务的对应出口，点击保存，不覆盖源观察。
2. **图库**。默认按整批预览，首次勾选才限定范围。清空是零张，「全选本批」恢复整批。搜索、标签、收藏仅改变可见项；如果要按筛选结果提交，用「多选 → 只选可见」。作者和帖子来自清单，不从文件名推测。
3. **对话**。试「第二套每帖最多一张」，再试「第二套只取两张」。本地规则直接试算，不调用模型。**Graph** 展示同一份方案，点击 B 的处理节点修改参数，查看样片与上次结果差异；不会借修改 B 改动 A。精确匹配整条原文，区别 `XL` 和 `XXL`。标签处理不修改图片像素。
4. **复核 → 冻结交付**。选 A 或 B，按需要附 WebP 预览。ZIP 只含此路可交付的最终文本及所选衍生图，`manifest.json` 列来源状态、逐件摘要、缺口和落选原因，`annotations.jsonl` 按入选顺序，文件名保留选区行号。旧包重下不重算。工作台「打开样例」另有三图反例：纸船去重、茶碗缺标、花束合格，2/3 交付，对应 `0001.txt` 和 `0003.txt`。
5. 顶栏**交付记录**可重下、撤权，或重新选择对应原件，按基本文件名和 SHA-256 配对成 `train.jsonl`。它引用原件，不附原图，也不保证标签语义正确。图库「标注包」是本人整批原始资料，可能含来源名、补标前资料与回执，不是对外工作包。

## 自己的素材

一次 1–20 张静图，建议 JPG、PNG、静态 WebP。单张 ≤10 MiB、2400 万像素，单份标注 ≤2 MiB，整次表单 ≤64 MiB。可附同名 JSON / JSONL；也可附一份 UTF-8 `manifest.jsonl`，每行一个对象。支持 `annotations`、`caption` 或 GBC `graph`。例如：

```jsonl
{"file":"01.png","post_id":"p1","author_id":"a1","annotations":[{"kind":"entity","text":"杯子"},{"kind":"image","text":"窗前的杯子。"}]}
{"file":"02.png","post_id":"p1","author_id":"a1","caption":"正在喝水"}
{"file":"03.png","post_id":"p2","author_id":"a2","caption":"窗台上的咖啡"}
```

## 可选能力和数据边界

- **视觉**：导入不会推理。点「GBC 补标」确认名单后仅发送本机 WebP 预览。复用须命中内容、配方与实际预览回执；重开后仍能复用。未核实不自动重发，先核对本机服务，再按尝试标识人工核销。失败、待核、无匹配和缺资料分别表达。结构有效不代表模型识别正确。
- **规划**：「连接设置」可临时配置 OpenAI 兼容 `/v1` 根地址和模型，需支持 JSON 对象输出。只用获准的服务，密钥仅用于本次进程。也可在启动前设 `JJRY_BASE_URL`、`JJRY_MODEL`、`JJRY_API_KEY`。勾选使用模型后，发送本轮指令与必要的选区统计、规则摘要及原因；不默认发送图片、文件名或对话记录。另行勾选查样后最多提供选区前三张、每张四条、每条 80 字的标注。试「先查当前结果，第二套哪些图没入选，为什么？」或「先看标注样本，第一套不动，第二套只取一张」。最多三次模型尝试，提案要手动应用。用量是本机调用记录，不是供应商账单。
- **MCP**：交付记录 → 授权 MCP，复制一次性展示的配置给可信同机客户端。`list_packages` 仅列该包，`fetch_package(package=包ID)` 校验后写入 `~/.jjry/inbox` 或 `JJRY_INBOX`。关闭网页不撤权；撤权或换发后旧令牌不能新领，不能收回已下载副本。配置含本机路径及凭证，禁止分享或提交。
- **本机**：工作台只监听 `127.0.0.1:8798`，仅用于可信本机；数据在 `.runtime/workspace/`，保存任务、预览、观察、最近对照版本与冻结文件，不备份原图。停止工作台后备份整个工作区并妥善保管。本版不迁移旧站、不实现多人计费、视频、NAS 或公网部署。

## 视觉环境（非必需）

`vision.cmd` 依赖单独配置的 `JJRY_ENGINE_HOME`。目录应包含 `lfm/b12977/llama-server.exe` 及依赖、`models/` 中 LFM3-VL-2B BF16 GGUF 及视觉投影；`gbc/venv/Scripts/python.exe` 及 `gbc/models/` 下 OWLv2 和 MiniLM。运行时和权重不随代码提供。参见 [启动参数](app/local.py) 与 [本地配方](local/gbc_local.py)。端口 8792/8793 须空闲。本机 LFM 默认兼作可选规划器。若已单独管理兼容本机批服务，设 `JJRY_GBC_KEY` 后使用 `start.cmd`；配方 `kohaku-lfm3-owlv2-mini-v1`，改模型需升级配方标识。

## 复核与验收

```powershell
.venv\Scripts\python.exe -I -m pip install pytest
.venv\Scripts\python.exe -E -m pytest -q
.venv\Scripts\python.exe -E -m tests.browser  # 需 Chrome 及已构建前端
```

- [集合选择与去重](app/flow.py) · [防重与回执](app/vision.py) · [提案与证据](app/assistant.py) · [独立消费者](tests/check_client.py)。回归使用临时目录，MCP 测试实际启动临时 Web 及独立 stdio 进程；模型测试默认不调用真实模型。
- 可选实测：配置引擎后运行 `python -m tests.live_investigate`。`python -m tests.live_batch` 另需引擎目录下 `gbc/evidence/sample.webp` 和环境变量 `JJRY_FLOWER_SAMPLE` 指向另一张获准静图。验收时使用两张含可定位实体及关系的测试图，另加一张异名副本。模型语义与设备耗时不可据此泛化。
