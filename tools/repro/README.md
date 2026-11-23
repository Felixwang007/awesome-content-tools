# repro_probe —— 可复现性探针 / 留一法归因 / 静态清单

同一个脚本跑 N 次，产物字节到底有几个版本？如果有多个，是五根非确定性轴里的哪一根在动？
这个工具把三个问题分开量，因为它们常被误当成一个问题。

纯标准库，零依赖，Python 3.8+。

## 子命令

```bash
# 1) 量：跑 N 次，给每次 stdout 记 sha256，数有几个不同版本
python repro_probe.py probe <脚本> --runs 20
#    退出码：0 REPRODUCIBLE / 2 NONDETERMINISTIC 或 PARTIAL / 4 INVALID（全轮失败，无可比产物）

# 2) 归因：A 段累加修复（回答「要修几处」）+ B 段留一法（回答「哪一根算数」）
python repro_probe.py ablate samples/nondet_pipeline.py --runs 12

# 3) 静态清单：5 条规则（RP001–RP005）扫代码
python repro_probe.py audit <目录或文件> [--json out.json] [--fail-on high|any|none] [--max-bytes 1000000]
#    退出码：0 门禁通过 / 2 门禁失败 / 3 零输入（≠ 干净）/ 5 自检失败

# 4) 自检
python repro_probe.py selftest      # 35/35
```

## 三条设计取舍

- **零输入返回 3，不返回 0。** 「没找到文件」和「文件都干净」不能是同一个退出码。
- **`--max-bytes` 默认 1 MB，超限文件跳过并记账。** 没扫过的东西不能长得像干净。
- **`--fail-on` 三档。** 成熟代码库用 `high`（只拦真会改产物字节的那一档），自己的新代码用 `any`，出报告用 `none`。要求在成熟库上「零发现」，等于要求门禁被 `|| true` 掉。

## 本机实测（2026-11-18，Windows 11 + CPython 3.11.15）

| 语料 | 文件 | 发现 | HIGH | 耗时 |
|---|---|---|---|---|
| pip | 398 | 40 | 0 | 1.391 s |
| setuptools | 346 | 90 | 0 | 1.376 s |
| urllib3 | 36 | 1 | 0 | 243 ms |
| flask | 24 | 3 | 0 | 205 ms |
| requests | 18 | 0 | 0 | 178 ms |
| 本仓库 `tools/` | 34 | 14 | 2（都在 `samples/` 阳性样本里） | 474 ms |

`probe`：`samples/nondet_pipeline.py` → 20/20 不同、首个分歧在 194 字节；`samples/deterministic_pipeline.py` → 1/20。
`ablate`：留一法 4 根各自独力炸掉；`DET_DIR` 单独留着 → 1/12（本机 NTFS 把目录项按序返回，属环境假象，见文章 §3）。

## 边界

- 读数只属本机本次，换平台要重测。
- `probe` 只对 stdout 取指纹；写文件的脚本要用 `--text` 或自己打印。
- `ablate` 只对遵守 `DET_*` 环境变量约定的样本有效。
- `audit` 是语句级静态分析，不跨函数、不做别名分析；`HIGH=0` 不等于可复现。

配套文章：[同一个脚本 20 次跑出 20 个结果，而它每次都退出码 0](https://felixwang007.github.io/awesome-content-tools/articles/agent-reproducibility-probe-guide.html)
