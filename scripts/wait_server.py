import os
import sys
import time
from pathlib import Path

import httpx

profile = sys.argv[1]
for _ in range(300):
    try:
        os.kill(int(os.environ["JEVSTOCK_SERVER_PID"]), 0)
    except ProcessLookupError:
        raise SystemExit(f"模型服务启动失败，请查看 runtime/server-{profile}.log")
    try:
        result = httpx.get("http://127.0.0.1:8765/health", timeout=2, trust_env=False).json()
        if result["profile"] != profile:
            raise SystemExit("8765 端口已有其他模式的服务，请先停止原服务")
        print(f"推理服务已就绪（{profile}），界面地址：http://localhost:8501", flush=True)
        break
    except (httpx.HTTPError, ValueError, KeyError):
        time.sleep(1)
else:
    raise SystemExit(f"服务未就绪，请查看 {Path('runtime') / ('server-' + profile + '.log')}")
