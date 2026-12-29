# SE-QA 软件工程课程知识库问答系统

> 本科《软件工程》课程大作业：把课件（PDF）变成可检索、可追溯、可审核的课程知识库，
> 学生提问时先**检索**再**生成**，答案必须带**页码 + 原文锚点**，检索不到就**拒答**。
>
> 当前状态：**功能实现完成**（99 个 `.py`，约 1.03 万行）。
> 单元测试：`62 passed, 16 skipped, 1 xfailed`（`pytest tests -q`，全部离线可跑）。
> 依据：《软件需求规格说明书》《软件设计规格说明书》（FR-01~12 / UC-01~12 / DC-01~11 / PR-01~13）

---

## 0. 托管到 GitHub / 从 GitHub 克隆后怎么跑

**本机已是一个完整的 git 仓库**（`main` 分支 + 版本 tag：`v1.0-backend` … `v1.7-grounding`），
已忽略 `.env`、`data/pdfs/*`、`data/index/*`、`data/logs/*`、`__pycache__`，只提交源码与文档
（**317 个文件、约 0.9 MB**，不含课件 PDF 与向量索引）。

推送（二选一）：

1. **双击 `推送GitHub.bat`**：先在 GitHub 网页新建一个**空的私有仓库**（不要勾 README/.gitignore），
   把仓库地址粘进脚本窗口，脚本会自动 `remote add` → `push main` → `push --tags`；
   首次推送会要求凭据，密码处填 **Personal Access Token**（classic，勾 `repo` 权限）。
2. 命令行等价写法：

```powershell
cd "项目目录"
git remote add origin https://github.com/<你的账号>/<仓库名>.git
git push -u origin main
git push origin --tags
```

**克隆到新机器后，四步跑起来**（课件 PDF 与索引不在仓库里，需要重新导入）：

```powershell
git clone https://github.com/<你的账号>/<仓库名>.git
cd <仓库名>
python -m venv venv; .\venv\Scripts\activate
pip install -r requirements.txt
# 1) 建库建表  2) 放课件 PDF 到 data/pdfs  3) 解析入库  4) 建向量索引  5) 启动
python scripts\init_db.py
python scripts\build_index.py
python run.py            # 打开 http://127.0.0.1:8000/ui/index.html
```

> `.env.example` 复制成 `.env` 后再填 `LLM_API_KEY`；不填也能跑（自动回退 mock）。

---

```
app/api          应用层：路由、鉴权、参数校验、SSE 封装       ← 只做协议转换，不写业务
app/services     服务层：chat / retrieval / generation / knowledge_build / assessment
app/models       模型层：ORM 实体、Pydantic DTO、枚举、LLM/Embedding/Vector 适配器
app/repositories 数据层：Repository，唯一允许出现 SQL 与 FAISS 的地方
app/core         config / container / exceptions / logging / security
app/utils        pdf_parser / text_cleaner / text_splitter / anchor
```

| 项 | 选型 | 说明 |
|---|---|---|
| 语言 | **Python 3.10**（实测 3.13 也能跑） | 类型注解 + `X \| None` 语法 |
| Web | FastAPI + Pydantic v2 | 40 个接口，SSE 流式问答 |
| 数据库 | MySQL 8.0 | 11 张表，`FULLTEXT ... WITH PARSER ngram` 做中文召回 |
| 向量库 | **FAISS-cpu**（默认）/ numpy（兜底） | 单机文件索引，`IndexFlatIP`，无服务进程 |
| 缓存 | 内存字典 + TTL（默认）/ Redis（可选） | 换实现只改 `config.yaml` |
| 图谱 | MySQL `kg_nodes` / `kg_edges` + 递归 CTE | 简化替代 Neo4j |
| 部署 | 单机 `python run.py` | **不使用 Docker** |

**三条铁律（代码评审清单）**

1. `services/` 里出现 `select(`、`session.execute`、`pymysql`、`faiss.` → 违规；
2. `api/` 不写业务判断，只做校验 + 调服务；
3. 换存储/换模型只改 `core/container.py` 与 `config.yaml`，业务代码零改动。

---

## 2. 环境准备

### 2.1 基础环境

| 依赖 | 版本要求 | 检查命令 |
|---|---|---|
| Python | 3.10+（推荐 3.10.x） | `python -V` |
| MySQL | **8.0.x**（必须是 8.0，5.7 没有 ngram 全文解析器） | `mysql --version` |
| 内存 | 4GB 可用即可（FAISS-cpu 不需要 GPU） | — |

```powershell
# 1) 建虚拟环境（Windows PowerShell）
cd se-qa
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2) 安装依赖（国内网络可加镜像）
python -m pip install -U pip
pip install -r requirements.txt
# 慢的话： pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

**安装时的两个常见卡点**

| 卡点 | 处理 |
|---|---|
| `faiss-cpu` 装不上（Windows 偶发） | 从 `requirements.txt` 里删掉它，改 `config.yaml` → `vector.backend: numpy`。numpy 后端接口完全一致，只是大规模语料下慢 |
| `bcrypt` / `cryptography` 编译失败 | 用 `pip install --only-binary=:all: -r requirements.txt`，或只装 `bcrypt==4.0.1` 的 wheel |

### 2.2 环境变量

```powershell
copy .env.example .env
```

`.env` 里三个关键项：

| 变量 | 作用 | 不填的后果 |
|---|---|---|
| `JWT_SECRET` | 签发登录令牌的密钥 | `auth.enabled=true` 时启动报错；测试环境可设 `SEQA_ALLOW_INSECURE_KEY=1` 用临时密钥 |
| `LLM_API_KEY` | 真实大模型 API Key | 自动降级为 `MockLLMProvider`（抽取式假答案，链路仍通） |
| `SEQA__DATABASE__URL` | 数据库连接串 | 用 `config.yaml` 里的默认值 |

> 环境变量优先级最高：`SEQA__<节>__<字段>`（双下划线表示层级），
> 例：`SEQA__VECTOR__BACKEND=numpy`、`SEQA__AUTH__ENABLED=false`。
> 项目**不依赖 python-dotenv**，`.env` 需要自己加载（或用 `run.py` 前的 `$env:` 设置）。

---

## 3. 数据库：建库 + 建表

### 3.1 建空库（字符集必须是 utf8mb4）

```sql
-- mysql -u root -p
CREATE DATABASE IF NOT EXISTS se_qa
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;
-- 测试库（跑集成测试用）
CREATE DATABASE IF NOT EXISTS se_qa_test
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;
```

### 3.2 建表（两种方式，任选其一）

**方式 A（推荐，自动建库 + 建表 + 建管理员账号）**

```powershell
python scripts/init_db.py
# 输出：建库完成 / 执行 001_schema.sql：11 张表 / 管理员账号 admin / admin123
```

**方式 B（手工执行 SQL，答辩时方便逐个讲解）**

```powershell
mysql -u root -p se_qa < app/db/sql/001_schema.sql
```

### 3.3 校验

```sql
USE se_qa;
SHOW TABLES;
-- 期望 11 张：assessments chunks citations documents kg_edges kg_nodes
--            knowledge_units mastery messages sessions users
SHOW INDEX FROM chunks WHERE Index_type = 'FULLTEXT';   -- 必须有，否则中文关键词召回为 0
```

> `chunks.content` 上的 `FULLTEXT ... WITH PARSER ngram` 是关键词召回的前提。
> 如果是手工建表且漏了这句，关键词路会退化成 `LIKE`（分数口径不同，召回明显变差）。

### 3.4 灌演示数据（可选，30 秒）

```powershell
python scripts/seed_demo.py
# 5 章 15 个知识单元 + 13 条图谱关系；账号 demo/demo123（学生）、teacher/teacher123（教师）
```

### 3.5 导入演示课件（可选，60 秒左右）

项目里已预置 7 份真实课件（电子书、课程讲义、PPT 导出的 PDF），源文件放在 `data/demo_sources/`，
用脚本批量入库（上传 → 解析 → 向量化 → 提交审核 → 审核通过 → 统一发布切索引）：

```powershell
python scripts/import_demo_docs.py            # 正式导入（重复执行会自动跳过已存在的文件）
python scripts/import_demo_docs.py --dry-run  # 只检查文件，不写数据库
```

导入后 7 份课件的切片、知识单元、向量都会进库，**需要重启后端**（重新双击 `启动系统.bat`）
让进程加载新索引。原始素材另有一份分类备份在桌面 `SE-QA演示资料备份\`（含 `资料清单.md`）。

---

## 4. 启动服务与 /docs 调试

### 4.1 启动

> 新手一键启动：双击项目根目录的 `启动系统.bat`（自动完成依赖检查、数据库初始化、演示数据灌入并打开 `/docs`）；详见根目录 `启动说明.txt`。

```powershell
python run.py
# 或（等价，带热重载）
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

| 地址 | 用途 |
|---|---|
| <http://127.0.0.1:8000/docs> | **Swagger UI，答辩现场就用这个点接口** |
| <http://127.0.0.1:8000/redoc> | 只读文档（分组更清楚） |
| <http://127.0.0.1:8000/api/v1/health> | 健康检查（MySQL / 向量库 / 模型 / 缓存四项状态） |
| <http://127.0.0.1:8000/api/v1/health/ready> | 就绪探针（MySQL 不通即 503） |
| <http://127.0.0.1:8000/api/v1/health/metrics> | 运行指标（uptime / 向量条数 / 缓存统计） |

端口在 `config.yaml` → `server.port`，也可临时覆盖：

```powershell
$env:SEQA_PORT=8010; python run.py
```

### 4.2 在 /docs 里完成一次完整问答（推荐顺序）

1. **`POST /api/v1/auth/login`** —— 用 `teacher/teacher123` 登录，复制响应里的 `access_token`；
2. 点右上角 **Authorize**，粘贴 token（不需要加 `Bearer ` 前缀）；
3. **`POST /api/v1/documents`** —— 上传一份课件 PDF（`doc_type=课件`，`course_id=SE101`）；
   上传即触发解析，响应里带 `id` 与 `status`；
4. **`GET /api/v1/documents/{id}`** —— 看 `status` 是否变 `已解析`、`chunk_count > 0`；
5. **`GET /api/v1/knowledge/units?document_id={id}`** —— 查看抽取出的候选知识单元（含 `anchor` 锚点）；
6. **`POST /api/v1/knowledge/units/review`** —— 教师审核通过（`approve=true`）；
7. **`POST /api/v1/knowledge/units/publish`** —— 发布，同时重建向量索引并切换索引别名；
8. **`POST /api/v1/chat`** —— `{"question": "什么是黑盒测试？", "stream": false}`；
9. **`GET /api/v1/citations/{citation_id}`** —— 拿页码与锚点，回原文核对。

> 流式接口在 Swagger 里能看到事件但不好读；
> 建议用 `curl.exe -N`（PowerShell 里必须写 `curl.exe`，`curl` 是 `Invoke-WebRequest` 的别名）：
>
> ```powershell
> curl.exe -N -X POST http://127.0.0.1:8000/api/v1/chat ^
>   -H "Authorization: Bearer <token>" -H "Content-Type: application/json" ^
>   -d '{\"question\":\"什么是黑盒测试？\",\"stream\":true}'
> ```

### 4.3 接口清单（41 个）

| 模块 | 接口 |
|---|---|
| 系统 | `GET /health` `GET /health/ready` `GET /health/metrics` |
| 鉴权 | `POST /auth/register` `POST /auth/login` `GET /auth/me` |
| 文档 | `GET,POST /documents` `GET,PATCH,DELETE /documents/{id}` `GET /documents/{id}/file`（原文预览/下载） `POST /documents/{id}/reindex` `GET /documents/{id}/task` |
| 知识单元 | `GET /knowledge/units` `GET /knowledge/units/tree` `PATCH /knowledge/units/{id}` `POST /knowledge/units/review` `POST /knowledge/units/state` `POST /knowledge/units/publish` `POST /knowledge/units/rollback` |
| 问答 | `POST /chat`（含 SSE）`GET,POST /sessions` `DELETE /sessions/{id}` `GET /sessions/{id}/messages` `POST /messages/{id}/feedback` `POST /messages/{id}/stop` |
| 引用 | `GET /citations` `GET /citations/{id}` `GET /citations/{id}/detail` |
| 图谱 | `GET /kg/subgraph` `GET /kg/nodes/{id}` `GET /kg/neighbors` `POST /kg/build` |
| 测评 | `GET /assessment/questions` `POST /assessment/submit` `GET /assessment/wrong` `GET /assessment/mastery` `GET /assessment/dashboard` `GET /assessment/my-answers` `GET /assessment/pending` `POST /assessment/{id}/grade` `POST /assessment/auto-grade` |

### 4.4 切换真模型（可选，会产生少量费用）

默认 `mock` 是离线模板生成器（六段式，不花钱不联网），答辩保底用。想让它真的"听懂问题"，按下面三步换成云端模型：

```ini
# ① .env：填密钥（provider 已经在 openai_compatible 上）
LLM_API_KEY=你的密钥
```

```yaml
# ② config.yaml：改模型与端点（三者必须是同一家的）
llm:
  provider: "openai_compatible"
  model: "doubao-seed-1.6"      # 火山方舟要填推理接入点 ID（ep-xxxx），不是模型显示名
  base_url: "https://ark.cn-beijing.volces.com/api/v3"
  timeout: 20                   # 真模型首次响应 3~10 秒，别用 6 秒
```

```powershell
# ③ 重启服务，看 /api/v1/health 的 llm 项
#   detail=mock-...     → 还是 mock（多半是 key 没读到）
#   detail=模型名        → 真模型生效
```

几个可换的端点（任选一家，接口都是 OpenAI 兼容）：

| 服务 | base_url | model 示例 |
|---|---|---|
| 火山方舟 | `https://ark.cn-beijing.volces.com/api/v3` | 推理接入点 ID `ep-xxxxxxxx` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 智谱 | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash`（有免费档） |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:3b`（完全免费，但 CPU 推理慢） |

**费用与安全**：一次问答约 3~5k token，按国产模型价位折算单次不到 1 分钱；新账号通常有免费额度。`LLM_API_KEY` 留空时容器会**自动回退 mock 并打一条 WARNING，不会启动失败**——所以配置改坏也不会让系统起不来。想彻底回到离线状态，把 `.env` 的 `SEQA__LLM__PROVIDER=mock` 改回来重启即可。

**已知局限（真模型也解决不了的部分）**：`${c1}` 引用占位符协议对 mock 是硬编码的，真模型不保证遵守；若答案没带占位符，正文里不会出现 [1][2] 角标，但右侧引用面板仍会照常列出检索到的页码。

---

## 5. 测试流程（课程演示 SOP）

> 目标：**从零到一次带引用的问答**，全程 10 分钟内可复现。

```powershell
# ---- 0. 前置（只做一次）----
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env

# ---- 1. 初始化数据库 ----
python scripts/init_db.py
#   校验：mysql -u root -p -e "use se_qa; show tables;"  → 11 张表

# ---- 2. 灌演示语料（可选，用来先验证链路通不通）----
python scripts/seed_demo.py

# ---- 3. 导入少量测试 PDF（2~3 页课件即可，别一上来就传 200 页）----
#   方式 A：先把 PDF 放进任意目录，再用接口上传（推荐，走完整解析链路）
python run.py          # 另开一个终端
#   然后浏览器打开 /docs → POST /api/v1/documents 上传

# ---- 4. 建索引（上传后已自动建；手工重建用下面这条）----
python scripts/build_index.py
#   期望输出：索引重建完成：N 条向量，后端 faiss，耗时 x.xxs

# ---- 5. 走问答链路 ----
#   5.1 登录拿 token
curl.exe -X POST http://127.0.0.1:8000/api/v1/auth/login -H "Content-Type: application/json" -d '{\"username\":\"teacher\",\"password\":\"teacher123\"}'
#   5.2 非流式提问（先看这条，字段最全）
curl.exe -X POST http://127.0.0.1:8000/api/v1/chat -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d '{\"question\":\"什么是黑盒测试？\",\"stream\":false}'
#   5.3 流式提问（看 SSE 事件顺序：token* → citation* → done）
curl.exe -N -X POST http://127.0.0.1:8000/api/v1/chat -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d '{\"question\":\"黑盒测试有哪些方法？\",\"stream\":true}'

# ---- 6. 验收断言（三条必须都成立）----
#   ① 命中：decision=作答，citations 至少 1 条，citation 里有 page_no + anchor
#   ② 拒答：问一个课件里根本没有的问题 → decision=拒答，citations 为空，且不调用大模型
#   ③ 降级：停掉向量索引目录后提问 → 仍能答（只走关键词），响应 degraded=true

# ---- 7. 检索质量评测（答辩加分项）----
python scripts/eval_retrieval.py --questions eval_questions.json --top-k 5
#   产出 Recall@5 / 作答率 / 拒答率 / P50 / P95 的 markdown 报告
```

### 5.1 单元测试怎么跑

```powershell
pytest tests -q                       # 全量：62 passed / 16 skipped / 1 xfailed
pytest tests/unit -v                  # 只跑单测（纯离线，不需要 MySQL）
pytest tests/unit/test_repositories.py -v          # 仓库层（SQLite 内存库）
pytest tests/unit/test_retrieval_service_mock.py -v # 检索编排（全 mock）
```

| 测试文件 | 覆盖内容 | 依赖 |
|---|---|---|
| `tests/unit/test_repositories.py` | 11 个仓库的增删改查、状态迁移、字段白名单、图谱幂等、引用落库 | SQLite 内存库 |
| `tests/unit/test_retrieval_service_mock.py` | 三路召回口径、RRF 融合、向量路失败降级、重排、上下文装配 | 全 mock |
| `tests/unit/test_retrieval_fusion.py` | RRF 公式逐项验算、去重、τ 双条件判定 | 全 mock |
| `tests/unit/test_text_splitter.py` / `test_embedding.py` | 切片边界、重叠、哈希嵌入确定性 | 纯函数 |
| `tests/unit/test_schema_consistency.py` | 建表 SQL 与 Python 枚举取值一致性（含 1 个已知缺陷 xfail） | SQLite |
| `tests/integration/*` | 仓库连真 MySQL、问答接口、文档上传链路 | **需真 MySQL** |

### 5.2 集成测试（连真 MySQL）

```powershell
$env:SEQA_TEST_DATABASE_URL="mysql+pymysql://root:123456@127.0.0.1:3306/se_qa_test"
pytest tests/integration -v
```

> 不设这个变量时集成测试自动 **skip**：仓库里用了 `MATCH ... AGAINST`、
> `INSERT ... ON DUPLICATE KEY UPDATE`、`UPDATE ... 表别名` 等 MySQL 专有语法，
> 在 SQLite 上跑等于测了个假分支。

### 5.3 溯源校验：证明「答案真的来自课件」

mock 模型是**抽取式**的，理论上不会编内容；但「不编」不等于「引用对」。这条链路有三个断点，本项目用三层机制分别钉死：

| 层级 | 机制 | 位置 | 钉住什么 |
|---|---|---|---|
| 代码契约 | 单元测试 `test_mock_llm_reads_context.py` | `tests/unit/` | mock 必须读到片段**正文**（不是只读 `[c1] 文档4 · 第2页` 这行头部），且保留 `${cN}` 占位符 |
| 运行期校验 | `generation_service._locatable()` | `app/services/generation_service.py` | anchor 必须与库中一致；quote 必须是切片原文（同一清洗口径）的子串/窗口覆盖 ≥60%，否则该条引用就地改成〔依据不足〕 |
| 离线溯源 | `scripts/verify_grounding.py` | `scripts/` | ① 抽样切片，内容要能在它声称的 PDF 页码里找到（12 字窗口覆盖率 ≥60%）；② 跑 5 个问题，逐条核对 quote ⊆ 切片 ⊆ PDF 页码 + anchor；③ 统计答案句子的可溯源率 |

```powershell
# 先启动服务（脚本自己登录 demo/demo123）
D:\SE-QA-Env\venv\Scripts\python.exe scripts\verify_grounding.py
```

> 2026-12-29 实测基线：切片页码落地 48/48（另 6 条是演示占位 PDF 的图片页，无文本层）；
> 引用溯源 9/9 全通过；答案句子可溯源率 ≈ 49%——**另外一半是 mock 的固定模板话术**
> （「通俗解释」「易错点」两段不读材料），答辩时应主动交代这一点，不要宣称「全部内容都来自课件」。

**本次修掉的真实 bug（值得写进报告）**：`mock_llm` 原来用 `^\[c(\d+)\]\s*(.+)$` 逐行抓片段，
而 `build_context` 的格式是「头部一行 + 正文多行」，结果 mock **从头到尾只读到「文档N · 第P页」**，
正文一个字没读，答案退化成「定义：文档4 · 第2页[1]」。改成按 `[cN]` 切块取整段正文后，
答案才开始出现真实句子。这个 bug 靠「看日志/看界面」是发现不了的，必须靠上面的契约测试 + 溯源脚本。

**已知数据瑕疵（不是代码 bug）**：PPT 导出的 PDF 里，动画元素会被 pypdf 重复抽成一堆残片
（`软件测试方法 / 件测试方法 / 测试方法 …`）。已在三处做缓解：
入库展示前 `dedupe_repeated_lines()` 去重、mock 摘句用 `best_sentence()`、检索重排对「没有一句完整话」的页乘 0.6 降权。
彻底解决需要重新解析课件（会重置候选单元，需重跑审核与发布），本轮未做。

---

## 6. 已知简化点：课程原型 vs 工业生产

| # | 组件 | 本项目（课程原型） | 工业生产版本 |
|---|---|---|---|
| 1 | 向量库 | FAISS-cpu 本地文件（`data/index/`），全量重建 | Milvus/Qdrant，增量 upsert、分片、多副本 |
| 2 | 向量 id | **切片 id 即向量 id**（省一张映射表） | 独立向量 id + 业务主键映射，支持多版本向量 |
| 3 | 缓存 | 进程内字典 + TTL，重启即失效 | Redis Cluster，多级缓存、预热、击穿保护 |
| 4 | 图谱 | MySQL 两表 + `WITH RECURSIVE`（≤2 跳） | Neo4j / NebulaGraph，图算法 + 可视化 |
| 5 | 文件存储 | 本地磁盘 `data/pdfs/` | MinIO / S3 / OSS，分片上传 + 生命周期 |
| 6 | PDF 解析 | pypdf 纯文本抽取 | 版面分析 + OCR + 表格/公式还原 |
| 7 | 嵌入 | 特征哈希（`hash`，512 维，零依赖） | bge-m3 / GTE-large，GPU 批处理 |
| 8 | 重排 | 关键词字符覆盖率 + 融合分加权（mock 交叉编码器） | bge-reranker / ColBERT，ONNX/GPU 推理 |
| 9 | 生成 | `mock` 抽取式拼装 / 单模型 API | 多模型路由 + 限流 + 内容安全 + 计费 |
| 10 | 任务调度 | 上传接口内 `asyncio.to_thread` 同步解析 | Celery / Kafka + 独立 worker + 重试队列 |
| 11 | 鉴权 | JWT（HS256）+ 4 角色 RBAC，无 SSO | OAuth2/OIDC、SSO、细粒度权限、审计日志 |
| 12 | 部署 | `python run.py` 单进程（**无 Docker**） | Docker Compose / K8s + HPA + 监控告警 |
| 13 | 观测 | `/metrics` 只有 uptime / 向量数 / 缓存统计 | Prometheus 直方图 + Grafana + 链路追踪 |
| 14 | 题库 | 无题库表，`question_id` 复用 `knowledge_unit_id`；判分用关键词覆盖率。批改闭环已通（教师逐条批改 / 一键自动批改 → 掌握度联动），但不支持题型扩展与人工评分标准 | 独立题库 + 组卷 + 主观题人工评分标准与工作流 |
| 15 | 计量 | `max_score / latency_ms` 存 messages 表 | 独立调用日志 + 成本核算 |
| 16 | 原文阅读 | 前端 `fetch` 带 token 取二进制 → blob URL → 浏览器自带 PDF 阅读器（`#page=N` 跳页）；PPT 原件按 `<checksum>.pptx` 与 PDF 同目录存放，无原件时自动退回 PDF | 独立文档服务 + PDF.js 自研阅读器 + 短时签名 URL + 水印与在线阅读时长统计 |
| 17 | 课件权限 | 三种角色都能在「课件资料」页看/下原文，上传与维护按钮只对教师显示（后端同样按角色校验） | 按课程/班级授权 + 内容密级 + 下载审计 |

**答辩时主动交代的一句**：「以上 17 处都是我为了在 4GB 笔记本上跑通而做的等价替换，每一处都留了接口形状，
换回工业组件只需要改 `container.py` 装配与 `config.yaml`，业务层代码零改动。」

---

## 7. 常见 bug 排查清单

> 按「现象 → 大概率原因 → 处理」组织。前 6 条是本地跑不起来的高频问题。

| # | 现象 | 大概率原因 | 处理 |
|---|---|---|---|
| 1 | 启动报 `RuntimeError: Form data requires "python-multipart"` | 少装了 multipart（文档上传用） | `pip install python-multipart`，确认它在 `requirements.txt` 里 |
| 2 | 启动报 `ConfigError: 环境变量 JWT_SECRET 未设置` | `auth.enabled=true` 但没配密钥 | `.env` 填 `JWT_SECRET`，或临时 `set SEQA_ALLOW_INSECURE_KEY=1`（仅本地） |
| 3 | `pymysql.err.OperationalError: (2003) Can't connect` | MySQL 没起 / 端口不对 / 用户密码错 | `config.yaml` 的 `database.url` 逐段核对；先 `mysql -u root -p -e "select 1"` 验证 |
| 4 | `Unknown database 'se_qa'` | 只建了表没建库，或库名拼错 | 先执行第 3.1 节的 `CREATE DATABASE`；或直接 `python scripts/init_db.py` |
| 5 | `(1265) Data truncated for column 'state'` | ORM 把枚举存成了英文**成员名**，而建表 SQL 是中文枚举值 | **见第 8 节 P0-1**，需要给枚举列加 `values_callable` |
| 6 | 所有接口返回 `401 当前请求未经过鉴权` | 鉴权依赖没能把用户传给路由体（ContextVar 跨线程丢失） | **见第 8 节 P0-2**（已修复：`get_current_user` 必须是 `async`） |
| 7 | 提问永远 `拒答`，`max_score` 为 0 | ① 索引空；② 关键词路不可用；③ τ 太高 | 依次查 `/health` 的 `vector_count`、`build_index.py` 输出、`TOP 1` 分数（见第 8 节 P1-2） |
| 8 | 关键词召回恒为 0，但向量能召回 | ① `chunks` 上没建 FULLTEXT ngram 索引；② **没装 jieba**，中文整句当词做 LIKE | `SHOW INDEX FROM chunks`；`pip install jieba`；或确认走的是 MySQL 而非 SQLite |
| 9 | `索引重建完成：0 条向量` | 切片表为空（解析没成功）或 `document_id` 过滤错 | 先 `select count(*) from chunks`；再 `GET /documents/{id}` 看 `error_msg` |
| 10 | 上传后 `status=解析失败` | PDF 是扫描件（无文本层）/ 加密 / 页数超 `pdf.sync_page_limit` | 换一份有文本层的 PDF；或用 `pdfinfo` 确认；扫描件需 OCR（原型不支持） |
| 11 | `anchor` 为空，发布被拒 | 解析时页号丢失，锚点生成失败 | 检查 `utils/anchor.py` 的入参；发布逻辑要求 anchor 必填是**故意的**（引用要能定位） |
| 12 | 发布后仍检索不到新内容 | 向量索引没重建 / 进程内索引是旧的 | `POST /knowledge/units/publish` 会重建；手工重建用 `build_index.py`；**重启服务**后生效（见 P1-1） |
| 13 | 重启服务后向量召回全空 | 索引文件被进程内空索引覆盖，或 `index_dir` 不一致 | 看 `data/index/ids.json` 是否 `"ids": []`；重跑 `build_index.py`；核对 `vector.index_dir` |
| 14 | 流式回答卡住不动 | 用了 `Invoke-WebRequest` 缓冲 / 反向代理缓冲 | 用 `curl.exe -N`；响应头已有 `X-Accel-Buffering: no` |
| 15 | 中文乱码 / 表情符号报错 | 库或连接不是 utf8mb4 | `CREATE DATABASE ... CHARSET utf8mb4`；连接串带 `?charset=utf8mb4` |
| 16 | `pytest` 全 skip | 没有 `SEQA_TEST_DATABASE_URL`（集成测试会主动跳过） | 见 5.2；单测不需要这个变量 |
| 17 | 上传同一份 PDF 返回 409 | checksum 命中已有文档（秒传/去重是刻意设计） | 想重新解析就先 `DELETE /documents/{id}`，或改 `PATCH` 重新触发 |
| 18 | `marked as 已发布` 但 `/knowledge/units?state=已发布` 查不到 | 状态值传了英文枚举名 | 接口层传中文：`state=已发布`（`KUState.value`） |

---

## 8. 已知逻辑漏洞与修复建议

> 全部为**实际跑代码验证过**的问题，按严重程度排序。
> 前两条会直接卡住答辩演示；第 3、4 条会在 MySQL 上表现为「偶发、难复现」。

### P0-1 枚举列：ORM 存成员名，建表 SQL 存中文值（**会写不进 MySQL**）

- **证据**：在 SQLite 上插入 `state=KUState.CANDIDATE` 后，原始列的值为 `'CANDIDATE'`；
  而 `001_schema.sql` 声明的是 `state ENUM('候选','待审核','已发布','已失效','归档')`。
  SQLite 是 VARCHAR 不校验，所以单测和联调都发现不了；MySQL 8 默认严格模式下写入 `'CANDIDATE'`
  直接 `1265 Data truncated`。
- **影响面**：`documents.status/doc_type`、`knowledge_units.state`、`messages.role/status`、
  `kg_nodes.node_type`、`kg_edges.relation`、`assessments.question_type/status` 共 **9 处**，
  等于所有业务流程都写不进库。
- **根因**：SQLAlchemy 的 `Enum(PythonEnum)` 默认持久化**枚举成员名**（`CANDIDATE`），
  要存中文值必须显式给 `values_callable`。
- **修复**（3 行 + 9 处替换）：

  ```python
  # app/models/orm/base.py 末尾新增
  from sqlalchemy import Enum as SAEnum

  def enum_column(enum_cls, **kwargs):
      """统一按枚举 value 落库，与 001_schema.sql 的中文 ENUM 对齐。"""
      return SAEnum(enum_cls, native_enum=False,
                    values_callable=lambda e: [m.value for m in e], **kwargs)
  ```

  然后把下面 9 处的 `Enum(Xxx, native_enum=False)` 换成 `enum_column(Xxx)`：

  | 文件 | 行 | 列 |
  |---|---|---|
  | `app/models/orm/knowledge_unit.py` | 52 | `state` |
  | `app/models/orm/document.py` | 19 / 29 | `doc_type` / `status` |
  | `app/models/orm/message.py` | 24 / 27 | `role` / `status` |
  | `app/models/orm/kg_node.py` | 25 | `node_type` |
  | `app/models/orm/kg_edge.py` | 26 | `relation` |
  | `app/models/orm/assessment.py` | 26 / 34 | `question_type` / `status` |

- **验证**：`tests/unit/test_schema_consistency.py::test_orm_enum_persists_chinese_value`
  当前是 `xfail`，修好后会自动变成 `xpass`，把 `@pytest.mark.xfail` 删掉即可转绿。
- **临时绕过**（不想改代码时）：把 `001_schema.sql` 里的中文 ENUM 全改成英文成员名，
  并同步改 `utils`/`api` 里所有中文常量——**不推荐**，全项目几十处中文字面量都要改。

### P0-2 鉴权依赖用同步函数写 ContextVar，导致全站 401（**已修复**）

- **现象**：`auth.enabled=false` 时也返回 `401 当前请求未经过鉴权`，`/docs` 里点任何接口都 401。
- **根因**：路由函数签名已锁定（没有 `user` 参数），当前用户只能通过 `ContextVar` 传给路由体。
  但 Starlette 把**同步**依赖丢进线程池执行，线程拿到的是上下文的*副本*，
  在依赖里 `set()` 的值不会回传到请求主上下文 → 路由体 `current_user()` 读到 `None`。
- **修复（已落地）**：把 `app/api/deps.py::get_current_user` 改成 `async def`，
  依赖跑在事件循环的请求上下文里，`set()` 才能被子线程中的路由体看见。
  代码里已加注释说明「别改回同步」。
- **回归验证**：`pytest tests/integration/test_chat_api.py -v`（需 MySQL）。

### P1-1 进程内向量索引只在启动时加载一次，`close()` 还会把内存索引写回磁盘

- **证据**：同进程内先建容器（此时索引目录为空）→ 再跑 `build_index` 写入 3 条向量 →
  进程内检索仍为 0 条；进程结束时 `close()` 把**空索引** persist 回磁盘，
  磁盘上的 `ids.json` 从 `[1,2,3]` 变成 `[]`。
- **影响**：① 发布/重建后不重启服务检索不到新内容；② 极端情况下会把磁盘索引清空。
- **修复建议**：

  ```python
  # app/core/container.py → close()
  # 只关闭连接与文件句柄，不要 persist 内存索引
  def close(self) -> None:
      ...
      # 删除 self._vector_repo.persist()（如有）
  ```

  再加一个显式重载入口（供发布流程调用）：

  ```python
  # AppContainer
  def reload_index(self) -> int:
      """重建后热加载磁盘索引，返回向量条数。"""
      self._vector_repo.load()
      return self._vector_repo.count()
  ```

  `KnowledgeBuildService.rebuild_index` 结尾调用 `container.reload_index()`
  （注意：服务层拿不到 container，可让 `ChatService/RetrievalService` 在检测到
  `_last_degraded` 时重建一次实例，或由 `api/v1/documents.py` 的 reindex 接口负责）。
- **临时绕过**：重建索引后**重启服务**（README 演示流程已按此写）。

### P1-2 `hash` 嵌入 + τ=0.62 组合下，演示很容易全程拒答

- **证据**：3 条真实中文切片，问「什么是黑盒测试？」：
  向量原始相似度仅 `0.4111 / 0.1471 / 0.0612`，`min_score=0.15` 过滤后只剩 1 条；
  重排后 `max_score=0.70`、`relevant_count=1`，因「相关片段 ≥2」仍判拒答。
- **根因**：① 特征哈希是**字面**相似度，同义改写的召回极弱；
  ② `rerank` 公式 `0.6×字符覆盖率 + 0.4×归一化融合分` 对疑问句里的「什么/是/？」也计入覆盖率分母，
  天然压低分数；③ τ=0.62 是按**真实嵌入模型 + 3000 字上下文**标定的经验值。
- **修复建议**（三选一，按投入排序）：
  1. **换嵌入**：`embedding.provider: bge` + `bge-small-zh-v1.5`（CPU 可跑，首次约 100MB），
     余弦一般能到 0.6~0.8；
  2. **调阈值**：把 `retrieval.tau` 降到 `0.45`，`min_relevant_count` 保持 2
     （用 `scripts/eval_retrieval.py` 在真实语料上刷一遍，取「作答率 60%~80% 且无胡编」的点）；
  3. **改重排口径**：覆盖率计算前先剔除停用词与疑问词
     （`什么是/有哪些/怎么/为什么/？`），分母只留实词。
- **验证方法**：改完跑一次 `python scripts/eval_retrieval.py --questions eval_questions.json`，
  对比 `answer_rate` 与 `refuse_rate`，不要只看单条。

### P2-1 `ChunkRepository.mark_indexed` 后内存对象 `vector_id` 仍是 `None`

- **原因**：`update(...).values(vector_id=Chunk.id)` 是列到列赋值，ORM 无法把结果同步回内存实体。
  库里是 `1`，内存里是 `None`。同会话内若立刻读 `chunk.vector_id` 会拿到旧值。
- **建议**：方法末尾加 `self._session.expire_all()`（或显式 `expire_on_commit` + `refresh`），
  或在 docstring 里明确「调用方需自行 expire」。测试已用 `expire_all()` 做了正确断言。

### P2-2 `scripts/build_index.py` 打印后端名少了括号

- **现象**：`后端 <bound method VectorRepository.backend_name of ...>`。
- **修复**：`{vector_repo.backend_name}` → `{vector_repo.backend_name()}`（**已修**）。

### P2-3 健康检查路径容易找错

- **现象**：访问 `/health` 返回 404。
- **原因**：健康检查挂在 `/api/v1` 前缀下，实际是 `/api/v1/health`。
- **修复**：已在本文档统一写成 `/api/v1/health`；如需根路径探针，可在 `main.py` 里加一个
  `@app.get("/health")` 的别名转发。

### P2-4 `AssessmentService.dashboard()` 的 `top_unanswered_questions` 恒为空

- **原因**：该服务没注入 `message_repo`，签名锁定不能加依赖，只能留 `TODO`。
- **建议**：新增一个只读的 `AnalyticsService`（注入 `message_repo` + `assessment_repo`）专门做统计，
  路由层同时调两个服务再合并结果。

### P2-5 `db/engine.init_schema` 用分号切分 SQL

- **原因**：按 `;` 切分语句，遇到注释里带分号会切坏。
- **建议**：换成 `sqlparse.split()`，或把 `001_schema.sql` 里的注释统一改成 `--` 行注释且不含分号。

---

## 9. KUState 知识单元状态机

```
候选 --整批提交--> 待审核 --教师通过--> 已发布 --教师确认--> 已失效 --> 归档
                     |                    ^
                     +--退回(必填理由)---> 候选
```

- 候选→待审核必须**整批**提交，避免章节结构断裂；
- 退回必须记录理由（`reject_reason`），发布时自动清空；
- 已发布→已失效**必须教师确认**，系统只提示不自动下线；
- 归档是终态，只能由管理员在库层面恢复。

---

## 10. 目录速览

```
se-qa/
├── app/
│   ├── api/v1/         auth documents knowledge chat citations kg assessment health
│   ├── core/           config container exceptions logging security
│   ├── models/         enums.py orm/ schemas/ llm/ embedding/ vector/
│   ├── repositories/   interfaces.py + base.py + 11 个具体仓库
│   ├── services/       chat retrieval generation knowledge_build assessment
│   ├── utils/          pdf_parser text_cleaner text_splitter anchor
│   ├── db/             engine.py sql/001_schema.sql
│   └── main.py         应用装配（CORS / 路由 / 生命周期 / 异常处理）
├── scripts/            init_db build_index seed_demo eval_retrieval
├── tests/              conftest.py unit/ integration/
├── data/               pdfs/ index/ logs/（运行时生成，勿提交）
├── config.yaml         唯一配置
├── requirements.txt    依赖清单
└── run.py              启动入口
```

---

## 11. 版本记录

| 版本 | 内容 |
|---|---|
| v0.1 | 规划书：目录树 / requirements / config / MySQL DDL / 任务拆分 |
| v0.2 | 空骨架：99 个 py，439 个函数体全 `pass` |
| v0.3 | 数据层：11 个仓库 + engine，81 个方法 |
| v0.4 | 检索服务：三路召回 + RRF + 去重 + 降级 |
| v0.5 | 问答编排：阈值分流 / 引用装配 / SSE / 超时降级 |
| v0.6 | 知识构建：解析 / 切片 / 审核 / 发布 / 索引别名切换 |
| v1.0 | 其余模块补全（core / models / api / main / scripts）+ 单元测试 62 项 + 本文档 |

---

## 12. 网页界面（v1.1 自研前端）

不引 CDN、不用构建工具，纯 `HTML + CSS + 原生 JS`，静态文件由 FastAPI 直接托管，离线可用。

| 地址 | 页面 | 用到的真实接口 |
|---|---|---|
| `http://127.0.0.1:8000/` | 自动跳转登录页 | — |
| `/ui/index.html` | 登录（学生 / 教师 / 管理员分段，记住账号） | `POST /auth/login` |
| `#/chat` | 智能问答：气泡问答 + 右侧引用来源 + “查看原文” + 有用/无用反馈 | `POST /chat`(SSE)、`GET /citations/{id}`、`POST /messages/{id}/feedback` |
| `#/sessions` | 历史会话：继续对话 / 新建 / 删除 | `GET|POST /sessions`、`DELETE /sessions/{id}` |
| `#/quiz` | 在线测评：抽简答题 → 作答 → 提交看分；页面下方「我的答卷」显示历史记录与批改状态 | `GET /assessment/questions`、`POST /assessment/submit`、`GET /assessment/my-answers` |
| `#/dashboard` | 学情看板：薄弱知识点 / 掌握度 / 错题本（教师看课程维度，学生只看自己） | `GET /assessment/dashboard|mastery|wrong` |
| `#/answers` | 答卷批改（教师）：待批改队列 → 逐条打分/写批语 → 批改后自动更新学生掌握度；支持一键自动批改 | `GET /assessment/pending`、`POST /assessment/{id}/grade`、`POST /assessment/auto-grade` |
| `#/documents` | 课件资料（三种角色都能进）：查看原文（浏览器内直接读 PDF，可跳页码）/ 下载（PPT 类优先下原件 pptx）/ 详情；上传解析、改信息、重建索引、删除只对教师显示 | `GET /documents`、`GET /documents/{id}/file`、`POST|PATCH|DELETE /documents`、`/{id}/task`、`/{id}/reindex` |
| `#/review` | 知识单元审核：5 种状态 tabs、通过/驳回、置失效/归档、提交审核、发布、回滚、人工修正 | `GET /knowledge/units`、`POST /units/review|state|publish|submit`、`/units/rollback`、`PATCH /units/{id}` |
| `#/kg` | 知识图谱（MySQL 两表模拟）：按文档查子图 / 重建图谱 / 按节点查邻域 | `GET /kg/subgraph|nodes/{id}|neighbors`、`POST /kg/build` |
| `#/users` | 用户与角色管理（仅管理员）：4 统计卡 + 列表 + 新增/编辑/重置密码/停用 | `GET|POST /users`、`/users/stats`、`PATCH /users/{id}`、`/{id}/reset-password` |
| `/docs` | Swagger 接口文档（调试用，保留） | — |

> 界面上的每个按钮都对应一个真实存在的后端接口，没有“点了没反应”的占位按钮；
> 后端没有对应字段的展示项（如“最近登录”“提交人”“我的收藏”）一律不做。

文件位置：`app/static/`（`index.html` 登录页、`console.html` 控制台外壳、`css/base.css` 设计令牌、
`css/login.css`、`css/console.css`、`js/api.js` 请求与 SSE 封装、`js/login.js`、`js/console.js`）。

后端为前端新增（均为新增，不改既有签名）：`app/api/v1/users.py`、`app/services/user_service.py`、
`app/models/schemas/user.py`、`UserRepository` 4 个方法、`container.user_service()`，
以及 `main.py` 里 `/ui` 静态挂载 + `/` 重定向。

界面截图：`文档/界面截图_登录页.png`、`文档/界面截图_智能问答.png`。
| v1.1 | 自研前端：登录页 + 控制台（问答 / 审核 / 用户管理），新增 users 接口与 /ui 静态托管 |

