import subprocess

import jevdb

from jevstock.models import discover_codex

con = jevdb.connect()
print("DuckDB", con.sql("SELECT version()").fetchone()[0])
print("JEVDB native stats:", [d[0] for d in con.execute("SELECT * FROM jevdb_stats()").description])
con.close()
binary = discover_codex()
if binary:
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
else:
    print("Codex CLI not found; add it to PATH or set JEVSTOCK_CODEX_BIN")
