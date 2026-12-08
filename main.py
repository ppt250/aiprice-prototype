#!/usr/bin/env python3
"""托管平台启动入口。

平台对 Python 项目的默认探测会执行 `python main.py`，而本站的真正入口是
server.py（v2.13 之前一直靠显式 startCmd 启动，v2.13 这次没带，于是平台
按默认约定找 main.py、找不到就 SITES_START_FAILED）。

用 runpy 以 __main__ 身份执行 server.py，保证它末尾那段启动逻辑
（读 PORT / BIND、默认 0.0.0.0、默认指向包内 data/real.db）原样生效，
不复制、不改写，避免两份启动参数日后漂移。
"""
import pathlib
import runpy

runpy.run_path(str(pathlib.Path(__file__).resolve().parent / "server.py"), run_name="__main__")
