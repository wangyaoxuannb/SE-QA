# -*- coding: utf-8 -*-
"""在测试报告“目录”标题下补充静态章节目录。"""
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph
from docx.shared import Pt, Cm

TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
FONT = '微软雅黑'
SZ = '21'

doc = Document(TARGET)

# 定位“目录”标题段落
toc_head = None
for p in doc.paragraphs:
    if p.text.strip() == '目录':
        toc_head = p
        break
assert toc_head is not None, '未找到目录标题'

# 删除标题后紧邻的空段落
nxt = toc_head._element.getnext()
while nxt is not None and nxt.tag == qn('w:p'):
    txt = ''.join(t.text or '' for t in nxt.findall('.//' + qn('w:t')))
    if txt.strip() == '':
        to_remove = nxt
        nxt = nxt.getnext()
        to_remove.getparent().remove(to_remove)
    else:
        break

TOC = [
    (0, '1 引言'),
    (1, '1.1 编写目的'),
    (1, '1.2 读者对象'),
    (1, '1.3 软件项目概述'),
    (1, '1.4 文档概述'),
    (1, '1.5 定义'),
    (1, '1.6 参考资料'),
    (0, '2 测试约束'),
    (1, '2.1 测试目标和原则'),
    (1, '2.2 测试约束和限制'),
    (0, '3 测试设计'),
    (1, '3.1 测试策略与方法'),
    (1, '3.2 测试环境'),
    (1, '3.3 测试工具'),
    (1, '3.4 测试用例设计'),
    (2, '3.4.1 测试用例汇总'),
    (2, '3.4.2 功能测试用例'),
    (2, '3.4.3 异常/边界测试用例'),
    (0, '4 测试执行与结果分析'),
    (1, '4.1 测试执行进度'),
    (1, '4.2 测试结果汇总'),
    (1, '4.3 缺陷分析'),
    (2, '4.3.1 缺陷统计'),
    (2, '4.3.2 缺陷列表'),
    (2, '4.3.3 缺陷分析小结'),
    (0, '5 测试结论'),
    (1, '5.1 质量评估'),
    (1, '5.2 遗留问题与风险'),
    (1, '5.3 测试结论'),
]

INDENT = {0: Cm(0), 1: Cm(0.75), 2: Cm(1.5)}


def _style_run(run, bold):
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn('w:rFonts'))
    if rfonts is None:
        rfonts = OxmlElement('w:rFonts')
        rpr.insert(0, rfonts)
    rfonts.set(qn('w:ascii'), FONT)
    rfonts.set(qn('w:hAnsi'), FONT)
    rfonts.set(qn('w:eastAsia'), FONT)
    for tag in ('w:sz', 'w:szCs'):
        el = rpr.find(qn(tag))
        if el is not None:
            rpr.remove(el)
    sz_el = OxmlElement('w:sz')
    sz_el.set(qn('w:val'), SZ)
    rpr.append(sz_el)
    szcs_el = OxmlElement('w:szCs')
    szcs_el.set(qn('w:val'), SZ)
    rpr.append(szcs_el)
    b = rpr.find(qn('w:b'))
    if bold and b is None:
        rpr.append(OxmlElement('w:b'))
    elif not bold and b is not None:
        rpr.remove(b)


anchor = toc_head
for level, text in TOC:
    new_p = OxmlElement('w:p')
    anchor._element.addnext(new_p)
    p = Paragraph(new_p, toc_head._parent)
    p.paragraph_format.left_indent = INDENT[level]
    p.paragraph_format.space_after = Pt(3)
    run = p.add_run(text)
    _style_run(run, bold=(level == 0))
    anchor = p

doc.save(TARGET)
print('saved, toc entries=', len(TOC))
