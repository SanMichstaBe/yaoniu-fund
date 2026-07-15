"""要牛基金 Streamlit 稳定启动入口。"""

import runpy
from pathlib import Path
import sys


PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
runpy.run_module("yaoniu_fund.ui.app", run_name="__main__")
