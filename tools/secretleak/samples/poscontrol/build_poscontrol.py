#!/usr/bin/env python3
"""重建 boundary 阳性对照用的合成仓库（全部值都是明显的假货）。

用法:
    python build_poscontrol.py [<输出目录>]

产出:
    <out>/vault.env   两个合成值
    <out>/repo/       git 仓库：tracked 命中 + 仅存在于 history 的命中
    <out>/bundle.zip  归档成员里的命中

期望 boundary 读数（--vault vault.env --repo repo --archives .）:
    checked: tracked=2 history_blobs=3 archive_members=1
    crossed_boundary=4
      LEAK[tracked]  SYNTH_DB_PASS  config.py
      LEAK[history]  SYNTH_DB_PASS  <config.py 的 blob>
      LEAK[history]  SYNTH_GH_TOKEN <leak_once.py 的 blob，文件已删>
      LEAK[archives] SYNTH_DB_PASS  bundle.zip:settings.ini

这些值故意带 SYNTH 前缀，任何规则集/扫描器都不该把它们当成真凭据；
用途只有一个：证明「0 越界」的检查器确实抓得住已知越界。
"""
import os
import subprocess
import sys
import zipfile

GH_TOKEN = "ghp_SYNTH" + "0123456789abcdef0123456789abcdef0123"   # 40 位，合成
DB_PASS = "Zq7-Synth-Db-Passw0rd-0042"

CONFIG_PY = f'''\
"""合成项目配置：故意把口令拼进连接串（②形态：tracked 命中）。"""
import os

DB_URL = "postgresql://synthuser:{DB_PASS}@db.example.com:5432/synth"
SAFE = os.environ.get("SYNTH_GH_TOKEN")   # ①形态：从环境变量读，不该被报
'''

LEAK_ONCE_PY = f'''\
"""合成脚本：第一次提交硬编码了 token，下一次提交删掉（③形态：只在 history）。"""
TOKEN = "{GH_TOKEN}"
'''

README_MD = """# poscontrol

合成仓库，仅用于验证凭据边界检查器能抓到已知越界。所有值都是假货。
"""

SETTINGS_INI = f"""\
[db]
password = {DB_PASS}
"""


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def main():
    out = os.path.abspath(sys.argv[1] if len(sys.argv) > 1
                          else os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixture"))
    repo = os.path.join(out, "repo")
    os.makedirs(repo, exist_ok=True)

    with open(os.path.join(out, "vault.env"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"SYNTH_GH_TOKEN={GH_TOKEN}\nSYNTH_DB_PASS={DB_PASS}\n")

    with open(os.path.join(repo, "config.py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(CONFIG_PY)
    with open(os.path.join(repo, "README.md"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(README_MD)
    with open(os.path.join(repo, "leak_once.py"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(LEAK_ONCE_PY)

    run(["git", "init", "-q"], repo)
    ident = ["-c", "user.email=synth@example.invalid", "-c", "user.name=poscontrol"]
    run(["git"] + ident + ["add", "-A"], repo)
    run(["git"] + ident + ["commit", "-q", "-m", "add config, readme and a leaked token"], repo)
    os.remove(os.path.join(repo, "leak_once.py"))
    run(["git"] + ident + ["add", "-A"], repo)
    run(["git"] + ident + ["commit", "-q", "-m", "remove the leaked file (history keeps it)"], repo)

    with zipfile.ZipFile(os.path.join(out, "bundle.zip"), "w") as zf:
        zf.writestr("settings.ini", SETTINGS_INI)

    print(f"built: {out}")
    print(f"  vault.env  SYNTH_GH_TOKEN(len={len(GH_TOKEN)}) SYNTH_DB_PASS(len={len(DB_PASS)})")
    print("  repo/      2 tracked files, 3 history blobs, leak_once.py deleted in commit 2")
    print("  bundle.zip 1 member (settings.ini)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
