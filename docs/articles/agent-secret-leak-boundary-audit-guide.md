# 凭据扫描器在 3,517 个真实文件上报了 10 条 HIGH、0 条是真的：漏没漏出去，要问的是「我这条钥匙复制到了哪」

先看一个在真实仓库上重现过的事实。

我造了一个只有 3 个文件的小仓库，把一个 40 位 token 写进 `leak_once.py`，提交，然后在下一次提交里把它删掉。工作区干净了。行业里最常用的那条检查会说：

```
$ git grep -n "ghp_SYNTH" -- .
(无输出)
```

0 命中。但那个 token 还在，它躺在 `d1959e3c…` 这个 blob 里——删文件不会删历史，`git grep` 只看工作区。

这篇文章要说的不是「要扫历史」（这个大家都知道），而是**扫描的判据该换掉**：凭据泄漏只有很小一部分能靠「值长什么样」发现，因为同一个字符串在文档示例、测试夹具、真代码里长得一模一样。真正能定性的两个问题是：

1. **这把钥匙在本机还有几份明文拷贝，分布在哪些目录？**
2. **这些拷贝里，有没有哪一份越过了「提交 / 打包」的边界？**

三层判据（值形态 → 身份 → 边界）我都实现成了可跑的命令，全部数字是 2026-11-11 在本机（Windows 11 + Python 3.14.6 / CPython 3.11 stdlib）原样跑出来的。工具的实现在 [`tools/secretleak/secret_leak_audit.py`](https://github.com/Felixwang007/awesome-content-tools/blob/main/tools/secretleak/secret_leak_audit.py)，703 行纯标准库，`selftest` **40/40**（21 条规则用例 + 19 条不变量）。

---

## 0. 三组读数先放一起

| 层 | 问的问题 | 命令 | 本机读数 |
|---|---|---|---|
| 值形态 | 这段文本像不像凭据？ | `scan` | 3,517 个真实文件 → 242 条发现 / **10 条 HIGH** / 核实为真 **0 条** |
| 身份 | 我这条钥匙还有几份拷贝？ | `copies` | 14 个键 × 934 个文件 → **1 个键有 81 份明文拷贝** |
| 边界 | 有没有拷贝越过了提交/打包线？ | `boundary` | 真实两仓库 10,882 个对象 → **0**；阳性对照 → **4** |

三行读数的意义完全不同：第一行几乎全是噪声，第二行告诉你去哪删，第三行才回答「已经漏了没有」。

---

## 1. 第一层：值形态扫描，精确率 0/10

我用默认规则集扫了五份真实语料。`--ext` 限定为代码/配置/文档的真实扩展名，8MB 以上与 0 字节文件跳过：

| 语料 | 文件数 | 字节 | 改前发现 | 改后发现 | 其中 HIGH | 核实为真 |
|---|---|---|---|---|---|---|
| CPython 3.11 标准库 | 1,436 | 19,712,505 | 3 | **1** | 0 | 0 |
| ArcReel（自建项目） | 1,410 | 18,422,993 | 233 | 233 | **9** | **0** |
| MediaCrawler | 228 | 1,803,894 | 8 | 8 | 1 | **0** |
| social-auto-upload | 434 | 2,061,628 | 0 | 0 | 0 | — |
| ai-copywriter | 9 | 116,287 | 0 | 0 | 0 | — |
| **合计** | **3,517** | **42,117,307** | **244** | **242** | **10** | **0** |

10 条 HIGH 我逐条看过原文，全部是测试夹具和文档示例：

```text
SL001  tests/test_system_config_router.py:192   settings={"anthropic_api_key": "sk-ant-…56"}
SL001  tests/test_custom_providers_api.py:619   assert kwargs["api_key"] == "sk-s…34"
SL001  scripts/probe_smoke.py:70                 api_key="sk-a…al"
SL004  .github/workflows/test.yml:113            postgresql+asyncpg://a…:a…@localhost:5432/a…_test
SL004  deploy/production/MIGRATE-TO-POSTGRES.md:59  postgresql://arcreel:${POSTGRES_PASSWORD}@postgres:5432/arcreel
SL004  docs/…/2026-05-18-log-persistence.md:310   "postgresql+asyncpg://arcuser:supe…rd@db.example.com:5432/arcreel"
SL004  tests/test_static_proxy_provider.py:17    "http://user:p…@example.com:8080"
SL005  tests/test_proxy_ip_pool.py ×7            password="t…"
```

注意第 233 条的构成：SL005 占 224 条，其中 75 条落在 `.md` 里（`api_key="test-key"`、`api_key="overridden"` 这类文档示例），155 条落在 `.py` 里，绝大多数在 `tests/`。**这个仓库一个真凭据都没有**——它的密钥都在 `.env`（不在扫描扩展名里，也本来就不该被提交）。

### 为什么这层注定低精确率

因为「值形态」是**文本属性**，「泄漏」是**位置属性**。同一个 40 位字符串：

- 写在 `tests/` 里叫 mock；
- 写在 `docs/adr/*.md` 里叫示例；
- 写在 `.env.example` 里叫占位符；
- 写在 `app.py` 里叫事故。

四个位置的字符串完全相同，只看文本永远分不出来。所以值形态层的正确用法是**触发器**，不是**测量**：它告诉你「这行值得看一眼」，不告诉你「你出事了」。

### 改前 / 改后：一条捕获类修掉的 2/3 噪声

标准库那 3 条 MEDIUM 长这样（改前）：

```text
SL005  Lib/urllib/request.py:56     passwd='geheim$parole'          ← 模块 docstring 里的示例
SL005  Lib/…/pygments/lexer.py:585  token = cls._process_token(tdef[1])   ← 赋给它的是个调用
SL005  Lib/…/rich/syntax.py:205     token = token[:-1]              ← 赋给它的是个切片
```

后两条是同一个毛病：捕获类 `[^\s"',;)}\]]{8,}` 没排除 `(` `[` `{`，于是「赋给敏感名字的是一个表达式」被当成了字面量。把这三个字符加进排除集合之后：

```text
files_scanned=1429 bytes=19688102 findings=1 high=0   ← 改前 findings=3
  [MEDIUM] SL005 Lib/urllib/request.py:56 passwd='geheim$parole'
```

剩的这一条我**没有修**，因为它是真正的边界：模块 docstring 里的示例没有 `>>>` 前缀，我的上下文分类器只认 `>>>`（doctest）和 `#`（注释）。它现在是已知的假阳性，写在文末的边界声明里，而不是假装没有。

---

## 2. 第二层：身份——「这把钥匙还有几份拷贝」

换一个问题，精确率立刻变成 100%：不谈「像不像」，直接问「这个值在本机还有几份」。

拿本机真实的 `.env`（29 个键）当 vault，工具先挑出「可能有秘密」的键（长度 ≥16、含字母也含数字、不是纯 URL 端点）→ **14 个**。然后按值字节扫描给定目录：

```text
$ python tools/secretleak/secret_leak_audit.py copies \
    --vault <本机 .env> --root <agensi-skills>

roots=1 vault=14 keys  files_scanned=934  bytes=8363993
keys_with_copies=2  total_copies=82
  PLATFORM_KEY_A  copies=  81  …\agensi-skills(×80)  …\agensi-skills\_samples\cron_corpus(×1)
  PLATFORM_KEY_B  copies=   1  …\agensi-skills(×1)
absent: 其余 12 个键（此处不逐一列出名字）
```

**一把平台密钥，81 份明文拷贝，落在 81 个文件里**（扩展名分布：`.py` 80、`.json` 1）。这不是猜测，是逐字节命中——每个脚本为了能独立跑，都把它硬编码了一遍。同样的扫描对另一个仓库是 0：

```text
$ … copies --vault <同一个 .env> --root <awesome-content-tools>
roots=1 vault=14 keys  files_scanned=325  bytes=17895851
keys_with_copies=0  total_copies=0
```

这就是身份层的价值：**它给出可执行的数字**（81 份、哪个目录），而不是 233 条「可能有问题」。正确的处置不是「把 81 个文件全改掉」，而是「把值搬进环境变量，让 80 个脚本从 env 读」——但**先要知道是 81，才知道值不值得动**。

两个实测的工程细节：

- **速度**：934 个文件 / 8.36MB = **0.25 秒**（系统缓存命中时；冷缓存首次是 7.1 秒，差 28 倍——量扫描器先看缓存状态）。同一个命令把 `--root` 给到家目录时，几十万个文件，11-09 那次 **420 秒没跑完**（中途终止）。所以 `--root` 必须显式给，工具不替你猜范围。
- **`--root` 可重复**（`action="extend"`）。早期版本用 `nargs="+"`，`--root A --root B --root C` 只会保留最后一个 `C`，覆盖范围从 157,665 个文件静默变成 317 个，退出码还是 0。这条已经变成自检里的 `repeatable_root_flag`。

---

## 3. 第三层：边界——三个桶，一张清单

身份层回答「有几份」，边界层回答「有没有出去」。三个桶，各查各的：

| 桶 | 查什么 | 怎么查 |
|---|---|---|
| `tracked` | 工作区里被 git 跟踪的文件 | `git ls-files` → 逐文件字节匹配 |
| `history` | **所有历史 blob**（含已删除文件） | `git rev-list --objects --all` → `git cat-file --batch` |
| `archives` | zip 归档成员 | `zipfile` 逐成员读字节 |

真实仓库的读数（本机，两次独立运行）：

```text
$ … boundary --vault <本机 .env> --repo <awesome-content-tools>
checked: tracked=299 history_blobs=375 archive_members=0
crossed_boundary=0                                          ← 0.67s

$ … boundary --vault <本机 .env> --repo <ArcReel>          # 16,020 个对象
checked: tracked=1680 history_blobs=8528 archive_members=0
crossed_boundary=0                                          ← 14.16s
```

两次查共 **10,882 个对象，0 条越界**（299 tracked + 375 history blob，以及 1,680 tracked + 8,528 history blob）。**但这个 0 现在还不能算证据**——一个从没抓到过东西的检查器，报 0 和「它坏了」长得一模一样。这是我在前几篇文章里反复踩的坑（见[门禁工具体检](https://felixwang007.github.io/awesome-content-tools/articles/cli-gate-false-green-audit-guide.html)），所以必须做阳性对照。

### 阳性对照：三种越界形态 + 一个干净对照

我造了个 3 文件的仓库和一份合成 vault（值都是明显的假货：`ghp_SYNTH…`、`Zq7-Synth-Db-Passw0rd-0042`），四种形态各一份。这个对照仓库不靠记忆——一条命令就能重建：`python tools/secretleak/samples/poscontrol/build_poscontrol.py <目录>`（blob 哈希只由内容决定，所以你重建出来的前 12 位与下表一致）：

| # | 形态 | 期望 |
|---|---|---|
| ① | 从环境变量读（安全写法） | 不报 |
| ② | 曾硬编码，下一提交又删掉 | **只在 history 桶** |
| ③ | 值嵌在 tracked 文件的连接串里 | **tracked 桶** |
| ④ | 值在 zip 成员里 | **archives 桶** |

```text
$ … boundary --vault vault.env --repo repo --archives .
checked: tracked=2 history_blobs=3 archive_members=1
crossed_boundary=4
  LEAK[tracked]  {'key': 'SYNTH_DB_PASS',  'path': 'config.py'}
  LEAK[history]  {'key': 'SYNTH_DB_PASS',  'blob': 'd9ad33d70ff3d4c9cb9eff4319b345b4b5a8f739'}
  LEAK[history]  {'key': 'SYNTH_GH_TOKEN', 'blob': 'd1959e3c01605fa033cbeb94a2b15202da90ee5d'}
  LEAK[archives] {'key': 'SYNTH_DB_PASS',  'archive': 'bundle.zip', 'member': 'settings.ini'}
```

四条全中，其中 `SYNTH_GH_TOKEN` 那条**只在 history 桶里**——正是 `git grep` 报 0 的那一条。同一时刻，值形态层在这个仓库上只报了 2 条（`config.py` 的 SL004 和 `pkg/settings.ini` 的 SL005），**历史里那条它看不见，因为工作区里根本没有那个文件**。

这就是三层判据必须分开的原因，也是唯一的验收方式：

- 值形态层的产出：**待查清单**（242 条里 0 条真，所以它不能当结论）；
- 身份层的产出：**拷贝账本**（80 份 = 80 个处置对象）；
- 边界层的产出：**三桶计数 + 阳性对照**（0 越界只有在对照抓到 4 条时才有意义）。

---

## 4. 顺手量出来的性能坑：26.8 毫秒一个 blob

第一版 boundary 是「遍历 blob，每个 fork 一次 `git cat-file -p`」。同一批对象，两种读法：

```text
$ python tools/secretleak/bench_history_io.py <awesome-content-tools> 375
objects=595 blobs=375 取样=375
逐 blob  fork :  10.791s  13934604 bytes  (28.78 ms/blob)
单条 --batch  :   0.110s  13954402 bytes  (加速 98.1x)

$ python tools/secretleak/bench_history_io.py <ArcReel> 400
objects=16020 blobs=8528 取样=400
逐 blob  fork :  10.719s   4221018 bytes  (26.80 ms/blob)
单条 --batch  :   0.066s   4241778 bytes  (加速 161.5x)
```

**26.8–28.8 毫秒/blob，而且这个数跟 blob 大小几乎无关**（第二批只有 4.2MB，速率一模一样）——它量的是 Windows 的进程创建成本，不是 IO。按 8528 个 blob 算，第一版扫一次 ArcReel 的历史要跑 4 分钟左右；换成一条 `--batch` 管道之后，同一个仓库三次查（1,680 tracked + 8,528 blob）**14.16 秒**跑完，另一个仓库从 10.43 秒降到 0.67 秒。

写这个 bench 的时候还崩了两次，两次都是真坑，都进了自检：

- `subprocess.run(..., text=True)` 读 `--batch` 输出会崩——历史里有图片，**第 1,196,266 字节**处 `UnicodeDecodeError`，而且 `stdout` 变成 `None`，后面 `len(None)` 直接抛。**读 git 对象必须按字节。**
- 我自己写的帧解析断言把 body 长度写成了 `12`，实际是 `14`，`selftest` 当场 `FAILED 39/40`。这条如果没被自检抓住，就会在全量语料上静默错位——帧错位之后所有 blob 的内容都会串门。

---

## 5. 零输入不是干净输入

我实测最容易被忽略的一格：把 MSYS 风格的 `~/ArcReel` 直接交给原生 `python.exe`（本机 git-bash 关闭了路径转换），工具拿到的是一串字面量路径，扫了 0 个文件：

```text
$ python tools/secretleak/secret_leak_audit.py scan "~/ArcReel" --ext py
{"error": "zero_input", "files_scanned": 0}
$ echo $?
4
```

**退出码 4，不是 0。** 这条规矩贯穿四个子命令：

| 退出码 | 含义 |
|---|---|
| 0 | 查过，且干净 |
| 2 | 查过，有发现 |
| 3 | 前置条件不满足（git 不可用等） |
| 4 | 零输入（没东西可扫 ≠ 干净） |
| 5 | 自检失败 |

`boundary` 同样打这条补丁：`--repo` 指到非 git 目录、`--archives` 下没有 zip 时，三个计数器都是 0，第一版会打印 `crossed_boundary=0` 并 exit 0——一个看起来完美的绿灯。现在这种情况返回 `zero_input` + 退出码 4。

---

## 6. 怎么用

```bash
# 只看值形态（默认关闭高熵规则：实测在 5,423 个真实 .py 上精确率 0/242）
python tools/secretleak/secret_leak_audit.py scan <目录> --ext py js ts md yml json

# 身份层：这把钥匙还有几份拷贝、在哪
python tools/secretleak/secret_leak_audit.py copies --vault .env --root ~/proj --root ~/scripts --verbose

# 边界层：三个桶 + 阳性对照（第一次用务必先拿合成仓库跑一遍对照）
python tools/secretleak/secret_leak_audit.py boundary --vault .env --repo . --archives ~/dist

# 自检
python tools/secretleak/secret_leak_audit.py selftest
```

所有输出**默认打码**（`4+…+2 (len=N)`），终端、日志、报告里都不会出现完整值；比对用的是内存里的字节，落盘的是掩码。

---

## 7. 上线检查清单

1. `.env` 里每一个真凭据，都在 `copies` 的账本里出现过一次，且拷贝数是已知的。
2. 「已知的 80 份」要么改造成读环境变量，要么被记进豁免清单（`.secretleakignore`）并写明理由。
3. 提交前跑 `boundary --repo .`，**先跑阳性对照**，确认能抓到 ②③④ 三种形态。
4. 一旦真漏过一次：处置顺序是**吊销/轮换 → 再清历史**，不是反过来。改写历史 (`filter-repo`) 只对没被 clone/fork 的仓库有意义。
5. 值形态层的产出只当待查清单，禁止当作「已确认泄漏」写进报告。
6. `scan` 的扩展名清单要显式给；默认全扫会在 `.git`、`.venv`、二进制上浪费掉大部分时间。
7. `--root` 显式给且可重复；范围没边界的扫描等于没跑（本机家目录 420 秒没跑完）。
8. 零输入必须能被区分：脚本里断言 `files_scanned > 0`，不能只看退出码。
9. 扫描器自身的自检要跑在 CI 上，`selftest` 非 0 就别发布结论。
10. 任何「0 发现」的结论都要附一次阳性对照的读数。
11. 团队仓库把 `.env`、`*.pem`、`*.key`、`secrets/` 放进 `.gitignore` 之前，先跑一次 `boundary` 看历史里有没有已经进去的。
12. 归档产物（zip/tar）单独扫一遍；打包脚本复制文件时最容易把 `.env` 一起带走。

---

## 8. 边界声明

- **值形态规则不认识你业务里的自定义前缀。** 私有部署的 `acme_live_…` 这类不在规则表里，得自己加。
- **`--entropy` 默认关闭是有意的。** 打开后标准库 1,429 个文件从 1 条变成 17 条（16 条高熵 + 1 条 SL005），全是 base64 常量与标识符（`base64.py:256` 的 38 位表、`http/cookiejar.py:890` 的 32 位裸串）——高熵是「像随机」，不是「像秘密」。
- **上下文分类只认 `#` 和 `>>>`。** 模块 docstring 里的示例没有 `>>>` 前缀，会被当成真值（就是第 1 节剩下的那 1 条）。
- **`boundary` 不做历史改写检测。** 它能告诉你「某个 blob 里有这把钥匙」，不能告诉你「已经有人 clone 过了」。后者只能靠平台侧的访问日志与轮换。
- **阳性对照只证明「能抓到这四种形态」**，不证明覆盖率；漏报检测需要另一套（拿已知泄漏的样本回放）。
- **`copies` 只比字节完全相等。** 被重新编码（base64）、被拼接、被截断的拷贝不在账本里。
- **不扫网络文件系统、不跨机器。** 账本只对本机可见的目录成立。
- **读数属本机本次。** 26.8ms/blob 是这台机器的进程创建成本，换机器要重测；今天 0 越界不代表明天 0。

---

## 一句话版

**「代码里有没有 token」是个文本问题，「我的钥匙漏没漏出去」是个位置问题；后者只有两个数字能回答——这把钥匙在本机有几份拷贝，以及其中几份越过了提交/打包这条线。** 值形态扫描给的是待查清单，不是结论；而没有阳性对照的「0 越界」，只是看着像结论。
