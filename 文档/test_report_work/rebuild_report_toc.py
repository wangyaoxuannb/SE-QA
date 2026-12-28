# -*- coding: utf-8 -*-
"""重建测试报告目录为书签内部超链接形式：条目文字与正文标题一致，复用已有书签，可点击跳转。"""
import re
from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.text.paragraph import Paragraph
from docx.shared import Pt, Cm

TARGET = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
FONT = '微软雅黑'
SZ = '21'
LINK_COLOR = '0563C1'
INDENT = {0: Cm(0), 1: Cm(0.75), 2: Cm(1.5)}

doc = Document(TARGET)


def level_of(text):
    t = text.strip()
    if re.match(r'^\d+\.\d+\.\d+', t):
        return 2
    if re.match(r'^\d+\.\d+', t):
        return 1
    return 0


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


# 1. 收集正文标题书签：按文档顺序记录 (name, 段落, 标题文本)
TOC_RE = re.compile(r'^_Toc\d{3}$')
title_entries = []
for p in doc.paragraphs:
    for b in p._p.findall('.//' + qn('w:bookmarkStart')):
        name = b.get(qn('w:name'))
        if name and TOC_RE.match(name):
            title_entries.append((name, p, p.text.strip()))
            break

print('正文标题书签条目=', len(title_entries))

# 2. 定位“目录”标题段，删除其后到首个正文标题前的旧目录条目
toc_head = next(p for p in doc.paragraphs if p.text.strip() == '目录')
first_title = title_entries[0][1]._element
el = toc_head._element.getnext()
to_remove = []
while el is not None and el is not first_title:
    if el.tag == qn('w:p'):
        to_remove.append(el)
    el = el.getnext()
for el in to_remove:
    el.getparent().remove(el)
print('删除旧目录条目=', len(to_remove))

# 3. 按正文标题顺序重建目录超链接条目
anchor = toc_head
for name, p, label in title_entries:
    level = level_of(label)
    new_p = OxmlElement('w:p')
    toc_head._element.addnext(new_p) if False else anchor._element.addnext(new_p)
    para = Paragraph(new_p, toc_head._parent)
    para.paragraph_format.left_indent = INDENT[level]
    para.paragraph_format.space_after = Pt(3)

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
    anchor = para

doc.save(TARGET)
print('saved, entries=', len(title_entries))
