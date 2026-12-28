# -*- coding: utf-8 -*-
"""把测试报告静态目录改造为可点击跳转的书签内部超链接目录。"""
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph
from docx.shared import Pt, Cm

TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
FONT = '微软雅黑'
SZ = '21'
LINK_COLOR = '0563C1'

doc = Document(TARGET)

# 目录条目：(层级, 目录显示文本, 正文标题编号前缀)
TOC = [
    (0, '1 引言', '1、'),
    (1, '1.1 编写目的', '1.1'),
    (1, '1.2 读者对象', '1.2'),
    (1, '1.3 软件项目概述', '1.3'),
    (1, '1.4 文档概述', '1.4'),
    (1, '1.5 定义', '1.5'),
    (1, '1.6 参考资料', '1.6'),
    (0, '2 测试约束', '2、'),
    (1, '2.1 测试目标和原则', '2.1'),
    (1, '2.2 测试约束和限制', '2.2'),
    (0, '3 测试设计', '3、'),
    (1, '3.1 测试策略与方法', '3.1'),
    (1, '3.2 测试环境', '3.2'),
    (1, '3.3 测试工具', '3.3'),
    (1, '3.4 测试用例设计', '3.4'),
    (2, '3.4.1 测试用例汇总', '3.4.1'),
    (2, '3.4.2 功能测试用例', '3.4.2'),
    (2, '3.4.3 异常/边界测试用例', '3.4.3'),
    (0, '4 测试执行与结果分析', '4、'),
    (1, '4.1 测试执行进度', '4.1'),
    (1, '4.2 测试结果汇总', '4.2'),
    (1, '4.3 缺陷分析', '4.3'),
    (2, '4.3.1 缺陷统计', '4.3.1'),
    (2, '4.3.2 缺陷列表', '4.3.2'),
    (2, '4.3.3 缺陷分析小结', '4.3.3'),
    (0, '5 测试结论', '5、'),
    (1, '5.1 质量评估', '5.1'),
    (1, '5.2 遗留问题与风险', '5.2'),
    (1, '5.3 测试结论', '5.3'),
]

INDENT = {0: Cm(0), 1: Cm(0.75), 2: Cm(1.5)}


def make_rpr(bold):
    rpr = OxmlElement('w:rPr')
    rfonts = OxmlElement('w:rFonts')
    rfonts.set(qn('w:ascii'), FONT)
    rfonts.set(qn('w:hAnsi'), FONT)
    rfonts.set(qn('w:eastAsia'), FONT)
    rpr.append(rfonts)
    color = OxmlElement('w:color')
    color.set(qn('w:val'), LINK_COLOR)
    rpr.append(color)
    u = OxmlElement('w:u')
    u.set(qn('w:val'), 'single')
    rpr.append(u)
    if bold:
        rpr.append(OxmlElement('w:b'))
    sz = OxmlElement('w:sz')
    sz.set(qn('w:val'), SZ)
    rpr.append(sz)
    szcs = OxmlElement('w:szCs')
    szcs.set(qn('w:val'), SZ)
    rpr.append(szcs)
    return rpr


# 1. 定位正文标题段落并打书签（长前缀优先，避免 3.4 抢先匹配 3.4.1）
prefixes_sorted = sorted({prefix for _, _, prefix in TOC}, key=len, reverse=True)
prefix_map = {prefix: None for _, _, prefix in TOC}
for p in doc.paragraphs:
    t = p.text.strip()
    for prefix in prefixes_sorted:
        if t.startswith(prefix):
            prefix_map[prefix] = p
            break

bookmark_names = {}
missing = []
for idx, (_, _, prefix) in enumerate(TOC, start=1):
    p = prefix_map.get(prefix)
    if p is None:
        missing.append(prefix)
        continue
    name = f'_Toc{idx:03d}'
    bookmark_names[prefix] = name
    # 书签起始（置于 pPr 之后）
    bstart = OxmlElement('w:bookmarkStart')
    bstart.set(qn('w:id'), str(idx))
    bstart.set(qn('w:name'), name)
    ppr = p._element.find(qn('w:pPr'))
    if ppr is not None:
        ppr.addnext(bstart)
    else:
        p._element.insert(0, bstart)
    # 书签结束（段尾）
    bend = OxmlElement('w:bookmarkEnd')
    bend.set(qn('w:id'), str(idx))
    p._element.append(bend)

assert not missing, f'未匹配到标题: {missing}'

# 2. 删除旧静态目录条目：“目录”标题之后、正文“1、引言”之前的段落
toc_head = next(p for p in doc.paragraphs if p.text.strip() == '目录')
el = toc_head._element.getnext()
to_remove = []
while el is not None:
    if el.tag == qn('w:p'):
        txt = ''.join(t.text or '' for t in el.findall('.//' + qn('w:t')))
        if txt.strip().startswith('1、'):
            break
        to_remove.append(el)
    el = el.getnext()
for el in to_remove:
    el.getparent().remove(el)

# 3. 重建可跳转目录条目
anchor = toc_head
for level, label, prefix in TOC:
    name = bookmark_names[prefix]
    new_p = OxmlElement('w:p')
    anchor._element.addnext(new_p)
    p = Paragraph(new_p, toc_head._parent)
    p.paragraph_format.left_indent = INDENT[level]
    p.paragraph_format.space_after = Pt(3)

    hyper = OxmlElement('w:hyperlink')
    hyper.set(qn('w:anchor'), name)
    hyper.set(qn('w:history'), '1')
    run = OxmlElement('w:r')
    run.append(make_rpr(bold=(level == 0)))
    t = OxmlElement('w:t')
    t.text = label
    t.set(qn('xml:space'), 'preserve')
    run.append(t)
    hyper.append(run)
    new_p.append(hyper)
    anchor = p

doc.save(TARGET)
print('saved, entries=', len(TOC), 'bookmarks=', len(bookmark_names))
