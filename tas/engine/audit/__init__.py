"""对拍与审计。不参与生产，只复核生产。

三路互证：

- ``ref``：公式直译，一行公式对一行 Python（均线用 math.fsum）；
- ``exact``：Fraction 精确有理数求平均、整数交叉相乘比较；
- ``check``：命令行三路对拍；
- ``verify_full``：逐根核对定义 §二 的五项检验。

本包只依赖标准库 + numpy/pandas，不联网、不写文件（命令行传目录时只读）。
子模块按需 import（``check`` / ``verify_full`` 是命令行入口，较重）。
"""
from __future__ import annotations
