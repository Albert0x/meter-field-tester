"""PyInstaller 打包入口（包内 __main__ 使用相对导入，不能直接作为打包脚本）。"""
from dlt645_tester.__main__ import main

if __name__ == "__main__":
    main()
