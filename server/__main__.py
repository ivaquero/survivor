"""`python -m server` 入口：与 `python server/main.py` 等价。

把 `server/` 放进 sys.path 再导入 `main`——包内用绝对导入，避免
`server` 是命名空间包时相对导入在不同启动方式下表现不一致。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from main import main

if __name__ == "__main__":
    main()
