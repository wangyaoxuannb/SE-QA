# -*- coding: utf-8 -*-
import io
SRC = r'C:\Users\Administrator\Desktop\SE-QA课程作业系统\文档\软件工程课程知识库问答系统-软件测试报告.docx'
try:
    with io.open(SRC, 'r+b') as f:
        print('可写，句柄占用可共享')
except PermissionError as e:
    print('仍被独占:', e)
except OSError as e:
    print('OSError:', e)
