# -*- coding: utf-8 -*-
"""增量填写测试报告表0（文档变更历史记录）：12 月 13 日至 25 日共九天。"""
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
FONT = '微软雅黑'
CELL_SZ = '18'
BLACK = '000000'

doc = Document(TARGET)
table = doc.tables[0]

records = [
    ('1', '2026-12-13', '王耀旋', '搭建测试报告框架，填写封面与引言部分', 'V0.1'),
    ('2', '2026-12-15', '王耀旋', '补充测试约束、测试目标与原则', 'V0.2'),
    ('3', '2026-12-16', '王耀旋', '补充测试策略、测试环境与测试工具', 'V0.3'),
    ('4', '2026-12-18', '王耀旋', '设计功能测试用例与异常/边界测试用例', 'V0.4'),
    ('5', '2026-12-19', '王耀旋', '整理单元测试与集成测试执行结果，填写用例汇总', 'V0.5'),
    ('6', '2026-12-21', '王耀旋', '补充测试执行进度、结果汇总与缺陷统计', 'V0.6'),
    ('7', '2026-12-22', '王耀旋', '完善质量评估、遗留问题与风险分析', 'V0.8'),
    ('8', '2026-12-24', '王耀旋', '校对术语表、参考资料与表格版式', 'V0.9'),
    ('9', '2026-12-25', '王耀旋', '完成测试报告终稿，复核测试结论', 'V1.0'),
]


def _style_run(run, sz, color=BLACK):
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.insert(0, rfonts)
    rfonts.set(qn('w:ascii'), FONT)
    rfonts.set(qn('w:hAnsi'), FONT)
    rfonts.set(qn('w:eastAsia'), FONT)
    for tag in ('w:color',):
        el = rpr.find(qn(tag))
        if el is not None:
            rpr.remove(el)
    color_el = OxmlElement('w:color')
    color_el.set(qn('w:val'), color)
    rpr.append(color_el)
    for tag in ('w:sz', 'w:szCs'):
        el = rpr.find(qn(tag))
        if el is not None:
            rpr.remove(el)
    sz_el = OxmlElement('w:sz')
    sz_el.set(qn('w:val'), sz)
    rpr.append(sz_el)
    szcs_el = OxmlElement('w:szCs')
    szcs_el.set(qn('w:val'), sz)
    rpr.append(szcs_el)


def set_cell(cell, text):
    first = cell.paragraphs[0]
    for r in list(first.runs):
        r._element.getparent().remove(r._element)
    for extra in cell.paragraphs[1:]:
        extra._element.getparent().remove(extra._element)
    run = first.add_run(text)
    _style_run(run, CELL_SZ)


# 填写前九行
for i, rec in enumerate(records, start=1):
    row = table.rows[i]
    for cell, val in zip(row.cells, rec):
        set_cell(cell, val)

# 清空其余空行（行 10 起），避免残留
for row in table.rows[1 + len(records):]:
    for cell in row.cells:
        set_cell(cell, '')

doc.save(TARGET)
print('saved, rows=', len(table.rows))
