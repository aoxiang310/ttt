# -*- coding: utf-8 -*-
r"""本地行情服务 双击启动器。

1. 定位本机 Python 解释器（优先 D:\pyth\python.exe，含 flask / tushare / pandas）；
2. 以该解释器运行 run_server.py，在 5000 端口启动 Flask 服务；
3. 控制台保留服务日志，关闭窗口即停止服务。
"""
import os
import subprocess
import sys

APP_DIR = r'D:\ai\pythonProject3'
ENTRY = os.path.join(APP_DIR, 'run_server.py')

PYTHON_CANDIDATES = [
    r'D:\pyth\python.exe',
    r'C:\Python314\python.exe',
    r'C:\Python313\python.exe',
]


def _fix_console_encoding():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    try:
        os.system('chcp 65001 > nul')
    except Exception:
        pass


def find_python():
    candidates = list(PYTHON_CANDIDATES)
    for name in ('python', 'python3'):
        for path in os.environ.get('PATH', '').split(os.pathsep):
            exe = os.path.join(path, name + '.exe')
            if os.path.isfile(exe):
                candidates.append(exe)
    for exe in candidates:
        if os.path.isfile(exe):
            return exe
    return None


def main():
    _fix_console_encoding()
    print('=' * 56)
    print('  本地行情数据服务启动器')
    print('=' * 56)

    if not os.path.isfile(ENTRY):
        print('未找到运行脚本: %s' % ENTRY)
        input('按回车键退出...')
        return 1

    python_exe = find_python()
    if not python_exe:
        print('未找到 Python 解释器，请确认 D:\\pyth\\python.exe 存在。')
        input('按回车键退出...')
        return 1

    print('使用解释器: %s' % python_exe)
    print('正在启动服务: http://127.0.0.1:5000')
    sys.stdout.flush()
    try:
        proc = subprocess.Popen([python_exe, '-u', ENTRY], cwd=APP_DIR)
        return proc.wait()
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print('启动失败: %s' % exc)
        input('按回车键退出...')
        return 1


if __name__ == '__main__':
    sys.exit(main())
