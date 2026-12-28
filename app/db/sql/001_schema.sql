-- ============================================================
-- SE-QA 建库建表脚本 001_schema.sql   MySQL 8.0
-- 执行：mysql -uroot -p < 001_schema.sql  或  python scripts/init_db.py
-- 约定：utf8mb4 / InnoDB；逻辑删除用状态字段；时间统一 DATETIME（东八区）
-- ============================================================

CREATE DATABASE IF NOT EXISTS se_qa
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_0900_ai_ci;
USE se_qa;

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- 1. 用户表
CREATE TABLE IF NOT EXISTS users (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  username      VARCHAR(64)     NOT NULL                COMMENT '登录名/学号',
  password_hash VARCHAR(128)    NOT NULL                COMMENT 'bcrypt 哈希',
  display_name  VARCHAR(64)     DEFAULT NULL,
  role          ENUM('学生','教师','助教','管理员') NOT NULL DEFAULT '学生',
  dept          VARCHAR(80)     DEFAULT NULL,
  course_scope  JSON            DEFAULT NULL            COMMENT '可访问课程/班级列表',
  is_active     TINYINT(1)      NOT NULL DEFAULT 1,
  created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

-- 2. 课程文档表（PDF 原件在本地磁盘，替代 MinIO）
CREATE TABLE IF NOT EXISTS documents (
  id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  title         VARCHAR(200)    NOT NULL,
  doc_type      ENUM('教材','课件','实验指导','试题','模板','字幕') NOT NULL DEFAULT '课件',
  semester      VARCHAR(16)     NOT NULL DEFAULT '2026-2027-1',
  version       INT UNSIGNED    NOT NULL DEFAULT 1,
  filename      VARCHAR(255)    NOT NULL,
  file_path     VARCHAR(500)    NOT NULL                COMMENT '本地路径 ./data/pdfs/xxx.pdf',
  checksum      CHAR(64)        NOT NULL                COMMENT 'SHA-256，用于去重',
  file_size     INT UNSIGNED    NOT NULL DEFAULT 0,
  page_count    INT UNSIGNED    NOT NULL DEFAULT 0,
  course_id     VARCHAR(32)     DEFAULT NULL            COMMENT '课程标识，决定检索范围',
  status        ENUM('已上传','解析中','已解析','解析失败') NOT NULL DEFAULT '已上传',
  error_msg     VARCHAR(500)    DEFAULT NULL,
  chunk_count   INT UNSIGNED    NOT NULL DEFAULT 0,
  uploader_id   BIGINT UNSIGNED DEFAULT NULL,
  created_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_documents_checksum (checksum),
  KEY idx_documents_status (status),
  KEY idx_documents_course (course_id),
  CONSTRAINT fk_documents_uploader FOREIGN KEY (uploader_id)
    REFERENCES users (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课程文档表';

-- 3. 知识单元表（状态五态：候选/待审核/已发布/已失效/归档）
CREATE TABLE IF NOT EXISTS knowledge_units (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  document_id       BIGINT UNSIGNED NOT NULL,
  parent_id         BIGINT UNSIGNED DEFAULT NULL        COMMENT '自引用，支持章节树',
  chapter           VARCHAR(120)    DEFAULT NULL        COMMENT '所属章',
  section           VARCHAR(120)    DEFAULT NULL        COMMENT '所属节',
  name              VARCHAR(120)    NOT NULL            COMMENT '单元名称，如「用例图」',
  level             TINYINT UNSIGNED NOT NULL DEFAULT 4 COMMENT '课程/章/节/单元 1~5 级',
  summary           VARCHAR(500)    DEFAULT NULL,
  page_no           INT UNSIGNED    NOT NULL DEFAULT 0  COMMENT '原文起始页码',
  anchor            VARCHAR(64)     DEFAULT NULL        COMMENT '锚点：页码+段落序号+文本指纹',
  state             ENUM('候选','待审核','已发布','已失效','归档') NOT NULL DEFAULT '候选',
  element_score     DECIMAL(3,2)    NOT NULL DEFAULT 0  COMMENT '要素完整度 0~1，低于 0.6 提示补全',
  reject_reason     VARCHAR(300)    DEFAULT NULL        COMMENT '退回理由，退回必填',
  reviewer_id       BIGINT UNSIGNED DEFAULT NULL,
  reviewed_at       DATETIME        DEFAULT NULL,
  order_no          INT UNSIGNED    NOT NULL DEFAULT 0,
  source            ENUM('rule','llm','manual') NOT NULL DEFAULT 'rule',
  created_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_ku_document (document_id, order_no),
  KEY idx_ku_state (state),
  KEY idx_ku_parent (parent_id),
  FULLTEXT KEY ftx_ku_name (name, summary) WITH PARSER ngram,
  CONSTRAINT fk_ku_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE,
  CONSTRAINT fk_ku_parent FOREIGN KEY (parent_id)
    REFERENCES knowledge_units (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识单元表（KUState 五态）';

-- 4. 切片表（检索最小单位，id 同时作为 FAISS 向量 id）
CREATE TABLE IF NOT EXISTS chunks (
  id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  document_id        BIGINT UNSIGNED NOT NULL,
  knowledge_unit_id  BIGINT UNSIGNED DEFAULT NULL,
  seq                SMALLINT UNSIGNED NOT NULL DEFAULT 0 COMMENT '单元内片段序号',
  content            TEXT            NOT NULL,
  char_count         SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  page_no            INT UNSIGNED    DEFAULT NULL,
  anchor             VARCHAR(64)     DEFAULT NULL,
  start_offset       INT UNSIGNED    DEFAULT NULL,
  end_offset         INT UNSIGNED    DEFAULT NULL,
  vector_id          BIGINT UNSIGNED DEFAULT NULL        COMMENT '向量库 id，本项目 = chunks.id',
  is_indexed         TINYINT(1)      NOT NULL DEFAULT 0,
  created_at         DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_chunks_doc_seq (document_id, seq),
  KEY idx_chunks_ku (knowledge_unit_id),
  KEY idx_chunks_indexed (is_indexed),
  FULLTEXT KEY ftx_chunks_content (content) WITH PARSER ngram,
  CONSTRAINT fk_chunks_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE,
  CONSTRAINT fk_chunks_ku FOREIGN KEY (knowledge_unit_id)
    REFERENCES knowledge_units (id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='切片表';

-- 5. 会话表
CREATE TABLE IF NOT EXISTS sessions (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  title          VARCHAR(200)    NOT NULL DEFAULT '新会话',
  course_id      VARCHAR(32)     DEFAULT NULL,
  turn_count     SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  is_deleted     TINYINT(1)      NOT NULL DEFAULT 0,
  last_active_at DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  created_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_sessions_user (user_id, last_active_at),
  CONSTRAINT fk_sessions_user FOREIGN KEY (user_id)
    REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='会话表';

-- 6. 消息表（四态：生成中/已完成/已失败/已中止）
CREATE TABLE IF NOT EXISTS messages (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  session_id     BIGINT UNSIGNED NOT NULL,
  role           ENUM('system','user','assistant') NOT NULL,
  content        MEDIUMTEXT      NOT NULL,
  status         ENUM('生成中','已完成','已失败','已中止') NOT NULL DEFAULT '已完成',
  max_score      DECIMAL(4,3)    DEFAULT NULL,
  token_in       INT UNSIGNED    DEFAULT NULL,
  token_out      INT UNSIGNED    DEFAULT NULL,
  latency_ms     INT UNSIGNED    DEFAULT NULL,
  retrieve_ms    INT UNSIGNED    DEFAULT NULL,
  model_name     VARCHAR(80)     DEFAULT NULL,
  feedback       TINYINT         DEFAULT NULL,
  created_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_messages_session (session_id, id),
  CONSTRAINT fk_messages_session FOREIGN KEY (session_id)
    REFERENCES sessions (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息表';

-- 7. 引用表（答案 → 片段 → 知识单元 的可追溯链）
CREATE TABLE IF NOT EXISTS citations (
  id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  message_id   BIGINT UNSIGNED NOT NULL,
  chunk_id     BIGINT UNSIGNED NOT NULL,
  knowledge_unit_id BIGINT UNSIGNED DEFAULT NULL,
  document_id  BIGINT UNSIGNED NOT NULL,
  rank_no      TINYINT UNSIGNED NOT NULL DEFAULT 1    COMMENT '展示角标 [1][2]',
  score        DECIMAL(6,4)   NOT NULL DEFAULT 0,
  quote        VARCHAR(500)   DEFAULT NULL,
  page_no      INT UNSIGNED   DEFAULT NULL,
  anchor       VARCHAR(64)    DEFAULT NULL,
  created_at   DATETIME       NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_citations_msg_rank (message_id, rank_no),
  KEY idx_citations_chunk (chunk_id),
  CONSTRAINT fk_citations_message FOREIGN KEY (message_id)
    REFERENCES messages (id) ON DELETE CASCADE,
  CONSTRAINT fk_citations_chunk FOREIGN KEY (chunk_id)
    REFERENCES chunks (id) ON DELETE CASCADE,
  CONSTRAINT fk_citations_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='引用溯源表';

-- 8. 图谱节点（MySQL 表模拟 Neo4j）
CREATE TABLE IF NOT EXISTS kg_nodes (
  id                BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  name              VARCHAR(200)    NOT NULL,
  node_type         ENUM('课程','章','节','知识单元','要素','术语') NOT NULL DEFAULT '知识单元',
  document_id       BIGINT UNSIGNED DEFAULT NULL,
  knowledge_unit_id BIGINT UNSIGNED DEFAULT NULL,
  props             JSON            DEFAULT NULL,
  degree            INT UNSIGNED    NOT NULL DEFAULT 0,
  created_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_kg_nodes_name_type (name, node_type),
  KEY idx_kg_nodes_doc (document_id),
  CONSTRAINT fk_kg_nodes_document FOREIGN KEY (document_id)
    REFERENCES documents (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱节点（Neo4j 简化替代）';

-- 9. 图谱关系边
CREATE TABLE IF NOT EXISTS kg_edges (
  id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  source_id   BIGINT UNSIGNED NOT NULL,
  target_id   BIGINT UNSIGNED NOT NULL,
  relation    ENUM('先修','包含','属于','对比','易混','示例','相关') NOT NULL DEFAULT '相关',
  weight      DECIMAL(4,2)    NOT NULL DEFAULT 1.00,
  evidence    VARCHAR(300)    DEFAULT NULL,
  chunk_id    BIGINT UNSIGNED DEFAULT NULL,
  created_at  DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  UNIQUE KEY uk_kg_edges_triple (source_id, target_id, relation),
  KEY idx_kg_edges_source (source_id),
  KEY idx_kg_edges_target (target_id),
  CONSTRAINT fk_kg_edges_source FOREIGN KEY (source_id) REFERENCES kg_nodes (id) ON DELETE CASCADE,
  CONSTRAINT fk_kg_edges_target FOREIGN KEY (target_id) REFERENCES kg_nodes (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='图谱关系边（Neo4j 简化替代）';

-- 10. 测评记录表（学情与测评服务）
CREATE TABLE IF NOT EXISTS assessments (
  id             BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id        BIGINT UNSIGNED NOT NULL,
  knowledge_unit_id BIGINT UNSIGNED NOT NULL,
  question_type  ENUM('选择','简答','案例分析','UML设计') NOT NULL DEFAULT '简答',
  question       TEXT            NOT NULL           COMMENT '题干快照',
  answer         TEXT            DEFAULT NULL,
  score          DECIMAL(5,2)    NOT NULL DEFAULT 0,
  max_score      DECIMAL(5,2)    NOT NULL DEFAULT 10,
  comment        TEXT            DEFAULT NULL       COMMENT '批改意见，须引用评分要点',
  status         ENUM('待批改','已批改') NOT NULL DEFAULT '已批改',
  created_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id),
  KEY idx_assess_user (user_id, created_at),
  KEY idx_assess_unit (knowledge_unit_id),
  CONSTRAINT fk_assess_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_assess_unit FOREIGN KEY (knowledge_unit_id)
    REFERENCES knowledge_units (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='测评记录表';

-- 11. 掌握度表（指数滑动平均 α=0.3）
CREATE TABLE IF NOT EXISTS mastery (
  user_id           BIGINT UNSIGNED NOT NULL,
  knowledge_unit_id BIGINT UNSIGNED NOT NULL,
  value             DECIMAL(4,3)    NOT NULL DEFAULT 0,
  attempts          INT UNSIGNED    NOT NULL DEFAULT 0,
  correct           INT UNSIGNED    NOT NULL DEFAULT 0,
  updated_at        DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, knowledge_unit_id),
  CONSTRAINT fk_mastery_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_mastery_unit FOREIGN KEY (knowledge_unit_id)
    REFERENCES knowledge_units (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识单元掌握度表';

SET FOREIGN_KEY_CHECKS = 1;
