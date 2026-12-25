# 解压别人给的 tar/zip 前先过四道闸：3.11 会把文件写到上一级，3.14 整包拒收，zip 还会静默覆盖

一个 Agent 被叫去「把下载的 artifact 解开」「把用户上传的 zip 处理一下」，最省事的写法是这两行：

```python
shutil.unpack_archive(src, dest)        # tar / tar.gz / zip 全都吃
```

或者：

```python
with tarfile.open(src) as tf:
    tf.extractall(dest)
```

这两行都「能跑」：正常的包解开，文件都在，单元测试全绿。区别在于**包是别人给的**——包里的名字和链接指向哪儿，写包的人说了算。

本机实测（2026-12-23）：一个只多写了 `../` 的 tar，在 CPython **3.11.15** 上把 `rel_escape.txt` 写到了目标目录的上一层，而同一份包在 **3.14.9** 上整包拒收（`OutsideDestinationError`）。tar 还有一个更硬的构造：**硬链接成员**——解出来的 `stolen.txt` 不是副本，`os.path.samefile()` 返回 `True`，往包里那个文件写一个字，包外那份 `secret.txt` 跟着变。

zip 那一半是另一种画风：`extractall` 自己会把 `../` 和绝对路径都削平，但 `extractall` 没覆盖到的路径（比如手写循环）照样越界；同一包里重名、只差大小写、尾随点，全都**不报错地静默覆盖**，3 条进去 2 个文件出来。

下面是本机真跑出来的读数，工具 `tools/archive/archive_probe.py` 可重跑复算，`selftest` **30/30**（3.11.15）/ **29/29**（3.14.9）通过。

环境：Windows 11 `10.0.28000`，CPython 3.11.15（venv，`archive_probe.py selftest` 主跑）与 3.14.9（同一份脚本再跑一遍对比）。所有逃逸实验都在临时沙盒里做：逃逸目标只到目标目录的**兄弟目录**，从不指向盘根。

## 一、同一个 tar，两个小版本两种结局

包内就三样东西：一个 `../rel_escape.txt`、一个绝对路径成员、一个 `ok.txt`。同一份 `extractall(dest)` 在两份 CPython 上的读数：

| 包内构造 | 3.11.15 结果 | 3.14.9 结果 |
|---|---|---|
| `../rel_escape.txt` | 越界写成，目标目录里只有 `ok.txt` | `OutsideDestinationError`，目标目录 **空**（连 `ok.txt` 都不解） |
| 绝对路径成员 | 写在绝对路径那个位置，`inside=['ok.txt']` | `AbsolutePathError`，目标目录空 |
| 硬链接成员 → `../secret.txt` | 解出 `stolen.txt`，`samefile=True`，改它包外文件变 `CHANGED` | `LinkOutsideDestinationError` |
| `sub/../../nested_escape.txt` | 越界写成，`inside=['inside.txt']` | `OutsideDestinationError` |
| `shutil.unpack_archive(...)` | 越界写成（与 `extractall` 同一条路） | `OutsideDestinationError` |

三个细节值得单独记：

1. **3.14 的默认是拒收，不是过滤。** `OutsideDestinationError` 一抛，整个 `extractall` 就停了——包里那些合法成员也没解出来。这就是「fail-closed」的代价：调用方必须准备好「整包没解」这个分支，不能假设「坏的被跳过、好的还在」。
2. **`shutil.unpack_archive` 是同一扇门。** 它内部就是 `tarfile.extractall`，3.11 上一样中招，3.14 上一样被拦。换成这个「更高级」的 API 并不会多一道检查。
3. **绝对路径那次是真写出去的。** 探针第一版用成员 `/abs.txt` 试了一次，文件真的落在 `C:\abs.txt`（随后删除）。发布版把绝对路径目标限制在沙盒内，工具里看不到指向盘根的成员——因为**它不需要指向盘根也已经证明了这一点**。

## 二、最有意思的一格：硬链接不是副本

`..` 越界是「写到别处」，硬链接是另一类事：

```
inside: ['stolen.txt']        # 目标目录里看着就是本包解出来的一个普通文件
os.path.samefile(stolen, secret) -> True
open(stolen,'w').write('CHANGED')  ->  包外 secret.txt 内容变成 CHANGED
```

它没有越界写，`extractall` 也不需要往目标目录外面写字节——它只是在目标目录里**建了一个指向外面那个文件的门**。之后任何对这个「包内文件」的读写，都在动包外那份。做「解包后扫描包里有没有敏感信息」的流程，扫的就是外面那个文件。

3.14 上这一格是 `LinkOutsideDestinationError`，同一条闸。

## 三、闸门位置：在 helper 里，不在格式里

zip 侧的 `extractall` 是自己削的：成员叫 `../zslip.txt`、`/abs_head.txt`，解出来三个文件全落在目标目录里（`['abs_head.txt','ok.txt','zslip.txt']`），上一级没有 `zslip.txt`。看起来挺安全。但那条保护写在 `zipfile._extract_member` 里，**不是 zip 格式的限制**。一旦有人不调 `extractall` 而是自己写循环（很常见的「我要控制进度/只解某些成员」）：

```python
with zipfile.ZipFile(p) as z:
    for n in z.namelist():
        dst = os.path.join(tgt, n)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with z.open(n) as src, open(dst, "wb") as f:
            shutil.copyfileobj(src, f)
```

实测结果：`parent_has_zslip: True`，`inside: ['ok.txt']`——逃出去了。**同一份包，同一个解释器，只因为没走那个 helper 就翻转了。** 这就是为什么「zip 会被 sanitize」不能当成一条通用结论去背。

`\` 分隔的名字在 Windows 上会被 `zipfile` 读的时候归一成 `/`（`namelist` 变成 `../bs.txt`），然后走同一条 sanitize 路——实测没逃出去，`inside=['bs.txt']`、`parent_escaped=False`。Windows 上这一格是关着的，但关上它的是归一化，不是拒绝。

## 四、zip 的五个静默覆盖（不报错、不留警告）

这三条都是 `zipfile` 的常规行为，`extractall` 会打印 `UserWarning: Duplicate name` 或干脆什么都不说：

| 包内条目 | 磁盘结果 | 读到的内容 |
|---|---|---|
| `a.txt`(FIRST) + `a.txt`(LAST) | **1 个文件** | `LAST`；`namelist()` 里是 2 条，按名字读、按下标 `namelist[0]` 读都给 `LAST` |
| `Readme.txt`(UPPER) + `readme.txt`(lower) | **1 个文件** `Readme.txt` | `lower`（后写的赢，无警告） |
| `data.txt`(normal) + `data.txt.`(dot) + ` data.txt`(space) | **2 个文件** | `data.txt` 的内容是 `dot`（尾随点被 Windows 剥掉，撞上正主并覆盖）；` data.txt` 前导空格保留 |

「3 条进去 2 个出来」这件事对流水线的影响不是安全，而是**对账**：清单说有 3 个产物、磁盘上 2 个、哪个是哪个取决于顺序。做「解包后校验文件数」的 Agent，会在这里得到「数量对不上」而不是「包有问题」。

## 五、名字编码：Python 看到的是乱码，资源管理器看到的是中文

老工具打的 zip（flag bit 11 = 0，文件名按 GBK 字节写）在这个环境里是这样：

| 谁读 | 看到的名字 |
|---|---|
| `zipfile`（3.11.15） | `╨▐╕┤╖╜░╕ 2026.txt` |
| PowerShell `Expand-Archive` | `修复方案 2026.txt` |
| 恢复式 `n.encode('cp437').decode('gbk')` | `修复方案 2026.txt` |

`getinfo(n).flag_bits & 0x800` 是 `False`，这就是「没声明 UTF-8」的判据。所以判断一个中文包名字可不可信，不要看能不能 `open()`，先看那一位。

注意这不是「Python 有 bug」：zip 规范里没有声明编码时读法由实现决定，Windows 按本地代码页（本机 GBK），`zipfile` 按 cp437。两边都「对」，只是**同一份字节被两个工具读成了两个文件名**——如果解包方和校验方用不同实现，就会出现「明明有这个文件却找不到」。

## 六、时间戳：zip 解出来的是「刚刚新建」

| 项目 | 源文件 | zip 内存储 | 解出后 |
|---|---|---|---|
| 时间 | `2026-12-23T13:14:15.987Z` | `date_time = (2026,12,23,21,14,14)` | `2026-12-23T06:08:04Z`（解压时刻） |
| tar | 同上 | — | `2026-12-23T13:14:15.987Z`（微秒级还原） |

zip 侧两处损失叠在一起：**存的是本地时间**（UTC 13:14 → 21:14）+ **2 秒粒度且向下取整**（15.987 → 14）。更关键的是 `zipfile.extractall` **根本不回写 mtime**，所以解出来的文件时间戳是解压那一刻。tar 这边 `extractall` 会把 mtime 还原到微秒（`restored: True`）。

依赖「文件时间」做判定的流程——增量同步、`make`、构建缓存、「这个文件是上次构建产出的」——解一次 zip 就全变成新的了。要用 zip 带过来的时间，只能自己读 `ZipInfo.date_time` 再 `os.utime()`。

## 七、一颗 64MiB 的包：65KB 进来，64MB 落地

```
原大小 67,108,864 B  →  zip 65,348 B，ratio 1026.9
压缩 0.156s，解压 0.093s
header: file_size=67,108,864  compress_size=65,232
```

`zipinfo.file_size` 是**声明值**，在解任何字节之前就能读到，所以大小闸门可以做成「先算总声明大小，超上限整包拒收」，代价是 0。等解完再看磁盘，就是拿带宽和磁盘换这个数字。

## 八、四道闸：`guard` 子命令

`archive_probe.py guard <archive> <dest> [--max-bytes N] [--max-entries N]` 先验包再解包，`ok=False` 时**一个文件都不写**：

| 代码 | 拦什么 |
|---|---|
| `GUARD001` | tar 成员是绝对路径（含盘符） |
| `GUARD002` | 成员名里有 `..` 段（`/` 或 `\` 分隔都算） |
| `GUARD003` | 链接成员（symlink/hardlink）解析后落在 dest 之外 |
| `GUARD004` | 声明总大小超 `--max-bytes`（默认 256MiB） |
| `GUARD005` | 条目数超 `--max-entries`（默认 20000） |
| `GUARD006` | 重名 / 只差大小写 / 归一化后撞名 |
| `GUARD007` | 设备成员（char/block/fifo） |

`selftest` 里给它留了 6 条断言：`../` tar 拒收、硬链接 tar 拒收、重名 zip 拒收、超上限 zip 拒收、干净 tar 通过、干净 zip 通过——**既验「该拒的拒了」，也验「该过的过了」**（只有拒收断言的话，一个永远返回 False 的实现也能全绿）。

真正解包那一步它用的是 `extractall(dest, filter="data")`（本机 3.11.15 与 3.14.9 上该参数都在），所以即使成员检查有漏，还有标准库兜底。

## 九、可复跑与边界声明

```bash
python tools/archive/archive_probe.py selftest          # 30/30（3.11.15）/ 29/29（3.14.9）
python tools/archive/archive_probe.py tar    [--json f]
python tools/archive/archive_probe.py zip    [--json f]
python tools/archive/archive_probe.py bomb   [--mb 64] [--json f]
python tools/archive/archive_probe.py guard  <archive> <dest> [--max-bytes N] [--max-entries N]
python tools/archive/archive_probe.py compare          # 同一份电池在 PATH 的 python3 上再跑一遍
```

退出码：`0` 正常 / `1` selftest 失败或 guard 拒收 / `2` 参数错。纯标准库。
本次读数存于 `tools/archive/results/{tar_311,tar_314,zip_311,zip_314,bomb_311,compare_311_314}.json`。

边界（以下都不是读数）：

- 读数属**本机本次**：Windows 11 `10.0.28000` 的 NTFS 卷 + CPython 3.11.15 / 3.14.9。**POSIX 上 symlink 成员那一格没测**（本机非提权会话建不了 symlink，实测 tarfile 在 symlink 成员上直接报错退出）；3.9/3.10 等更老版本的 tarfile 没测。
- **3.12 / 3.13 没测**。本机只有 3.11.15 与 3.14.9 两个解释器。`filter` 参数在 3.11.15 上存在且默认 `None`、3.14.9 上默认 `data` 是实测的；中间两个小版本的默认值请自己跑 `compare`。
- 「zip 重名读出来是 LAST」是在 CPython 上测的，`namelist()` 返回两条、`read()` 与 `open(namelist[0])` 都给 `LAST`。**自己解析中央目录取第一条的第三方工具**看到的是 `FIRST`——这格没测，别当结论用。
- 大小写冲突只在**大小写不敏感**的卷上会撞；本次卷是 NTFS 默认设置。大小写敏感的 POSIX 卷上这是两个正常文件。
- 尾随点/前导空格是 Windows 语言层（Win32 路径规范化）的行为，不是 zip 规范；换 POSIX 就是原样两个名字。
- 「legacy GBK」那份包是我按 zip 规范**手写**的（flag bit 11=0，名字给 GBK 字节），不是从某个真实老工具下载的样本。对照的 `Expand-Archive` 结果依赖本机代码页是 zh-CN。
- 炸弹读数用的是 64MiB 零字节 + `ZIP_DEFLATED`：ratio 1026.9 是这个构造的下限附近，**别当成压缩比上限**（嵌套 / 预压缩数据能更高）。只测了 zip，没测 tar.gz/bz2/xz 的比。
- `guard` 的成员检查按名字做，没做「解到一半发现链接指向变了」的 TOCTOU 防御，也没防「同一路径先建目录再写文件」这类节奏问题。`filter="data"` 是本机标准库实现，没有对抗性测试（没验证它对硬链接的处理规则是否与 `GUARD003` 完全一致）。
- 本文所有时间都是墙钟单次测量，没做重复取中位数、没做并发。`extract_sec` 会被文件系统缓存影响。
- 没做「用户上传路径」的完整链路实测：本文只验证 python 侧的 API 行为，**没有**验证 Web 框架里的临时目录、上传大小限制、杀毒扫描等外围环节。
- `tools/archive/results/*.json` 里的绝对路径是临时沙盒路径（`arcprobe_xxx`），已随沙盒删除。

数字只属本机本次。换机器、换 CPython 小版本、换卷，请重跑 `selftest` 与 `compare`。
