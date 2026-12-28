# -*- coding: utf-8 -*-
"""
SE-QA 系统操作手册生成脚本（代码模式）。
读取 截图/ 目录下的网页截图，生成带分步说明与角色权限对照的 Word 手册。
运行：python 文档/gen_manual.py
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

# ── 路径 ──────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent
SHOT_DIR = BASE_DIR / "截图"
OUT_FILE = BASE_DIR / "SE-QA系统操作手册.docx"

# ── 字号/颜色常量 ────────────────────────────────────────────
CN_FONT = "微软雅黑"
EN_FONT = "Calibri"
BODY_SIZE = Pt(10.5)
H1_SIZE = Pt(16)
H2_SIZE = Pt(13)
H3_SIZE = Pt(11.5)
CAPTION_SIZE = Pt(9)
HEADER_FILL = "D9E2F3"


# ── 基础排版工具 ──────────────────────────────────────────────
def _set_run_font(run, size: Pt, bold: bool = False, color: RGBColor | None = None) -> None:
    """统一设置中英文 run 字体、字号、粗细、颜色。"""
    run.font.name = EN_FONT
    run.font.size = size
    run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color
    run._element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)


def add_body(doc: Document, text: str, size: Pt = BODY_SIZE, bold: bool = False,
             align: WD_ALIGN_PARAGRAPH | None = None) -> None:
    """添加一段正文。"""
    p = doc.add_paragraph()
    if align is not None:
        p.alignment = align
    run = p.add_run(text)
    _set_run_font(run, size, bold)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.line_spacing = 1.25


def add_bullets(doc: Document, items: list[str]) -> None:
    """添加无序列表。"""
    for item in items:
        p = doc.add_paragraph(style="List Bullet")
        run = p.add_run(item)
        _set_run_font(run, BODY_SIZE)
        p.paragraph_format.space_after = Pt(2)


def add_heading(doc: Document, text: str, level: int) -> None:
    """添加中文标题（覆盖默认西文字体）。"""
    h = doc.add_heading(level=level)
    run = h.add_run(text)
    size = {1: H1_SIZE, 2: H2_SIZE, 3: H3_SIZE}.get(level, H3_SIZE)
    _set_run_font(run, size, bold=True, color=RGBColor(0x1F, 0x38, 0x64))
    h.paragraph_format.space_before = Pt(10 if level == 1 else 8)
    h.paragraph_format.space_after = Pt(6)


def add_step(doc: Document, index: int, text: str) -> None:
    """添加有序操作步骤。"""
    p = doc.add_paragraph()
    run = p.add_run(f"步骤 {index}：")
    _set_run_font(run, BODY_SIZE, bold=True)
    run2 = p.add_run(text)
    _set_run_font(run2, BODY_SIZE)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.left_indent = Cm(0.4)


def add_image(doc: Document, file_name: str, caption: str) -> None:
    """插入截图并加图注；图片宽 12cm 居中。"""
    img_path = SHOT_DIR / file_name
    if not img_path.exists():
        add_body(doc, f"（截图缺失：{file_name}）", size=CAPTION_SIZE)
        return
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(str(img_path), width=Cm(12))
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    crun = cap.add_run(caption)
    _set_run_font(crun, CAPTION_SIZE, color=RGBColor(0x59, 0x59, 0x59))
    cap.paragraph_format.space_after = Pt(8)


def _shade_cell(cell, fill: str) -> None:
    """给表格单元格加底纹。"""
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.makeelement(qn("w:shd"), {qn("w:val"): "clear", qn("w:fill"): fill})
    tc_pr.append(shd)


def add_table(doc: Document, headers: list[str], rows: list[list[str]],
              col_widths: list[Cm] | None = None) -> None:
    """添加带表头底纹的网格表格。"""
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = table.rows[0].cells
    for i, text in enumerate(headers):
        hdr[i].text = ""
        run = hdr[i].paragraphs[0].add_run(text)
        _set_run_font(run, Pt(9.5), bold=True)
        _shade_cell(hdr[i], HEADER_FILL)
    for row in rows:
        cells = table.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ""
            run = cells[i].paragraphs[0].add_run(text)
            _set_run_font(run, Pt(9.5))
    if col_widths is not None:
        for r in table.rows:
            for i, w in enumerate(col_widths):
                r.cells[i].width = w
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


# ── 文档内容 ──────────────────────────────────────────────────
def build_document() -> None:
    doc = Document()

    # 正文默认样式
    normal = doc.styles["Normal"]
    normal.font.name = EN_FONT
    normal.font.size = BODY_SIZE
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)

    # 页边距
    for section in doc.sections:
        section.top_margin = Cm(2.2)
        section.bottom_margin = Cm(2.2)
        section.left_margin = Cm(2.4)
        section.right_margin = Cm(2.4)

    # ── 封面 ─────────────────────────────────────────────
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    trun = title.add_run("SE-QA 软件工程课程知识库问答系统")
    _set_run_font(trun, Pt(22), bold=True, color=RGBColor(0x1F, 0x38, 0x64))
    title.paragraph_format.space_before = Pt(60)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    srun = sub.add_run("操作手册（User Operation Manual）")
    _set_run_font(srun, Pt(15), bold=True)

    sub2 = doc.add_paragraph()
    sub2.alignment = WD_ALIGN_PARAGRAPH.CENTER
    s2run = sub2.add_run("面向学生 / 教师（助教）/ 管理员的分步使用指南")
    _set_run_font(s2run, Pt(11))

    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    mrun = meta.add_run("版本 0.1.0　｜　接口文档地址：http://127.0.0.1:8000/docs")
    _set_run_font(mrun, Pt(10), color=RGBColor(0x59, 0x59, 0x59))
    doc.add_page_break()

    # ── 一、系统简介 ──────────────────────────────────────
    add_heading(doc, "一、系统简介（Overview）", 1)

    add_heading(doc, "1.1 这是什么系统", 2)
    add_body(doc,
        "SE-QA 是本科《软件工程》课程作业原型：把课件（PDF）加工成可检索、可追溯、"
        "可审核的课程知识库。学生提问时系统先检索相关片段，再生成答案；答案必须带"
        "出处（文档、页码、原文锚点），检索依据不足时会拒答而不编造。")
    add_bullets(doc, [
        "问答（Q&A）：检索 + 生成，答案附带引用来源，支持流式输出。",
        "引用溯源（Citations）：可定位到具体文档、页码与原文片段。",
        "知识图谱（Knowledge Graph）：按章节、术语、要素组织知识点及关系。",
        "测评与学情（Assessment & Mastery）：抽题、提交答卷、错题本、掌握度与班级看板。",
    ])

    add_heading(doc, "1.2 运行环境与技术栈", 2)
    add_table(doc,
        ["项目", "选型 / 要求", "说明"],
        [
            ["编程语言", "Python 3.10+（实测 3.13 可运行）", "类型注解，本地单机运行"],
            ["Web 框架", "FastAPI + Pydantic v2", "提供 /docs 接口文档页面"],
            ["数据库", "MySQL 8.0", "11 张表，中文全文检索"],
            ["向量库", "FAISS-cpu", "单机文件索引，无需独立服务进程"],
            ["知识图谱", "MySQL 两表 + 递归查询", "简化替代 Neo4j"],
            ["部署方式", "python run.py 本地启动", "不使用 Docker，不对外暴露端口"],
        ],
        col_widths=[Cm(3.2), Cm(6.0), Cm(6.8)])

    add_heading(doc, "1.3 首次启动步骤", 2)
    add_body(doc, "在项目根目录（SE-QA课程作业系统）打开 PowerShell，按顺序执行：")
    add_step(doc, 1, "安装依赖：python -m pip install -r requirements.txt")
    add_step(doc, 2, "复制环境变量文件并按需修改：copy .env.example .env（至少填写 JWT_SECRET）。")
    add_step(doc, 3, "初始化数据库与管理员账号：python scripts/init_db.py")
    add_step(doc, 4, "灌入演示学生、教师账号与示例课件数据：python scripts/seed_demo.py")
    add_step(doc, 5, "启动服务：python run.py，终端提示“SE-QA 启动中 → http://127.0.0.1:8000/docs”。")
    add_step(doc, 6, "打开浏览器，访问 http://127.0.0.1:8000/docs 进入接口文档页面。")
    add_body(doc, "若 8000 端口被占用，可先设置环境变量再启动：$env:SEQA_PORT=8001，然后 python run.py。",
             size=Pt(9.5))

    add_heading(doc, "1.4 接口文档页面通用操作", 2)
    add_body(doc, "本系统没有独立的网页前端，所有功能都在 /docs 接口文档页面上操作。页面通用要素如下：")
    add_bullets(doc, [
        "分组（Tag）：页面按功能把接口分成“系统 / 鉴权 / 问答 / 知识库-文档 / 知识库-知识单元 / 引用溯源 / 知识图谱 / 测评与学情”等组。",
        "接口行：每一行显示请求方法（GET/POST/PATCH/DELETE）、路径和中文（English）名称，点击行首或标题即可展开面板。",
        "Try it out 按钮：展开面板后点击该按钮，进入可编辑状态，参数框与请求体变为可填写。",
        "Parameters（参数）：分为 path（路径）、query（查询）、header（请求头）三类，标 * 为必填。",
        "Request body（请求体）：POST / PATCH 接口需要填写的 JSON 内容，在文本框中编辑。",
        "Execute 按钮：填好参数后点击执行，下方 Responses 区返回结果（Response body）。",
        "authorization（请求头）：除注册、登录、健康检查外，其余接口都需要在该框填写登录令牌，详见第二章 2.4。",
    ])
    add_image(doc, "01_首页总览.png", "图 1-1　接口文档页面首页（标题、简介与功能分组）")

    # ── 二、账号、登录与授权 ──────────────────────────────
    add_heading(doc, "二、账号、登录与授权（Accounts, Login & Authorization）", 1)

    add_heading(doc, "2.1 角色与演示账号", 2)
    add_body(doc, "系统共四种角色：学生、教师、助教、管理员。下表为预置演示账号（密码仅用于本地演示）：")
    add_table(doc,
        ["角色", "登录名", "密码", "主要用途"],
        [
            ["学生（Student）", "demo", "demo123", "提问、会话、测评、查看引用与图谱"],
            ["教师（Teacher）", "teacher", "teacher123", "上传课件、维护知识单元、审核与发布"],
            ["管理员（Admin）", "admin", "admin123", "删除文档、状态迁移、发布、回滚、重建图谱"],
            ["助教（Assistant）", "—", "—", "权限与教师接近，可上传课件、修正与审核，不能删除文档/发布/回滚"],
        ],
        col_widths=[Cm(3.4), Cm(2.8), Cm(2.8), Cm(7.0)])
    add_body(doc, "角色权限的完整对照见第六章。", size=Pt(9.5))

    add_heading(doc, "2.2 注册账号（Register）", 2)
    add_step(doc, 1, "在“鉴权（Authentication）”分组中找到“POST /api/v1/auth/register 注册（Register）”，点击展开。")
    add_step(doc, 2, "点击 Try it out，在 Request body 文本框中填写账号信息（JSON）。")
    add_step(doc, 3, "核对字段后点击 Execute，Responses 区返回 200 即注册成功。")
    add_image(doc, "02_注册面板.png", "图 2-1　注册接口面板与请求体字段")
    add_body(doc, "注册请求体字段说明：")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["username", "string", "是", "登录名 / 学号，长度 3–64"],
            ["password", "string", "是", "密码，长度 6–64"],
            ["display_name", "string", "否", "展示姓名，最长 64 字符"],
            ["role", "枚举", "否", "学生 / 教师 / 助教 / 管理员，默认为学生"],
        ],
        col_widths=[Cm(3.4), Cm(2.2), Cm(2.0), Cm(8.4)])
    add_body(doc, "说明：课程原型默认开放注册；正式环境应由管理员审批后开通账号。", size=Pt(9.5))

    add_heading(doc, "2.3 登录（Login）", 2)
    add_step(doc, 1, "在“鉴权”分组中找到“POST /api/v1/auth/login 登录（Login）”，点击展开。")
    add_step(doc, 2, "点击 Try it out，在 Request body 中填写登录名与密码，例如学生账号：")
    add_image(doc, "04_登录填写面板.png", "图 2-2　登录面板：填写账号与密码")
    add_step(doc, 3, "点击 Execute，Responses 区出现 200 与访问令牌（access_token）即为登录成功。")
    add_image(doc, "03_登录成功响应.png", "图 2-3　登录成功响应：返回 access_token 与用户信息")
    add_body(doc, "登录成功返回字段说明：")
    add_table(doc,
        ["字段", "说明"],
        [
            ["access_token", "访问令牌，后续受保护接口需在 authorization 请求头中携带"],
            ["token_type", "令牌类型，固定为 bearer"],
            ["expires_in", "有效期秒数（本次演示为 28800 秒，即 8 小时）"],
            ["user", "当前用户信息：id、username、display_name、role、dept"],
        ],
        col_widths=[Cm(3.6), Cm(12.4)])

    add_heading(doc, "2.4 令牌授权（Authorization）", 2)
    add_body(doc, "除注册、登录和健康检查外，其余接口都需要携带登录令牌。操作方式：")
    add_step(doc, 1, "先按 2.3 登录，复制响应体中的 access_token 整段文本。")
    add_step(doc, 2, "展开需要调用的接口，点击 Try it out，在 Parameters 区找到 authorization（header）输入框。")
    add_step(doc, 3, "在框中填写：Bearer 空格 + 令牌，例如：Bearer demo.eyJzdWIiOiIy…（整段粘贴，不要漏掉开头的 Bearer）。")
    add_step(doc, 4, "点击 Execute，即可带令牌发起请求。")
    add_image(doc, "05_授权填写令牌.png", "图 2-4　在 authorization 请求头中填写令牌")
    add_body(doc, "若未填写令牌、令牌已过期或填写不完整，接口返回 401 与“未登录或缺少 Authorization: Bearer <token>”提示，如图 2-5。此时请重新登录并按上一步完整粘贴令牌。")
    add_image(doc, "05b_未授权报错示例.png", "图 2-5　未授权时的 401 响应示例")

    # ── 三、学生操作指南 ───────────────────────────────────
    add_heading(doc, "三、学生（Student）操作指南", 1)
    add_body(doc, "学生登录后可使用问答、会话管理、反馈、引用溯源、知识图谱与测评学情等全部只读与个人操作。")

    add_heading(doc, "3.1 提问问答（Ask Question）", 2)
    add_step(doc, 1, "在“问答（Q&A）”分组展开“POST /api/v1/chat 提问（支持流式）”。")
    add_step(doc, 2, "点击 Try it out，在 Request body 中填写问题。")
    add_step(doc, 3, "在 authorization 框填写令牌（见 2.4），点击 Execute。")
    add_step(doc, 4, "Responses 区查看答案、决策结果与引用列表。")
    add_image(doc, "06_提问面板.png", "图 3-1　提问接口面板与请求体")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["question", "string", "是", "问题文本，1–500 字"],
            ["session_id", "integer", "否", "所属会话；为空则自动新建会话"],
            ["course_id", "string", "否", "限定课程范围"],
            ["chapter", "string", "否", "限定章节范围"],
            ["stream", "boolean", "否", "是否流式输出，默认开启"],
        ],
        col_widths=[Cm(3.2), Cm(2.2), Cm(2.0), Cm(8.6)])
    add_body(doc, "返回结果要点：decision 表示编排结论——作答（ANSWER）、拒答（REFUSE）或降级（DEGRADED）；"
                  "citations 为答案附带的引用来源；max_score 为相关度最高分。")

    add_heading(doc, "3.2 会话管理（Sessions）", 2)
    add_body(doc, "一个会话对应一组连续对话，可新建、查看列表、查看历史消息或删除。")
    add_bullets(doc, [
        "新建会话：POST /api/v1/sessions，可传 course_id 与 title。",
        "会话列表：GET /api/v1/sessions，支持 page、size 分页，按最近活跃时间倒序。",
        "历史消息：GET /api/v1/sessions/{session_id}/messages，按会话查看问答记录。",
        "删除会话：DELETE /api/v1/sessions/{session_id}，删除后不可恢复。",
    ])
    add_image(doc, "07_会话列表面板.png", "图 3-2　我的会话列表（分页参数与令牌头）")
    add_image(doc, "08_历史消息面板.png", "图 3-3　历史消息：按会话查看问答记录")

    add_heading(doc, "3.3 答案反馈与中止生成（Feedback & Stop）", 2)
    add_body(doc, "对某条答案可反馈有用 / 无用；生成过程中也可中止。")
    add_bullets(doc, [
        "答案反馈：POST /api/v1/messages/{message_id}/feedback，message_id 在路径中。",
        "中止生成：POST /api/v1/messages/{message_id}/stop，停止当前回答的流式输出。",
    ])
    add_image(doc, "09_答案反馈面板.png", "图 3-4　答案反馈请求体")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["value", "1 / -1", "是", "1 表示有用，-1 表示无用"],
            ["comment", "string", "否", "补充留言，最长 200 字"],
        ],
        col_widths=[Cm(3.2), Cm(2.2), Cm(2.0), Cm(8.6)])

    add_heading(doc, "3.4 引用溯源（Citations）", 2)
    add_body(doc, "答案中的每个引用都可进一步查看出处：")
    add_bullets(doc, [
        "原文定位信息：GET /api/v1/citations/{citation_id}，返回文档与页码定位。",
        "引用详情：GET /api/v1/citations/{citation_id}/detail，返回标题、章节、页码、锚点、原文摘录与相关度。",
        "按消息查引用：GET /api/v1/citations，按 message_id 查询某条答案对应的全部引用。",
    ])
    add_image(doc, "10_引用详情面板.png", "图 3-5　引用详情返回字段")

    add_heading(doc, "3.5 知识图谱（Knowledge Graph）", 2)
    add_body(doc, "通过图谱查看知识点之间的组织与关联：")
    add_bullets(doc, [
        "节点详情：GET /api/v1/kg/nodes/{node_id}，查看单个节点信息。",
        "邻域查询：GET /api/v1/kg/neighbors，按 node_id、relation、hops 查相邻节点。",
        "子图：GET /api/v1/kg/subgraph，按文档 / 课程返回局部子图（节点 + 边）。",
    ])
    add_image(doc, "11_知识图谱子图面板.png", "图 3-6　知识图谱子图返回节点与关系")

    add_heading(doc, "3.6 测评与学情（Assessment & Mastery）", 2)
    add_body(doc, "学生可抽题作答、查看错题、掌握度与个人学情看板。")
    add_bullets(doc, [
        "抽题：GET /api/v1/assessment/questions，可按 unit_ids、count、question_type 筛选；题型含选择、简答、案例分析、UML 设计。",
        "提交答卷：POST /api/v1/assessment/submit，answers 为题目作答列表。",
        "错题本：GET /api/v1/assessment/wrong，查看历史答错的题目。",
        "掌握度：GET /api/v1/assessment/mastery，按知识点查看作答次数、答对次数与掌握度。",
        "学情看板：GET /api/v1/assessment/dashboard，学生视角查看本人薄弱知识点与未答题目。",
    ])
    add_image(doc, "12_抽题面板.png", "图 3-7　抽题参数与题型")
    add_image(doc, "13_学情看板面板.png", "图 3-8　学情看板返回结构")
    add_body(doc, "提交答卷请求体：answers 为数组，每项含 question_id（题号）与 answer（作答内容）。")

    # ── 四、教师 / 助教 ───────────────────────────────────
    add_heading(doc, "四、教师 / 助教（Teacher / Assistant）操作指南", 1)
    add_body(doc, "教师与助教在学生功能之外，可上传课件、维护知识单元、提交并参与审核。以下写操作均需携带教师 / 助教 / 管理员令牌。")

    add_heading(doc, "4.1 上传课件（Upload Courseware）", 2)
    add_step(doc, 1, "在“知识库-文档”分组展开“POST /api/v1/documents 上传课件”。")
    add_step(doc, 2, "点击 Try it out，选择本地课件文件，填写标题、文档类型、课程等表单字段。")
    add_step(doc, 3, "点击 Execute，系统保存文件、计算校验和去重、登记记录并触发解析。")
    add_image(doc, "14_上传课件面板.png", "图 4-1　上传课件接口面板")
    add_body(doc, "表单字段：title（标题）、doc_type（教材 / 课件 / 实验指导 / 试题 / 模板 / 字幕）、course_id（课程）。")

    add_heading(doc, "4.2 文档查看与元信息维护", 2)
    add_bullets(doc, [
        "文档列表：GET /api/v1/documents，支持 page、size、course_id、status 过滤。",
        "文档详情：GET /api/v1/documents/{document_id}。",
        "修改元信息：PATCH /api/v1/documents/{document_id}，仅教师 / 助教 / 管理员可用。",
        "解析进度：GET /api/v1/documents/{document_id}/task，查看切片解析状态。",
        "重建索引：POST /api/v1/documents/{document_id}/reindex，对已解析文档重建向量索引。",
    ])
    add_image(doc, "15_文档列表面板.png", "图 4-2　文档列表与分页参数")

    add_heading(doc, "4.3 知识单元查看与章节树", 2)
    add_bullets(doc, [
        "单元列表：GET /api/v1/knowledge/units，可按 document_id、state、page、size 过滤。",
        "章节树：GET /api/v1/knowledge/units/tree，按文档返回带 children 的层级树。",
    ])
    add_image(doc, "16_知识单元列表面板.png", "图 4-3　知识单元列表")
    add_image(doc, "17_章节树面板.png", "图 4-4　章节树返回结构")

    add_heading(doc, "4.4 人工修正单元（Manual Correction）", 2)
    add_body(doc, "对自动抽取的单元标题、摘要、章节归属可人工修正（PATCH /api/v1/knowledge/units/{unit_id}）。")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["name", "string", "否", "单元标题，最长 120 字"],
            ["summary", "string", "否", "单元摘要，最长 500 字"],
            ["chapter", "string", "否", "所属章节"],
            ["section", "string", "否", "所属小节"],
        ],
        col_widths=[Cm(3.2), Cm(2.2), Cm(2.0), Cm(8.6)])

    add_heading(doc, "4.5 提交审核（Submit for Review）", 2)
    add_body(doc, "POST /api/v1/knowledge/units/submit：按 document_id 把该文档下处于“候选”状态的单元整批提交为“待审核”。"
                  "单元状态流转：候选 → 待审核 → 已发布 / 已失效 / 归档。")

    add_heading(doc, "4.6 审核通过 / 退回（Review: Approve / Reject）", 2)
    add_step(doc, 1, "展开“POST /api/v1/knowledge/units/review 审核（通过/退回）”。")
    add_step(doc, 2, "点击 Try it out，在请求体中填写待审单元编号列表、是否通过、退回理由。")
    add_step(doc, 3, "点击 Execute 完成审核；退回时必须填写理由。")
    add_image(doc, "18_审核面板.png", "图 4-5　审核请求体：单元列表、通过标记与退回理由")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["unit_ids", "integer[]", "是", "待审单元编号列表，至少一项"],
            ["approve", "boolean", "是", "true 通过，false 退回"],
            ["reason", "string", "条件必填", "退回理由，退回时必填，最长 300 字"],
        ],
        col_widths=[Cm(3.0), Cm(2.4), Cm(2.2), Cm(8.4)])

    # ── 五、管理员操作指南 ─────────────────────────────────
    add_heading(doc, "五、管理员（Administrator）操作指南", 1)
    add_body(doc, "管理员在教师功能之外，负责文档删除、单元状态迁移、发布切换、版本回滚与图谱重建。"
                  "其中删除文档、状态迁移、发布、回滚、重建图谱仅对教师 / 管理员开放，助教不可用。")

    add_heading(doc, "5.1 删除文档（Delete Document）", 2)
    add_body(doc, "DELETE /api/v1/documents/{document_id}：删除文档并级联清理切片、引用、图谱节点与向量。")
    add_step(doc, 1, "展开删除文档接口，点击 Try it out。")
    add_step(doc, 2, "在 document_id（path）框填入要删除的文档编号，确认授权令牌已填写。")
    add_step(doc, 3, "点击 Execute；删除操作不可恢复，请先在文档列表中核对编号。")
    add_image(doc, "19_删除文档面板.png", "图 5-1　删除文档接口（含级联清理说明）")

    add_heading(doc, "5.2 显式状态迁移（State Transition）", 2)
    add_body(doc, "POST /api/v1/knowledge/units/state：把单元显式迁移到目标状态（如已发布 → 已失效需教师确认）。")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["unit_ids", "integer[]", "是", "待迁移单元编号列表，至少一项"],
            ["target_state", "枚举", "是", "候选 / 待审核 / 已发布 / 已失效 / 归档"],
            ["reason", "string", "否", "迁移原因"],
        ],
        col_widths=[Cm(3.2), Cm(2.4), Cm(2.0), Cm(8.4)])

    add_heading(doc, "5.3 发布并切换索引（Publish and Switch Index）", 2)
    add_body(doc, "POST /api/v1/knowledge/units/publish：整批发布单元，并把检索索引别名切换到新版本。")
    add_image(doc, "20_发布面板.png", "图 5-2　发布请求体与返回版本信息")
    add_table(doc,
        ["字段", "类型", "必填", "说明"],
        [
            ["unit_ids", "integer[]", "是", "待发布单元编号列表，至少一项"],
            ["version_note", "string", "否", "版本说明，最长 200 字"],
        ],
        col_widths=[Cm(3.2), Cm(2.2), Cm(2.0), Cm(8.6)])
    add_body(doc, "返回：version（新索引版本号，如 ku_v20261222）、published_count（发布数量）、switched（别名是否切换成功）。")

    add_heading(doc, "5.4 版本回滚（Version Rollback）", 2)
    add_body(doc, "POST /api/v1/knowledge/units/rollback：按目标索引版本号把检索别名切回旧版本。"
                  "参数 version（query）为目标版本号，如 ku_v20261201。")

    add_heading(doc, "5.5 重建知识图谱（Rebuild Graph）", 2)
    add_body(doc, "POST /api/v1/kg/build：根据已发布的知识单元重新抽取节点与关系，可按 document_id 限定范围。")
    add_image(doc, "21_重建图谱面板.png", "图 5-3　重建图谱接口")

    # ── 六、角色权限对照表 ───────────────────────────────
    add_heading(doc, "六、角色权限对照表（Permission Matrix）", 1)
    add_body(doc, "下表列出全部接口的可用角色。标记含义：● 可用；— 不可用；公开 = 无需登录即可调用。")

    # 权限分组：PUBLIC / ALL / TA / ADMIN_T
    matrix = [
        # 方法, 路径, 名称, 公开, 学生, 教师/助教/管理员, 教师/管理员
        ["GET", "/api/v1/health", "健康检查", "●", "—", "—", "—"],
        ["GET", "/api/v1/health/ready", "就绪探针", "●", "—", "—", "—"],
        ["GET", "/api/v1/health/metrics", "关键指标", "●", "—", "—", "—"],
        ["POST", "/api/v1/auth/register", "注册", "●", "—", "—", "—"],
        ["POST", "/api/v1/auth/login", "登录", "●", "—", "—", "—"],
        ["GET", "/api/v1/auth/me", "当前用户", "—", "●", "●", "●"],
        ["POST", "/api/v1/chat", "提问（支持流式）", "—", "●", "●", "●"],
        ["POST", "/api/v1/sessions", "新建会话", "—", "●", "●", "●"],
        ["GET", "/api/v1/sessions", "我的会话列表", "—", "●", "●", "●"],
        ["GET", "/api/v1/sessions/{id}/messages", "历史消息", "—", "●", "●", "●"],
        ["DELETE", "/api/v1/sessions/{id}", "删除会话", "—", "●", "●", "●"],
        ["POST", "/api/v1/messages/{id}/feedback", "答案反馈", "—", "●", "●", "●"],
        ["POST", "/api/v1/messages/{id}/stop", "中止生成", "—", "●", "●", "●"],
        ["POST", "/api/v1/documents", "上传课件", "—", "—", "●", "●"],
        ["GET", "/api/v1/documents", "文档列表", "—", "●", "●", "●"],
        ["GET", "/api/v1/documents/{id}", "文档详情", "—", "●", "●", "●"],
        ["PATCH", "/api/v1/documents/{id}", "修改文档元信息", "—", "—", "●", "●"],
        ["DELETE", "/api/v1/documents/{id}", "删除文档", "—", "—", "—", "●"],
        ["GET", "/api/v1/documents/{id}/task", "解析进度", "—", "●", "●", "●"],
        ["POST", "/api/v1/documents/{id}/reindex", "重建索引", "—", "—", "●", "●"],
        ["GET", "/api/v1/knowledge/units", "知识单元列表", "—", "●", "●", "●"],
        ["GET", "/api/v1/knowledge/units/tree", "章节树", "—", "●", "●", "●"],
        ["PATCH", "/api/v1/knowledge/units/{id}", "人工修正单元", "—", "—", "●", "●"],
        ["POST", "/api/v1/knowledge/units/submit", "提交审核", "—", "—", "●", "●"],
        ["POST", "/api/v1/knowledge/units/review", "审核（通过/退回）", "—", "—", "●", "●"],
        ["POST", "/api/v1/knowledge/units/state", "显式状态迁移", "—", "—", "—", "●"],
        ["POST", "/api/v1/knowledge/units/publish", "发布并切换索引", "—", "—", "—", "●"],
        ["POST", "/api/v1/knowledge/units/rollback", "版本回滚", "—", "—", "—", "●"],
        ["GET", "/api/v1/citations/{id}", "原文定位信息", "—", "●", "●", "●"],
        ["GET", "/api/v1/citations/{id}/detail", "引用详情", "—", "●", "●", "●"],
        ["GET", "/api/v1/citations", "按消息查引用", "—", "●", "●", "●"],
        ["GET", "/api/v1/kg/nodes/{id}", "节点详情", "—", "●", "●", "●"],
        ["GET", "/api/v1/kg/neighbors", "邻域查询", "—", "●", "●", "●"],
        ["GET", "/api/v1/kg/subgraph", "子图", "—", "●", "●", "●"],
        ["POST", "/api/v1/kg/build", "重建图谱", "—", "—", "—", "●"],
        ["GET", "/api/v1/assessment/questions", "抽题", "—", "●", "●", "●"],
        ["POST", "/api/v1/assessment/submit", "提交答卷", "—", "●", "●", "●"],
        ["GET", "/api/v1/assessment/wrong", "错题本", "—", "●", "●", "●"],
        ["GET", "/api/v1/assessment/mastery", "掌握度", "—", "●", "●", "●"],
        ["GET", "/api/v1/assessment/dashboard", "学情看板", "—", "●", "●", "●"],
    ]
    add_table(doc,
        ["方法", "路径", "接口名称", "公开", "学生", "教师/助教/管理员", "教师/管理员"],
        matrix,
        col_widths=[Cm(1.7), Cm(4.6), Cm(3.4), Cm(1.5), Cm(1.4), Cm(2.4), Cm(2.0)])
    add_body(doc, "说明：学情看板中，学生看到本人数据；教师 / 助教 / 管理员看到班级维度的聚合结果。", size=Pt(9.5))

    # ── 七、常见问题 ─────────────────────────────────────
    add_heading(doc, "七、常见问题（FAQ）", 1)

    add_heading(doc, "7.1 调用接口返回 401 未登录", 3)
    add_bullets(doc, [
        "确认已登录并复制了完整的 access_token。",
        "确认 authorization 框填写格式为：Bearer 空格 + 令牌，不要只填令牌、也不要漏掉 Bearer。",
        "令牌有效期为 8 小时；过期后请重新登录获取新令牌。",
    ])

    add_heading(doc, "7.2 返回 422 参数校验错误", 3)
    add_body(doc, "422 表示请求体或参数不符合要求。请对照各接口字段表检查：必填项是否缺失、字段类型是否正确、"
                  "长度 / 取值范围是否满足要求，Response 的 detail 中会指出具体字段与原因。")

    add_heading(doc, "7.3 答案提示“拒答 / 依据不足”", 3)
    add_body(doc, "当检索到的相关片段不足，或相关度最高分低于阈值时，系统会拒答以避免编造。"
                  "可换用更贴近课件术语的提问，或缩小到具体章节后再试；这属于正常的保守策略，而非故障。")

    add_heading(doc, "7.4 文档解析失败或一直“解析中”", 3)
    add_body(doc, "先在文档列表 / 解析进度接口查看状态与失败原因。常见原因：文件不是可读 PDF、文件过大或损坏。"
                  "修正文件后可重新上传，或对已解析文档调用“重建索引”。")

    add_heading(doc, "7.5 接口分组里看不到某个功能", 3)
    add_body(doc, "左侧 / 页面内按分组浏览；若某接口为灰色或 Execute 后返回权限错误，说明当前角色无权使用，"
                  "请对照第六章权限对照表更换对应角色账号登录。")

    doc.save(OUT_FILE)
    print(f"手册已生成：{OUT_FILE}")


if __name__ == "__main__":
    build_document()
