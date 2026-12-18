# -*- coding: utf-8 -*-
"""本地行情服务运行脚本（供 EXE 启动器调用）。

加载 main.py 中的 Flask app，关闭 debug/reloader 后在 5000 端口启动，
避免 debug 自动重载在打包后重复拉起进程。
"""
import importlib.util
import os
import sys

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ENTRY = os.path.join(APP_DIR, 'main.py')
HOST = '0.0.0.0'
PORT = 5000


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


def load_app_module():
    spec = importlib.util.spec_from_file_location('web_service_main', ENTRY)
    module = importlib.util.module_from_spec(spec)
    sys.modules['web_service_main'] = module
    spec.loader.exec_module(module)
    return module


def main():
    _fix_console_encoding()
    print('=' * 56)
    print('  本地行情数据服务 (tushare)')
    print('  服务地址: http://127.0.0.1:%d' % PORT)
    print('  关闭本窗口即停止服务')
    print('=' * 56)
    sys.stdout.flush()

    module = load_app_module()
    module.app.run(host=HOST, port=PORT, debug=False, use_reloader=False, threaded=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('\n启动失败: %s' % exc)
        import traceback
        traceback.print_exc()
        try:
            input('\n按回车键退出...')
        except Exception:
            pass
        sys.exit(1)
