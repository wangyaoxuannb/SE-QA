# SE-QA 软件工程课程知识库问答系统 · 项目规划书

> 文档版本：v1.0（仅规划，不含业务实现代码）
> 技术栈：Python 3.10 + FastAPI + Pydantic v2 + MySQL 8.0 + FAISS-cpu（可选 Redis）
> 交付形态：单机原型，无 Docker，Windows 笔记本可跑
> 状态：**等待确认 → 确认后生成空代码骨架（仅签名 + TODO）**

---

## 一、项目定位与范围

### 1.1 目标
把《软件工程》课程课件（PDF）变成可检索、可溯源问答的知识库：学生提问 → 系统检索课件片段 → 大模型基于片段作答 → 回答下方给出「来自哪份课件第几页」的引用。

### 1.2 功能范围（MVP，7 个能力）

| 编号 | 能力 | 说明 |
|---|---|---|
| F1 | 课件管理 | PDF 上传、列表、解析状态、删除 |
| F2 | 知识单元抽取 | 按章节/标题把文档切成「知识点」，可人工修正标题 |
| F3 | 切片与索引 | 文本切片 + 向量化 + FAISS 落盘，支持全量重建 |
| F4 | 混合检索 | 向量召回 + 关键词召回（MySQL FULLTEXT/jieba+BM25）融合 |
| F5 | RAG 问答 | 基于检索片段生成答案，SSE 流式输出，支持多轮会话 |
| F6 | 引用溯源 | 每条回答挂 1~5 条引用（文档名 + 页码 + 原文片段 + 相似度） |
| F7 | 知识点图谱 | 用 MySQL 两张表模拟节点与关系，支持「查邻居/前置知识」 |

### 1.3 明确不做（写进答辩 PPT 的「范围外」）
多租户、文件对象存储、OCR 扫描件识别、模型微调、分布式部署、多模态（图片/表格理解）。

---

## 二、四层架构与依赖规则

```
┌───────────────────────────────────────────────┐
│ 应用层 app/api        HTTP 协议适配：路由/校验/鉴权/响应    │
├───────────────────────────────────────────────┤
│ 服务层 app/services   业务编排：事务边界、流程串联、降级策略  │
├───────────────────────────────────────────────┤
│ 模型层 app/models     Pydantic DTO + ORM 实体 + 外部模型适配 │
├───────────────────────────────────────────────┤
│ 数据层 app/repositories  Repository：唯一可写 SQL/操作存储处 │
└───────────────────────────────────────────────┘
        ↓ 依赖方向单向向下，禁止反向 import
```

**四条硬约束（评分点，写进代码审查清单）**

1. `services/` 里**出现 `select(`、`session.execute`、`pymysql`、`faiss.` 即为违规**——只能调 `repositories/` 暴露的方法。
2. `api/` 不写业务判断（除了参数校验与权限判断），不 import `models/orm`。
3. `repositories/` 不认识 HTTP，也不写业务流程，只做「单表/单存储的增删改查 + 转换」。
4. 跨仓库的事务由**服务层**开启（一个请求一个 `Session`，通过 FastAPI 依赖注入传递）。

**依赖倒置**：`services` 只依赖 `repositories/interfaces.py` 里的抽象（Protocol），具体实现由 `core/container.py` 按 `config.yaml` 装配 → 换 FAISS 为 numpy 兜底、换内存缓存为 Redis，业务代码零改动。

---

## 三、项目目录树（每个文件写明用途）

```
se-qa/
├─ app/
│  ├─ __init__.py
│  ├─ main.py                           # FastAPI 应用入口：创建 app、CORS、全局异常、路由挂载、启动自检（建表/加载索引）
│  │
│  ├─ api/                              # 【应用层】只做协议适配，薄壳
│  │  ├─ __init__.py
│  │  ├─ deps.py                        # 依赖注入：get_db / get_current_user / 各 service 单例
│  │  └─ v1/
│  │     ├─ __init__.py
│  │     ├─ router.py                   # 汇总子路由，统一前缀 /api/v1
│  │     ├─ auth.py                     # 注册、登录、刷新 token
│  │     ├─ documents.py                # F1：上传/列表/详情/解析重试/删除
│  │     ├─ knowledge.py                # F2：知识点列表、章节树、标题修正
│  │     ├─ chat.py                     # F5：建会话、提问（SSE 流式）、历史消息、会话删除
│  │     ├─ citations.py                # F6：查询引用、👍/👎 反馈
│  │     ├─ kg.py                       # F7：节点查询、邻居、前置知识链、子图（给前端画图用）
│  │     └─ health.py                   # 健康检查：MySQL / FAISS / 缓存 / LLM 连通性
│  │
│  ├─ services/                         # 【服务层】业务编排层，禁止 SQL
│  │  ├─ __init__.py
│  │  ├─ ingest_service.py              # F1-F3 主干：落盘→解析→知识点→切片→向量化→写库→写索引（含失败回滚与状态机）
│  │  ├─ retrieval_service.py           # F4：双路召回 → 分数归一化 → 加权融合 → 阈值/去重 → TopK
│  │  ├─ rag_service.py                 # F5：Prompt 模板组装、上下文预算裁剪、LLM 调用、流式转发、超时降级
│  │  ├─ citation_service.py            # F6：引用抽取（从检索结果回填）、去重、落库、展示格式
│  │  ├─ session_service.py             # F5：会话管理、多轮上下文窗口裁剪（只带最近 N 轮 + 摘要）
│  │  ├─ kg_service.py                  # F7：从知识点抽关系（规则/LLM 二选一）、写节点边、查询封装
│  │  ├─ cache_service.py               # 缓存抽象：MemoryTTLCache / RedisCache 双实现 + 命中率统计
│  │  └─ user_service.py                # 注册登录、密码哈希、token 签发
│  │
│  ├─ models/                           # 【模型层】数据结构 + 外部能力适配器
│  │  ├─ __init__.py
│  │  ├─ orm/                           # SQLAlchemy 2.0 实体，与表一一对应
│  │  │  ├─ base.py                     # Base、时间戳混入、公共列
│  │  │  ├─ user.py                     # users
│  │  │  ├─ document.py                 # documents
│  │  │  ├─ knowledge_unit.py           # knowledge_units
│  │  │  ├─ chunk.py                    # chunks
│  │  │  ├─ session.py                  # sessions
│  │  │  ├─ message.py                  # messages
│  │  │  ├─ citation.py                 # citations
│  │  │  ├─ kg_node.py                  # kg_nodes（图谱节点模拟）
│  │  │  └─ kg_edge.py                  # kg_edges（图谱关系模拟）
│  │  ├─ schemas/                       # Pydantic v2 DTO（请求/响应分离，不暴露 ORM）
│  │  │  ├─ common.py                   # 统一响应体 ApiResponse、分页 PageMeta、错误码枚举
│  │  │  ├─ auth.py  document.py  knowledge.py  chat.py  citation.py  kg.py
│  │  ├─ llm/                           # LLM 适配器：统一接口 chat() / chat_stream()
│  │  │  ├─ base.py                     # 抽象基类 + ChatMessage + LLMResult（含 token/latency）
│  │  │  ├─ mock_llm.py                 # 离线兜底：抽取式假回答，无 key 也能答辩演示
│  │  │  └─ openai_compatible.py        # 兼容 OpenAI 协议（豆包/DeepSeek/本地 vLLM 共用）
│  │  ├─ embedding/                     # 向量化适配器：embed_texts() / dim
│  │  │  ├─ base.py
│  │  │  ├─ hash_embedding.py           # 零依赖 TF-IDF/特征哈希向量（默认，低配机不下载模型）
│  │  │  └─ bge_embedding.py            # sentence-transformers + bge-small-zh（可选，效果更好）
│  │  ├─ vector/                        # 向量索引适配器：add / search / persist / rebuild
│  │  │  ├─ base.py
│  │  │  ├─ faiss_store.py              # FAISS-cpu IndexFlatIP + 自增 id 映射 + .index 落盘
│  │  │  └─ numpy_store.py              # 纯 numpy 余弦暴力检索（faiss 装不上时一键切换）
│  │  └─ rerank/
│  │     └─ simple_rerank.py            # 轻量重排：关键词覆盖率 + 位置加权（不引入 cross-encoder 模型）
│  │
│  ├─ repositories/                     # 【数据层】Repository 仓库模式
│  │  ├─ __init__.py
│  │  ├─ interfaces.py                  # 各仓库抽象协议（服务层只依赖本文件）
│  │  ├─ base.py                        # BaseRepository[T]：get/get_many/list_page/add/update/delete/count
│  │  ├─ document_repo.py               # documents 表 + 按 hash 去重 + 状态流转
│  │  ├─ knowledge_unit_repo.py         # knowledge_units 表 + 按文档取章节目录
│  │  ├─ chunk_repo.py                  # chunks 表 + 关键词检索（FULLTEXT/LIKE）+ 批量按 id 取回
│  │  ├─ session_repo.py                # sessions 表 + 按用户列会话
│  │  ├─ message_repo.py                # messages 表 + 取最近 N 轮 + 批量写
│  │  ├─ citation_repo.py               # citations 表 + 按 message 取引用
│  │  ├─ user_repo.py                   # users 表 + 按 username 查
│  │  ├─ kg_repo.py                     # kg_nodes/kg_edges + 邻居/多跳/子图查询（递归 CTE 或两次查询）
│  │  └─ vector_repo.py                 # 向量层仓库：包装 models/vector，负责 chunk_id ↔ 向量 id 映射与持久化
│  │
│  ├─ core/
│  │  ├─ config.py                      # 读 config.yaml + ${ENV} 替换 + 环境变量覆盖，pydantic-settings 校验
│  │  ├─ container.py                   # 手写 DI 容器：按配置装配 embedding/vector/llm/cache/repositories（原型版替代 dependency-injector）
│  │  ├─ logging.py                     # 结构化日志（请求 id、耗时、检索命中数）
│  │  ├─ exceptions.py                  # BizError 体系（NotFound/Conflict/Upstream）+ 全局异常处理器
│  │  └─ security.py                    # bcrypt 密码哈希、JWT 签发与校验
│  │
│  ├─ db/
│  │  ├─ engine.py                      # create_engine + SessionLocal + get_db 依赖
│  │  └─ sql/
│  │     └─ 001_schema.sql              # 建库建表脚本（见第六节，脚本与文档保持同源）
│  │
│  └─ utils/
│     ├─ pdf_parser.py                  # pypdf 逐页抽文本，保留页码/段落顺序
│     ├─ text_cleaner.py                # 去页眉页脚、连字符、多余空白、全角半角归一
│     ├─ text_splitter.py               # 中文友好切片：优先句号/分号/换行，chunk_size + overlap，保留 page/offset
│     └─ timer.py                       # 计时装饰器（写 latency_ms）
│
├─ scripts/
│  ├─ init_db.py                        # 建库 + 执行 001_schema.sql（幂等）
│  ├─ build_index.py                    # 全量重建 FAISS 索引并落盘
│  ├─ seed_demo.py                      # 灌演示数据：2 门课 / 3 份课件 / 知识点 / 图谱关系
│  └─ eval_retrieval.py                 # 30 条问题的小评测：Recall@5、引用命中率、平均耗时
│
├─ tests/
│  ├─ conftest.py                       # 测试用 SQLite 内存库 + 假 LLM/假 Embedding 夹具
│  ├─ unit/
│  │  ├─ test_text_splitter.py          # 切片边界、overlap、页码保留
│  │  ├─ test_hash_embedding.py         # 向量维度/归一化/相似度单调性
│  │  └─ test_retrieval_fusion.py       # 融合打分与阈值过滤
│  ├─ integration/
│  │  ├─ test_repositories.py           # 每个仓库的 CRUD 与分页
│  │  ├─ test_documents_api.py          # 上传→解析→索引状态机
│  │  └─ test_chat_api.py               # 提问→流式→引用落库
│  └─ fixtures/                         # 小样本 PDF、期望输出 json
│
├─ data/                                # 运行期数据（.gitignore，仅保留 .gitkeep）
│  ├─ pdfs/                             # 课件原始 PDF
│  ├─ index/                            # faiss.index + id_map.json
│  ├─ logs/
│  └─ tmp/                              # 上传临时文件
│
├─ docs/
│  ├─ 架构说明.md                        # 分层图 + 调用链 + 违规判定规则
│  ├─ 数据库设计.md                      # 表结构、ER 图、索引说明
│  ├─ API文档.md                         # 由 /docs 导出的接口清单
│  └─ 答辩要点.md                        # 设计取舍、原型 vs 生产对照
│
├─ config.yaml                          # 唯一配置文件（见第五节）
├─ requirements.txt                     # 依赖清单（见第四节）
├─ .env.example                         # API Key 等敏感项样例（真实值只进 .env）
├─ .gitignore
├─ run.py                               # python run.py 启动 uvicorn
└─ README.md                            # 10 分钟跑起来：建库→装依赖→灌数据→启动
```

> 说明：未采用 `alembic` 迁移（原型期用单份 SQL + 幂等脚本）；未建 `frontend/`（见第十节确认项 Q1）。

---

## 四、requirements.txt

```txt
# ---------- Web 框架 ----------
fastapi==0.115.6
uvicorn[standard]==0.32.1
python-multipart==0.0.17          # 文件上传
pydantic==2.9.2
pydantic-settings==2.6.1
PyYAML==6.0.2

# ---------- 数据库 ----------
SQLAlchemy==2.0.36
PyMySQL==1.1.1
cryptography==43.0.3              # MySQL8 caching_sha2_password 认证需要

# ---------- 向量检索（CPU 版） ----------
faiss-cpu==1.9.0.post1            # 装不上时改用 numpy 兜底实现，代码无需改动
numpy==1.26.4                     # 与 faiss-cpu 预编译包 ABI 兼容，勿升 2.x

# ---------- 中文检索 ----------
jieba==0.42.1                     # 中文分词，喂 BM25/关键词召回

# ---------- 文档解析 ----------
pypdf==5.1.0

# ---------- 鉴权 ----------
python-jose[cryptography]==3.3.0
passlib[bcrypt]==1.7.4
bcrypt==4.0.1                     # 锁定版本，规避 passlib 与 bcrypt 4.1+ 的兼容告警

# ---------- HTTP 客户端（调 LLM API） ----------
httpx==0.27.2

# ---------- 测试 ----------
pytest==8.3.3
pytest-asyncio==0.24.0

# ================= 以下为可选，按需解注释 =================
# rank-bm25==0.2.2                # 更强关键词召回；默认用 MySQL FULLTEXT + jieba 代替
# redis==5.1.1                    # 有 Redis 时启用 RedisCache，否则用内存字典
# sentence-transformers==3.2.1    # + torch（约 2GB），启用 bge-small-zh 真实语义向量
# openai==1.55.0                  # 若不想裸写 httpx 调 OpenAI 兼容协议
# onnxruntime==1.20.0             # 想用 ONNX 版 embedding 时
```

**依赖安装说明（写进 README）**
- 内存 8G 以下：只装「必需」，`embedding.provider: hash`、`vector.backend: numpy` 也能跑通全流程，索引 1000 个 chunk 内无压力。
- `faiss-cpu` 在部分 Windows + 非官方 Python 发行版上装不上 → 规划里已设计 `numpy_store.py` 兜底，切换只改 `config.yaml`。

---

## 五、config.yaml

```yaml
# ============================================================
# SE-QA 唯一配置文件
# 优先级：环境变量 > 本文件 > 代码默认值
# 环境变量写法：SEQA__DATABASE__URL=...（双下划线表示层级），API Key 一律走环境变量
# ============================================================

app:
  name: "SE-QA 软件工程课程知识库问答"
  env: "dev"                      # dev / demo / prod
  debug: true
  version: "0.1.0"
  cors_origins:                   # 前端联调地址
    - "http://localhost:5173"
    - "http://127.0.0.1:5173"

server:
  host: "127.0.0.1"
  port: 8000
  reload: true                    # dev 热重载；demo 时关掉
  request_timeout: 60             # 秒

database:
  url: "mysql+pymysql://root:123456@127.0.0.1:3306/se_qa?charset=utf8mb4"
  echo: false                     # 调 SQL 时开 true
  pool_size: 5                    # 笔记本单机，别开大
  max_overflow: 5
  pool_recycle: 3600
  pool_pre_ping: true

pdf:
  storage_dir: "./data/pdfs"      # 原型：本地磁盘（生产：对象存储 S3/MinIO）
  max_size_mb: 50
  allow_ext: [".pdf"]

chunking:
  chunk_size: 500                 # 目标字符数（中文按字算）
  overlap: 80                     # 相邻切片重叠，避免语义割裂
  min_chunk_len: 60               # 过短切片丢弃（多为页眉页脚）
  split_separators: ["\n\n", "\n", "。", "；", "！", "？", "，"]

embedding:
  provider: "hash"                # hash（默认，零下载）| bge（需 sentence-transformers）
  dim: 512                        # hash: 特征哈希维度；bge-small-zh: 512
  batch_size: 32
  normalize: true                 # L2 归一化，配合内积=余弦

vector:
  backend: "faiss"                # faiss | numpy（低配兜底）
  index_dir: "./data/index"
  index_type: "flat_ip"           # 小规模用暴力检索，千级 chunk 亚毫秒
  metric: "cosine"
  top_k: 8                        # 向量路召回数
  min_score: 0.15                 # 低于此分视为无关，直接丢弃

retrieval:
  mode: "hybrid"                  # vector | keyword | hybrid
  keyword_top_k: 8                # 关键词路召回数
  fusion: "weighted"              # weighted（加权和）| rrf（倒数排名融合）
  weight_vector: 0.6
  weight_keyword: 0.4
  final_top_k: 5                  # 送进 Prompt 的片段数
  max_context_chars: 3000         # 上下文预算，超了按分数截断
  dedup_iou_threshold: 0.8        # 相邻切片去重

llm:
  provider: "mock"                # mock（离线抽取式，答辩保底）| openai_compatible
  model: "doubao-seed-1.6"        # 或 deepseek-chat / qwen-plus / 本地 vLLM 模型名
  base_url: "https://ark.cn-beijing.volces.com/api/v3"
  api_key_env: "LLM_API_KEY"      # 只从环境变量读，绝不写进本文件
  temperature: 0.2                # 知识问答要稳，别放飞
  max_tokens: 1024
  timeout: 45
  stream: true
  system_prompt_file: "./app/services/prompts/system_zh.txt"

session:
  max_history_turns: 6            # 多轮上下文只带最近 6 轮，控制 token
  max_sessions_per_user: 100

cache:
  backend: "memory"               # memory（dict + TTL）| redis
  default_ttl: 300                # 秒；缓存「问题→检索结果」与热门回答
  redis:
    host: "127.0.0.1"
    port: 6379
    db: 0
    password: null
    max_connections: 10

kg:
  enabled: true
  build_mode: "rule"              # rule（正则+词表，零成本）| llm（效果更好，慢且费 token）
  max_hops: 2                     # 多跳查询上限
  max_nodes_per_query: 50

auth:
  enabled: true                   # demo 可关，关掉时全部请求视为 demo 用户
  secret_key_env: "JWT_SECRET"
  algorithm: "HS256"
  access_token_expire_minutes: 720
  allow_register: true

logging:
  level: "INFO"
  dir: "./data/logs"
  json_format: false
  slow_query_ms: 1000
```

---

## 六、MySQL 核心建表 SQL

> 约定：`utf8mb4_0900_ai_ci`、InnoDB、`BIGINT UNSIGNED` 主键、时间戳统一 `DATETIME`；外键 `ON DELETE CASCADE` 便于删课件时级联清理。**图谱两张表放在最后，标注为「Neo4j 模拟替代」。**

```sql
-- ============================================================
-- SE-QA 建库建表脚本  001_schema.sql   MySQL 8.0
-- 执行：mysql -uroot -p < 001_schema.sql   或  python scripts/init_db.py
-- ============================================================

CREATE DATABASE IF NOT EXISTS se_qa
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;
USE se_qa;

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- ------------------------------------------------------------
-- 1. users 用户表（原型只有学生/教师/管理员三类角色）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  username      VARCHAR(64)     NOT NULL                COMMENT '登录名',
  password_hash VARCHAR(128)    NOT NULL                COMMENT 'bcrypt 哈希，绝不存明文',
  display_name  VARCHAR(64)     DEFAULT NULL            COMMENT '展示名',
  role          ENUM('student','teacher','admin') NOT NULL DEFAULT 'student',
  is_active     TINYINT(1)      NOT NULL DEFAULT 1,
  created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

-- ------------------------------------------------------------
-- 2. documents 课件文档表（一份 PDF 一行）
--    file_path 存本地相对路径，原型替代 MinIO/S3
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS documents (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  title         VARCHAR(200)    NOT NULL                COMMENT '展示标题，默认取文件名',
  filename      VARCHAR(255)    NOT NULL                COMMENT '原始文件名',
  file_path     VARCHAR(500)    NOT NULL                COMMENT '本地磁盘路径 data/pdfs/xxx.pdf',
  file_hash     CHAR(64)        NOT NULL                COMMENT 'SHA-256，用于秒传/去重',
  file_size     INT UNSIGNED    NOT NULL DEFAULT 0      COMMENT '字节',
  page_count    INT UNSIGNED    NOT NULL DEFAULT 0,
  course_name   VARCHAR(100)    DEFAULT NULL            COMMENT '所属课程，如「软件工程」',
  status        ENUM('uploaded','parsing','parsed','indexing','indexed','failed')
                                NOT NULL DEFAULT 'uploaded' COMMENT '处理状态机',
  error_msg     VARCHAR(500)    DEFAULT NULL            COMMENT '失败原因，给前端展示',
  chunk_count   INT UNSIGNED    NOT NULL DEFAULT 0,
  uploader_id   BIGINT UNSIGNED DEFAULT NULL,
  created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_documents_hash (file_hash)              COMMENT '同一文件不重复入库',
  KEY idx_documents_status (status),
  KEY idx_documents_course (course_name),
  CONSTRAINT fk_documents_uploader FOREIGN KEY (uploader_id)
    REFERENCES users (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课件文档表（PDF 原件在本地磁盘）';

-- ------------------------------------------------------------
-- 3. knowledge_units 知识单元表（章节/知识点，图谱节点的业务锚点）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS knowledge_units (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  document_id       BIGINT UNSIGNED NOT NULL,
  parent_id         BIGINT UNSIGNED DEFAULT NULL        COMMENT '自引用，支持章节树',
  title             VARCHAR(200)    NOT NULL            COMMENT '知识点标题，如「用例图」',
  summary           VARCHAR(500)    DEFAULT NULL        COMMENT '一句话摘要',
  page_start        INT UNSIGNED    DEFAULT NULL,
  page_end          INT UNSIGNED    DEFAULT NULL,
  order_no          INT UNSIGNED    NOT NULL DEFAULT 0  COMMENT '文档内顺序',
  source            ENUM('rule','llm','manual') NOT NULL DEFAULT 'rule' COMMENT '抽取方式',
  created_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_ku_document (document_id, order_no),
  KEY idx_ku_parent (parent_id),
  CONSTRAINT fk_ku_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE,
  CONSTRAINT fk_ku_parent FOREIGN KEY (parent_id)
    REFERENCES knowledge_units (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识单元/章节知识点';

-- ------------------------------------------------------------
-- 4. chunks 切片表（检索的最小单位，id 同时作为 FAISS 向量 id）
--    向量本身不进 MySQL，只存映射，正文留在库里便于引用展示
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chunks (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  document_id        BIGINT UNSIGNED NOT NULL,
  knowledge_unit_id  BIGINT UNSIGNED DEFAULT NULL,
  chunk_index        INT UNSIGNED    NOT NULL           COMMENT '文档内第几片，从 0 开始',
  content            TEXT            NOT NULL           COMMENT '切片原文',
  char_count         SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  page_no            INT UNSIGNED    DEFAULT NULL       COMMENT '起始页码，引用溯源用',
  start_offset       INT UNSIGNED    DEFAULT NULL       COMMENT '文档内字符偏移',
  end_offset         INT UNSIGNED    DEFAULT NULL,
  vector_id          BIGINT UNSIGNED DEFAULT NULL       COMMENT '向量库 id；本项目=chunks.id，FAISS 为 flat 索引',
  is_indexed         TINYINT(1)      NOT NULL DEFAULT 0 COMMENT '是否已进 FAISS，重建索引用',
  created_at         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_chunks_doc_idx (document_id, chunk_index),
  KEY idx_chunks_ku (knowledge_unit_id),
  KEY idx_chunks_indexed (is_indexed),
  FULLTEXT KEY ftx_chunks_content (content) WITH PARSER ngram   COMMENT '中文关键词召回（ngram 分词）',
  CONSTRAINT fk_chunks_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE,
  CONSTRAINT fk_chunks_ku FOREIGN KEY (knowledge_unit_id)
    REFERENCES knowledge_units (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='文本切片表（向量在 FAISS，此处存正文与映射）';

-- ------------------------------------------------------------
-- 5. sessions 会话表
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id     BIGINT UNSIGNED NOT NULL,
  title       VARCHAR(200)    NOT NULL DEFAULT '新会话' COMMENT '取首问前 30 字自动生成',
  course_name VARCHAR(100)    DEFAULT NULL            COMMENT '会话级过滤：只在某课程内检索',
  msg_count   INT UNSIGNED    NOT NULL DEFAULT 0,
  is_deleted  TINYINT(1)      NOT NULL DEFAULT 0      COMMENT '软删除，答辩演示可恢复',
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_sessions_user (user_id, updated_at DESC),
  CONSTRAINT fk_sessions_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='问答会话表';

-- ------------------------------------------------------------
-- 6. messages 消息表（一轮问答两行：user + assistant）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS messages (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_id  BIGINT UNSIGNED NOT NULL,
  role        ENUM('system','user','assistant') NOT NULL,
  content     MEDIUMTEXT      NOT NULL,
  token_in    INT UNSIGNED    DEFAULT NULL            COMMENT 'prompt token 数（估算）',
  token_out   INT UNSIGNED    DEFAULT NULL            COMMENT '回答 token 数',
  latency_ms  INT UNSIGNED    DEFAULT NULL            COMMENT '端到端耗时，性能对比用',
  model_name  VARCHAR(80)     DEFAULT NULL            COMMENT '实际使用的模型，便于换模型对比',
  retrieve_ms INT UNSIGNED    DEFAULT NULL            COMMENT '检索耗时，与生成耗时分离统计',
  feedback    TINYINT         DEFAULT NULL            COMMENT '1 有用 / -1 无用 / NULL 未评',
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_messages_session (session_id, id),
  CONSTRAINT fk_messages_session FOREIGN KEY (session_id)
    REFERENCES sessions (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话消息表';

-- ------------------------------------------------------------
-- 7. citations 引用表（回答 → 切片，多对一）
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS citations (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  message_id   BIGINT UNSIGNED NOT NULL               COMMENT '指向 assistant 消息',
  chunk_id     BIGINT UNSIGNED NOT NULL,
  document_id  BIGINT UNSIGNED NOT NULL               COMMENT '冗余字段，列表页免 join',
  rank_no      TINYINT UNSIGNED NOT NULL DEFAULT 1    COMMENT '展示序号 [1][2]',
  score        DECIMAL(6,4)   NOT NULL DEFAULT 0      COMMENT '融合后得分',
  quote        VARCHAR(500)   DEFAULT NULL            COMMENT '截取的原文片段，前端高亮',
  page_no      INT UNSIGNED   DEFAULT NULL,
  created_at   DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_citations_msg_rank (message_id, rank_no),
  KEY idx_citations_chunk (chunk_id),
  KEY idx_citations_document (document_id),
  CONSTRAINT fk_citations_message FOREIGN KEY (message_id)
    REFERENCES messages (id) ON DELETE CASCADE,
  CONSTRAINT fk_citations_chunk FOREIGN KEY (chunk_id)
    REFERENCES chunks (id) ON DELETE CASCADE,
  CONSTRAINT fk_citations_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='回答引用溯源表';

-- ============================================================
-- 以下两张表：用 MySQL 表模拟知识图谱，替代 Neo4j（明确标注的简化）
-- 图算法（多跳、最短路）在服务层用 2 次 SQL + 内存邻接表实现，规模 < 1 万节点足够
-- ============================================================

-- 8. kg_nodes 图谱节点（概念/章节/方法/术语）
CREATE TABLE IF NOT EXISTS kg_nodes (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  name               VARCHAR(200)    NOT NULL,
  node_type          ENUM('concept','chapter','method','tool','term') NOT NULL DEFAULT 'concept',
  document_id        BIGINT UNSIGNED DEFAULT NULL     COMMENT '来源文档，便于按课程出图',
  knowledge_unit_id  BIGINT UNSIGNED DEFAULT NULL     COMMENT '与业务知识点对齐',
  props              JSON            DEFAULT NULL     COMMENT '扩展属性：别名、定义、页码、重要度',
  degree             INT UNSIGNED    NOT NULL DEFAULT 0 COMMENT '冗余度数，前端控制节点大小',
  created_at         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_kg_nodes_name_type (name, node_type),
  KEY idx_kg_nodes_doc (document_id),
  KEY idx_kg_nodes_type (node_type),
  CONSTRAINT fk_kg_nodes_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱节点（Neo4j 简化替代）';

-- 9. kg_edges 图谱关系边
CREATE TABLE IF NOT EXISTS kg_edges (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source_id   BIGINT UNSIGNED NOT NULL,
  target_id   BIGINT UNSIGNED NOT NULL,
  relation    ENUM('belongs_to','prerequisite','related_to','part_of','example_of')
                              NOT NULL DEFAULT 'related_to',
  weight      DECIMAL(4,2)    NOT NULL DEFAULT 1.00   COMMENT '关系强度 0~1，用于排序',
  evidence    VARCHAR(300)    DEFAULT NULL            COMMENT '支撑该关系的原文片段',
  chunk_id    BIGINT UNSIGNED DEFAULT NULL            COMMENT '证据来源切片，可点击回原文',
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_kg_edges_triple (source_id, target_id, relation),
  KEY idx_kg_edges_source (source_id),
  KEY idx_kg_edges_target (target_id),
  CONSTRAINT fk_kg_edges_source FOREIGN KEY (source_id)
    REFERENCES kg_nodes (id) ON DELETE CASCADE,
  CONSTRAINT fk_kg_edges_target FOREIGN KEY (target_id)
    REFERENCES kg_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱关系边（Neo4j 简化替代）';

SET FOREIGN_KEY_CHECKS = 1;
```

**设计说明（答辩用）**
- `chunks.id` 直接充当 FAISS 的向量 id（`IndexIDMap`），检索回来能立刻回表取正文与页码，避免两套 id 映射。
- `FULLTEXT ... WITH PARSER ngram` 是 MySQL 原生中文全文索引，替代 Elasticsearch，够用且零额外进程。
- 图谱的 `degree` 冗余字段把「算度数」从每次 N 次查询降为一次更新，原型期就用这种朴素优化。
- 所有 `ENUM` 都对应代码里的 Python `Enum`，Pydantic 校验层与 DB 层双重约束。

---

## 七、接口与仓库方法清单（骨架生成的依据）

### 7.1 HTTP 接口（/api/v1）

| 方法 | 路径 | 用途 | 所属层入口 |
|---|---|---|---|
| POST | `/auth/register` | 注册 | user_service |
| POST | `/auth/login` | 登录发 token | user_service |
| POST | `/documents` | 上传 PDF（multipart） | ingest_service |
| GET | `/documents` | 分页列表 + 状态 | document_repo via service |
| POST | `/documents/{id}/reindex` | 失败重试/重建 | ingest_service |
| DELETE | `/documents/{id}` | 删文档（级联切片/引用） | ingest_service |
| GET | `/knowledge/units` | 按文档列知识点树 | knowledge service |
| PATCH | `/knowledge/units/{id}` | 人工修正标题 | knowledge service |
| POST | `/sessions` | 建会话 | session_service |
| GET | `/sessions` | 我的会话列表 | session_service |
| POST | `/chat/ask` | 提问（`stream=true` 走 SSE） | rag_service |
| GET | `/sessions/{id}/messages` | 历史消息 | session_service |
| GET | `/messages/{id}/citations` | 引用列表 | citation_service |
| POST | `/messages/{id}/feedback` | 👍/👎 | session_service |
| GET | `/kg/nodes/{id}` | 节点详情 | kg_service |
| GET | `/kg/neighbors?node_id=&relation=&hops=` | 邻居/多跳 | kg_service |
| GET | `/kg/subgraph?document_id=&limit=` | 前端画图数据 | kg_service |
| GET | `/health` | 依赖自检 | — |

### 7.2 Repository 方法契约（服务层唯一可用入口）

| 仓库 | 关键方法 | 备注 |
|---|---|---|
| `DocumentRepository` | `get(id)` `list_page(page,size,filters)` `get_by_hash(h)` `add(doc)` `update_status(id,status,err=None)` `delete(id)` | 状态机在此收敛 |
| `KnowledgeUnitRepository` | `bulk_add(units)` `list_by_document(doc_id)` `update_title(id,title)` | 树形由服务层组装 |
| `ChunkRepository` | `bulk_add(chunks)` `list_by_document(doc_id)` `get_many(ids)` `keyword_search(q, top_k)` `mark_indexed(ids)` | FULLTEXT/LIKE 二选一 |
| `SessionRepository` | `create(user_id,title)` `list_by_user` `soft_delete(id)` `touch(id)` | |
| `MessageRepository` | `add(msg)` `list_recent(session_id, turns)` `list_page(session_id)` `set_feedback(id,v)` | |
| `CitationRepository` | `bulk_add(cits)` `list_by_message(msg_id)` | |
| `UserRepository` | `get_by_username` `add` | |
| `KgRepository` | `upsert_nodes(nodes)` `upsert_edges(edges)` `get_node(id)` `neighbors(node_id,relation,hops)` `subgraph(doc_id,limit)` | 多跳用递归 CTE 或两次查询 |
| `VectorRepository` | `add(ids, vectors)` `search(vector, top_k)` `persist()` `load()` `rebuild(all_chunks)` | 包装 `models/vector`，服务层不碰 faiss API |

---

## 八、【课程作业原型】vs【工业生产版本】对照表

| 组件 | 课程作业原型（本项目实现） | 工业生产版本（只写进文档，不实现） |
|---|---|---|
| 向量库 | **FAISS-cpu + IndexFlatIP 本地文件**，单机、无服务、重建需全量 | Milvus / Qdrant / pgvector 集群，支持增量 upsert、分片、副本 |
| 关系库 | **MySQL 8.0 单实例**，手写 SQL + SQLAlchemy | MySQL 主从 + 读写分离 + 分库分表；或 PostgreSQL |
| 缓存 | **内存字典 + TTL**（`cache.backend: memory`），进程重启即失效 | Redis Cluster / 阿里云 Redis，多级缓存 + 热点预热 |
| 知识图谱 | **MySQL 两张表 `kg_nodes`/`kg_edges`**，多跳靠递归 CTE | Neo4j / NebulaGraph，Cypher/Gremlin，图算法库（PageRank、社区发现） |
| 文件存储 | **本地磁盘 `data/pdfs/`** | MinIO / S3 / OSS，CDN 加速、生命周期策略 |
| 文档解析 | **pypdf 纯文本抽取**，不支持扫描件 | 版面分析 + OCR（PaddleOCR/Textract）+ 表格还原 + 图表理解 |
| 切片 | **字符长度 + 中文标点递归切分** | 语义切片（embedding 断点检测）+ 父子块（small-to-big）+ 上下文扩展 |
| Embedding | **特征哈希 / 可选 bge-small-zh（CPU）** | bge-m3 / GTE-large 部署在 GPU，批量异步化，带版本管理 |
| 检索 | **向量 + FULLTEXT 双路加权融合（或 RRF）** | 多路召回 + BM25 服务 + Learning-to-Rank 精排 + Query 改写/扩展 |
| 重排 | **关键词覆盖率 + 位置的朴素重排** | Cross-Encoder（bge-reranker）/ ColBERT 精排服务 |
| LLM | **OpenAI 兼容协议直连 API，或 mock 兜底** | 多模型路由、灰度、限流、成本核算、内容安全过滤、失败自动切换 |
| 任务编排 | **同步 + FastAPI `BackgroundTasks`**，状态机落库 | Celery / Kafka + 独立 worker，任务可重试、可观测、幂等 |
| 鉴权 | **JWT + bcrypt，单角色体系** | OAuth2/OIDC 单点登录、RBAC + 数据权限、审计日志 |
| 部署 | **`python run.py` 单进程，无 Docker** | Docker + K8s、CI/CD、蓝绿发布、Prometheus + Grafana + 链路追踪 |
| 可观测 | **结构化日志 + latency/命中率打点** | OpenTelemetry 全链路、指标看板、告警、离线评测流水线 |
| 测试 | **pytest：切片/仓库/两个主流程集成测试** | 契约测试、压测（Locust）、RAG 自动化评测集（忠实度/召回/答案相关性） |

> 答辩一句话总结：**本项目把「分布式组件的复杂度」换成「单机可跑的实现 + 清晰的替换边界」**，每一处简化都通过 `interfaces.py` + `container.py` 收敛，换生产组件时只改装配，不改业务。

---

## 九、开发任务拆分清单

> 共 7 个阶段，预计 10~14 个工作日（业余时间按 2.5 周算）。**每阶段有可演示的产出，避免最后一次性联调。**

### M0 环境与骨架（0.5 天）
- [ ] 创建 venv（Python 3.10）、`pip install -r requirements.txt`
- [ ] 落地目录树 + 所有 `__init__.py` + 仅含 `raise NotImplementedError` 的空函数骨架
- [ ] `core/config.py` 打通 config.yaml + 环境变量覆盖；`/health` 返回版本与各依赖状态
- [ ] **验收**：`python run.py` → 打开 `http://127.0.0.1:8000/docs` 看到全部接口（返回 501 也行）

### M1 数据层 Repository（2 天）
- [ ] `scripts/init_db.py` 建库建表，MySQL 里能看到 9 张表
- [ ] `db/engine.py` + `BaseRepository` + 7 个业务仓库 + `KgRepository`
- [ ] `interfaces.py` 定义协议，`test_repositories.py` 每个仓库至少 3 条用例（增/查/删）
- [ ] **验收**：pytest 全绿；服务层尚未实现，仓库已被单测直接驱动

### M2 模型层与适配器（2 天）
- [ ] 全部 Pydantic schema（请求/响应/统一响应体/分页）
- [ ] `hash_embedding` + `faiss_store` + `numpy_store`：同一组向量两种后端检索结果一致
- [ ] `mock_llm`（抽取式）+ `openai_compatible`（可切真实 API）
- [ ] `container.py` 按配置装配；改 `vector.backend` 不改一行业务代码
- [ ] **验收**：单测验证 embedding 归一化、FAISS 落盘再加载结果一致

### M3 文档入库流水线（2 天）
- [ ] `pdf_parser` → `text_cleaner` → `text_splitter`（保留页码/偏移）
- [ ] `ingest_service`：状态机 `uploaded→parsing→parsed→indexing→indexed`，失败置 `failed` 且写 `error_msg`
- [ ] 上传/列表/重试/删除接口 + `file_hash` 秒传去重
- [ ] `build_index.py` 全量重建脚本
- [ ] **验收**：上传 1 份 30 页课件，库里出现 N 条 chunk、`data/index/` 出现 faiss.index，`/documents` 显示 indexed

### M4 检索与 RAG 问答（2.5 天）
- [ ] `retrieval_service`：双路召回 + 归一化 + 加权/RRF 融合 + 阈值 + 去重
- [ ] `rag_service`：Prompt 模板（要求「只依据给定材料，无法回答就说不知道」）、上下文预算裁剪、SSE 流式
- [ ] `citation_service`：引用抽取落库、`[1][2]` 编号与正文对齐
- [ ] `session_service`：多轮上下文只带最近 6 轮
- [ ] **验收**：问「用例图和流程图的区别」→ 流式回答 + 至少 2 条引用带页码；关掉 LLM key 时 mock 仍能返回带引用的抽取式答案

### M5 知识图谱（1 天）
- [ ] `kg_service`：从 knowledge_units 抽节点（标题即概念）+ 规则抽边（`belongs_to` 章节归属、同章 `related_to`、标题含「前置/基础」→ `prerequisite`）
- [ ] 邻居/多跳/子图接口
- [ ] `seed_demo.py` 灌演示图谱（≥ 60 节点、≥ 100 边）
- [ ] **验收**：`/kg/subgraph?document_id=1` 返回 nodes+edges，可直接喂给 ECharts 力导向图

### M6 鉴权、缓存、前端与评测（1.5 天）
- [ ] JWT 登录注册；`auth.enabled: false` 时降级为 demo 用户
- [ ] `cache_service`：内存 TTL 缓存「问题→检索结果」，`/health` 暴露命中率
- [ ] 最小前端（单 HTML + fetch/EventSource）：上传页、问答页（含引用卡片）、图谱页
- [ ] `eval_retrieval.py`：30 条问题 → Recall@5 / 引用准确率 / P95 耗时，输出 markdown 表格进答辩 PPT
- [ ] **验收**：浏览器完整走通「上传 → 提问 → 看引用 → 看图谱」

### M7 文档与答辩（1 天）
- [ ] README 10 分钟跑通指南（含常见报错：faiss 装不上→切 numpy、MySQL8 认证报错→装 cryptography）
- [ ] `docs/`：架构说明（含分层违规判定）、数据库设计（ER 图）、API 文档
- [ ] 答辩 PPT：痛点 → 架构 → 演示 → 评测数据 → 原型/生产对照 → 不足与改进
- [ ] **验收**：换一台干净笔记本按 README 能跑起来

### 风险与对策
| 风险 | 概率 | 对策（已内置） |
|---|---|---|
| faiss-cpu 装不上 | 中 | `numpy_store` 兜底，改一行配置 |
| LLM API 无额度/断网 | 高 | `mock_llm` 抽取式回答，答辩不翻车 |
| 中文全文索引不生效 | 中 | 降级为 `LIKE %kw%` + jieba 关键词打分 |
| 课件是扫描版无文本层 | 中 | 入库时检测「抽取字符数/页 < 50」→ 状态 `failed`，提示换文本版 PDF |
| 8G 内存跑 embedding 模型 OOM | 中 | 默认 `hash` 向量，bge 仅作可选增强 |

---

## 十、待你确认的 5 项（确认后我生成空代码骨架）

| 编号 | 待确认 | 我的建议 |
|---|---|---|
| Q1 | 是否需要最小前端页面？ | **需要**（1 个 HTML 页面，上传+问答+引用卡片+图谱），答辩观感差异很大；若要纯后端则改为只出 `/docs` 演示脚本 |
| Q2 | LLM 走哪条路？ | 默认 `mock` 保证能跑，另留 `openai_compatible` 配置；你若有 API Key，答辩用真模型 |
| Q3 | Embedding 用哪种？ | 默认 `hash`（零下载、秒起），可选 `bge-small-zh` 提升效果——需确认笔记本能否接受 ~400MB 模型下载 |
| Q4 | 是否要登录鉴权？ | 建议保留但可开关（`auth.enabled`），演示时关掉少一步操作 |
| Q5 | 课件用哪门课的真实 PDF？ | 需要 2~3 份你手上的《软件工程》课件用于灌数据与评测；可先给 1 份 |

---

**下一步**：你回复「确认 + 上述 5 项的选项」→ 我按此规划生成完整空代码骨架（所有文件 + 类型标注 + docstring + `TODO` 标记 + 可运行的空实现），再进入 M1 逐个模块填充实现。
