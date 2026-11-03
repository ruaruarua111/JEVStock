import subprocess
from pathlib import Path

import jevdb

con = jevdb.connect()
print("DuckDB", con.sql("SELECT version()").fetchone()[0])
print("JEVDB native stats:", [d[0] for d in con.execute("SELECT * FROM jevdb_stats()").description])
con.close()
binary = Path(
    "/mnt/c/Users/10649/AppData/Roaming/npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
)
if binary.exists():
    for args in (["--version"], ["login", "status"], ["exec", "--help"]):
        p = subprocess.run([str(binary), *args], capture_output=True, text=True, timeout=20, check=False)
        if args == ["exec", "--help"]:
            print(
                "Codex flags",
                [f for f in ["--ignore-user-config", "--ephemeral", "--output-schema"] if f in p.stdout],
            )
        elif args[0] == "login":
            output = p.stdout + p.stderr
            print("Codex login:", "ChatGPT" if "ChatGPT" in output else "not verified", "exit", p.returncode)
        else:
            print(p.stdout.strip())
