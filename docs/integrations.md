# Pilot 可选接入指南

先按 [README](../README.md) 准备 `.venv` 和 `requirements.txt`，在项目根目录用 PowerShell 运行 `.\start.cmd pilot`，在 `http://127.0.0.1:8783/` 完成首设。启动器只用项目的 Python，不加载开发机的 Python 路径或用户包，也不代启模型服务。

**先试不接模型的流程。** 浏览内置示例，或导入逐行 TXT、GBC / Caption JSONL。GBC 图描述**一张图片里有什么**；Flow 处理图描述**怎样整理选中素材的已有标注**，例如分两路输出物品和整图描述。预览、复用 Flow 不会重跑视觉模型。以下三项按需独立接入。

## GBC：给图片生成底标

1. 另备可信的 KohakuGBC（含 Torch 检测、嵌入引擎）环境，需有 FastAPI、Uvicorn 和 `python-multipart`。按 `gbc_local.py` 准备两个本地模型目录：`.runtime/gbc/models/` 下的 `owlv2-base-patch16-ensemble` 和 `all-MiniLM-L6-v2`。配方是可执行的 Python，不含权重。
2. 单独启动支持视觉输入和 grammar 的 llama.cpp 服务，在 `http://127.0.0.1:8792/v1` 提供 OpenAI 兼容接口，模型名为 `LiquidAI/LFM3-VL-2B`。模型及匹配的视觉投影文件需自备。
3. 停止之前的 Pilot。以下 PowerShell 示例假定已在 `.runtime/gbc/venv` 配好独立环境。在根目录依次执行，适配器和站点继承同一临时密钥，配方名与站点内置值一致：

```powershell
$env:JJRY_GBC_KEY = & .\.venv\Scripts\python.exe -I -c "import secrets; print(secrets.token_urlsafe(32))"
$env:JJRY_GBC_PROFILE = 'kohaku-lfm3-owlv2-mini-v1'
Start-Process -FilePath '.\.runtime\gbc\venv\Scripts\python.exe' -ArgumentList '-IB gbc_adapter.py --recipe gbc_local.py --port 8793'
# 等适配器开始监听后，再启动站点
.\start.cmd pilot
```

适配器默认端口是 8791，**Pilot 必须指定 8793**。站点固定使用上述配方和批量接口，不读取 `JJRY_GBC_URL` 来换目标。界面显示已配置只表示站点有密钥，不代表模型已就绪。

在图库添加静态 JPG、PNG 或 WebP，先选一张点「一键处理」。单张也是一批：浏览器提交素材集和行号到 `/media/annotate-batch`；站点去重并查缓存，仅把待标注的去元数据 WebP 预览（长边最多 1280 像素）发到 `POST http://127.0.0.1:8793/gbc/batch`。请求用 Bearer 认证，`multipart/form-data` 含 `profile` 和 1–20 个 `image`。返回的 `items` 按输入顺序给出图与回执或错误。点「查看标注」核对另存的结果，或下载含缺口清单的 ZIP。

## KT / DeepSeek：用对话设计 Flow

两条通道都需在站点 `.venv` 中另备兼容的 `kohakuterrarium` 和 `openai` SDK。管理员在「设置 → 模型」选择来源，启用对话规划并保存：

- **本机 OC Go · 仅站主自用**：默认指向 KT 的 `oc-go/deepseek` 配置，不代表已连接。KT 从站主个人配置中解析此项（可用 `KT_CONFIG_DIR` 指定目录），仅接受 `deepseek-v4-pro` 或 `deepseek-v4.1-flash`。请求实际发往 `https://opencode.ai/inference/go/openai/v1/chat/completions`，带随机会话标识；不能共享个人通道。
- **站点托管 · DeepSeek API**：录入有权使用的独立站点密钥。目标固定为 `https://api.deepseek.com/chat/completions`，模型 `deepseek-flash`。仅在已获多人使用授权时勾选允许成员使用。保存切回个人通道会移除站点密钥。

「测试已保存连接」经确认发送固定测试文字，不用素材。实际使用时选中一批已有标注，选择 DeepSeek，输入「一路只留物品，另一路只留整图描述」。首次发送时核对通道和范围，选「发送并继续聊」或「只发本轮」。两条通道都使用流式 Chat Completions，发送文字、统计和必要的流程结构。连续聊会附最近最多 6 轮问答，随时可切换到「仅本轮」停止附带历史。返回方案由本机校验并试算，先看每路结果再决定是否采用。具体字段见[安全策略](../SECURITY.md)。

### 点数与并发

| 操作 | 站内结算 | 每账号尝试上限 |
| --- | --- | --- |
| GBC | 新标成功 1 点/张，复用不扣 | 120 张新图/小时 |
| DeepSeek 规划 | 每次交付有效 Flow 1 点，含返回已有方案；澄清不扣 | 20 次/小时 |
| 连接测试 | 管理员操作，0 点 | 3 次/24 小时 |

调用先预占，已受理的调用失败不扣点但计入尝试次数；上游可能另行收费。每账号模型并发默认 1，管理员可调至 1–4。单个站点进程同时最多处理一批 GBC 和一次 KT 调用。结果不明时先查回执与点数记录。

## MCP：让同机助手整理已授权的标注

1. 在本机网页「设置 → MCP」生成配置，复制到可信的同机 MCP 客户端，只合并 `mcpServers.jjryhub`，启用或重启。管理员得到本机路径；成员须将模板里的 `python` 和 `bridge.py` 换成可信的绝对路径。解释器需有 `mcp`、`httpx`，基础依赖已包含。
2. 客户端通过 stdio 启动 `bridge.py`，桥接器用配置里的 `JJRY_SITE_URL` 和 `JJRY_AGENT_TOKEN` 访问本机站点。先调用 `list_batches`，再对 `sample` 调用 `run_annotations`，用返回的流程 ID 调用 `get_annotations`。运行会保存未审批草稿，不调用模型。
3. 如需私有素材，在「素材授权」逐批开放标注文字与结果，不含图片。工作包须单独共享；`list_packages` 列出共享包，`fetch_package` 将 ZIP 写入同机收件目录（可设 `JJRY_INBOX`），包内可能含预览图。撤回批次和取消共享分别操作；换发连接后要更新客户端配置。

## 可选：同机 HTTPS 反代

先不设 `JJRY_PILOT_ORIGIN`，在本机完成首设。另备证书、私钥和本机域名解析，参考 `nginx.pilot.example.conf`，将 `JJRY_PILOT_ORIGIN` 设为与 `server_name` 对应的精确 HTTPS 来源（如 `https://pilot.example.test`，无路径或端口），重启单个 Pilot 进程。示例只监听 `127.0.0.1:443`，校验并保留 Host 和 Origin，不传转发头。它只代理浏览器访问；成员管理和 MCP 仍走原本机入口。
