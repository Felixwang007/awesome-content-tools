# 写了 7 个字节，磁盘上是 0 字节，`os.path.exists()` 还说 True：Agent 拿标题当文件名的九道边界

一个 Agent 把文章落盘，用标题当文件名：`Episode 3: Undertow.txt`。

`write()` 返回 **7**（写了 7 个字节）。`os.path.exists(路径)` 返回 **True**。日志里一切正常。

而磁盘上的那个文件是 **0 字节**，目录里的名字是 `Episode 3`——后半截 `Undertow.txt` 不在文件名里，它变成了这个文件的一个**未被列出的数据流**（NTFS Alternate Data Stream）。四个读数，三个说"成了"。

这就是"拿用户给的名字当文件名"这件事的真相：**能不能写**、**写了几个字节**、**目录里叫什么**、**别的工具能不能找回来**，是四件不同的事，它们经常给出互相矛盾的答案。下面是 2026-12-14 在本机真实跑出来的读数，工具 `tools/pathlim/path_probe.py` 可重跑复算，`selftest` **23/23** 通过。

环境：Windows 11 `10.0.28000`，CPython 3.11.15，NTFS（`HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 0x1`）；对照环境为 WSL2 里的 Ubuntu（`ext4`，python 3.14.4）与同一台机器的 `/mnt/c`（`drvfs` 挂载的同一块 NTFS）。

## 一、成没成：四个读数给的答案不一样

| 读数 | 值 | 它说明了什么 |
|---|---|---|
| `open(...).write("PAYLOAD")` 返回值 | `7` | 字节进了某个地方 |
| `os.path.exists(path)` | **`True`** | 这个名字"能解析到东西" |
| `os.path.getsize(同名基文件)` | **`0`** | 磁盘上的文件是空的 |
| `name in os.listdir(dir)` | **`False`** | 目录里没有这个名字 |

`os.path.exists` 之所以是 True，是因为 Windows 把 `Episode 3: Undertow.txt` 解析成"文件 `Episode 3` 的 `Undertow.txt` 流"，基文件存在，于是"存在"。于是**最容易写的那条判据（exists）恰恰是这里最不可信的那条**。

最小可用判据只有一条：**写完回到目录里，用 `os.listdir` 数一遍，名字必须逐字节相等**。不是 `exists`，不是不抛异常。

## 二、冒号：唯一一个"三种错误结局"都有的字符

同一段代码（`open(os.path.join(目标目录, name), "w")`），只改 `name`：

| 名字 | 结果 | 目录里实际出现的 | 文件去哪了 |
|---|---|---|---|
| `Episode 3: Undertow.txt` | 写成功 7 字节 | `Episode 3` | 名字被截断，后半截成 ADS，**基文件 0 字节** |
| `log.txt:secret` | 写成功 | 只有 `log.txt` | `secret` 是隐藏流（6 字节），清单不可见 |
| `C:报告.txt` | 写成功 | `报告.txt` | 前缀 `C:` 被吃掉，名字变了 |
| `d:temp.txt` | 写成功 | 什么都没有 | **落到 `D:\temp.txt`**（7 字节）——换了一个盘 |
| `第3集：暗流.txt`（全角冒号） | 写成功 | `第3集：暗流.txt` | 正常，全角冒号是普通字符 |

同一个字符，四种归宿：**截断 + 藏流 / 只藏流 / 丢前缀 / 跨盘写**。前三种都能用"回读 listdir"抓到；第四种连目录都不在同一个盘上，只有对比"目标目录清单"与"实际写入路径"才能发现。

ADS 的另外两个读数也值得记：

- 隐藏流**不随复制走**：`shutil.copy2` 只带走基文件（`ads_survives_copy = False`）；
- 删基文件时流一起消失（`ads_after_delete_base = False`）。

也就是说：拿冒号名当文件名，读回来的是 0 字节文件，复制备份后连那 7 个字节也没了，而**每一步都没报错**。

同一件事在 Linux 上是另一个世界：`ext4` 上 `a:b.txt` 是**合法的独立文件名**（实测 13 个条目里含 `a:b.txt`）。于是"在 Linux 上开发、在 Windows 上跑"的 Agent，会在换了机器以后开始静默丢数据——而且只在带冒号的名字上丢。

顺带一个更隐蔽的：从 WSL 走 `/mnt/c` 在**同一块 NTFS** 上写 `a:b.txt`，`ok=True`，而清单里没有它（12 条 vs ext4 的 13 条）——它同样变成了 ADS。**同一个目录，两个入口，两套命名规则。**

## 三、"255"不是一个数

所有"文件名最长 255"的说法都对，也都错——看你在哪一层问。

| 语料 | Windows（NTFS，255 个 UTF-16 单位） | Linux（ext4，255 **字节**） |
|---|---|---|
| ASCII ×251 + `.txt` | **255 单位，OK** | **255 字节，OK** |
| ASCII ×252 | 256 单位 → `errno 22` | 256 字节 → `errno 36 ENAMETOOLONG` |
| 中文 ×251 + `.txt` | **255 单位 / 757 字节，OK** | — |
| 中文 ×83 + `.txt` | — | **253 字节，OK** |
| 中文 ×84 | — | 256 字节 → 失败 |
| emoji ×125 + `.txt` | 254 单位，OK | — |
| emoji ×62 + `.txt` | — | 252 字节，OK |
| emoji ×63 | — | 256 字节 → 失败 |

**同一个名字，在 Windows 上能建、在 Linux 上建不了，差 3 倍。** 251 个汉字在 NTFS 上是合法的（757 字节），在 ext4 上要 83 个就到顶了。

更糟的是"长度校验"这件事本身：

| 名字 | Python `len(name)` | UTF-16 单位 | 写盘 |
|---|---|---|---|
| `😀` ×126 | 126 | 252 | **成功** |
| `😀` ×130 | **130** | **260** | **失败 `errno 22`** |

`if len(name) <= 255: ok` 这条校验，在 **130** 个字符时就放行了，而磁盘拒绝了它。因为 Python 数的是码点，NTFS 数的是 UTF-16 单位（一个 emoji 算 2 个），Linux 数的是字节（一个 emoji 算 4 个）。**三把尺，三个数，而校验器只需要写错其中一把。**

跨平台唯一安全的做法：**按 UTF-8 字节数算预算，名字 + 扩展名 ≤ 251 字节**（给不同文件系统的差异留余量），换算成中文约 **≤83 字**。

## 四、名字"看起来一样"不等于"是同一个文件"

拿一个典型的 Agent 场景：同一篇文章被重试两次，标题里带了大小写差异和尾部空格。

实测连写四个名字：

```
报告终稿.txt
报告终稿.TXT
报告终稿.txt.
报告终稿.txt␠      （尾部一个空格）
```

结果：目录里**只有 1 个文件**，四次 `getsize` 全部相等。尾部点、尾部空格、大小写，全部被 NTFS 吃掉。上一篇文章的一条更正因此**无声覆盖**了原稿，而两次写都是"成功"。

单独测：

| 名字 | 目录里实际出现 |
|---|---|
| `a.` | `a` |
| `a ` | `a` |
| `a...` | `a` |
| `a..b` | `a..b`（中间的点点保留） |
| `...` | **`PermissionError errno 13`** |

对照组 `ext4`：`a.` 与 `a` 是**两个不同的文件**（清单 13 条里两个都在），`Report.md` 与 `report.MD` 也各自存在。

所以"同一篇文章"在 Windows 上可能是一次覆盖，在 Linux 上是两份副本——**取决于哪天跑，而不是取决于代码**。

## 五、非法字符：真正非法的只有六个

Windows 上实测（每一项都是单独一次 `open`）：

| 名字里的字符 | 结果 |
|---|---|
| <code>&lt;</code> <code>&gt;</code> <code>&quot;</code> <code>&#124;</code> <code>?</code> <code>*</code> | `OSError errno 22 EINVAL`（写不进去） |
| `\x01` `\x1f` `\x7f` | **允许**，能建出乱码名字 |
| `CON.txt` `PRN.txt` `AUX.txt` `NUL.txt` `COM1.txt` `LPT1.txt` `COM0.txt` `CLOCK$.txt` | 普通文件，正常读写 |
| 裸 `CON` / `NUL` / `AUX`（无扩展名，强制 `\\?\` 前缀） | `OSError errno 22`（本机无法建出这个名字） |
| `ext4` 上全部以上字符 | **全部合法**（`what?.txt`、`a*b.txt`、`a"b.txt`、`CON.txt` 都建成了普通文件） |

结论很反直觉：**危险的不是那些会报错的字符，而是那些不报错却改变含义的字符**（冒号、尾部点、尾部空格），以及那些能建出来但没人打得开的名字（控制字符）。

## 六、NFC 与 NFD：两个肉眼相同、字节不同的名字

`café.md` 有两种写法：NFC（`é` = 1 个码点，7 个码点总计）与 NFD（`e` + 组合重音符 = 8 个码点）。

| 文件系统 | 清单里几条 |
|---|---|
| NTFS | **2 条**（两个并存） |
| ext4 | **2 条**（两个并存） |

**两边都不归一化**，于是"同一篇文章"会分裂成两个文件：归一化形式取决于文本从哪来（macOS 的输入法/文件名默认 NFD）。清单里两条名字在终端里看起来完全一样，`diff` 不出来。

（未测：APFS / HFS+ 的行为——它们在文件系统层做归一化，理论上会坍缩成一条。这条属于边界声明，不作为读数。）

## 七、同一个深路径，六个工具三个判决

把 2797 字符深的目录建出来（文件名合计 2808 字符），同一个文件、同一台机器：

| 动作 | 结果 |
|---|---|
| Python `open()` 裸调 | **OK** |
| Node `fs.writeFileSync` | **OK** |
| `cmd` 重定向 `> file` | rc=0，文件存在 |
| `cmd` 跑脚本文件（`type` 那个 py） | rc=0，输出正确 |
| `git add`（默认） | **rc=128** `could not open directory 'd00xxx...'` |
| `git -c core.longpaths=true add` | **rc=0** |
| `subprocess(cwd=深目录)`（裸路径与 `\\?\` 前缀都是） | **`NotADirectoryError WinError 267 目录名称无效`** |
| `shutil.copy2` | OK |
| `zipfile` | OK（5609 字节） |
| `tarfile` | OK（10240 字节） |
| `os.walk` | 见到 9 个文件 |
| `shutil.rmtree(裸路径)` | OK，目录消失 |
| `shutil.rmtree("\\\\?\\" + 路径)` | **`FileNotFoundError WinError 3`** |

三个判决：**能写、能打包、能删**；**git 默认不认**；**新进程进不去那个目录当 cwd**。

第一条（能不能写）依赖一个注册表开关：本机 `LongPathsEnabled = 0x1`，所以 123 到 2807 字符逐级测下来**全部成功**。在没开这个开关的机器上，同样的代码会在 260 处开始失败——**"我这儿能跑"在这里是环境属性，不是代码属性**。

第二条（git）是最常踩的：Agent 把产物写进深目录，`git add` 报 `could not open directory`，看上去像"文件不存在"，实际是 git 的路径限制，加一行 `core.longpaths=true` 就好。

## 八、"拼接"和"逃逸"是两件事

`os.path.join` 在 Windows 上有一组反直觉规则（实测）：

| 基目录 | 子串 | `ntpath.join` | `posixpath.join` |
|---|---|---|---|
| `base` | `/etc/passwd` | `\etc\passwd`（**盘根相对**，不是 `/etc/passwd`） | `/etc/passwd` |
| `base` | `C:\Windows\win.ini` | `C:\Windows\win.ini`（**丢弃基目录**） | `base/C:\Windows\win.ini` |
| `base` | `sub/../../etc/passwd` | `etc\passwd` | `etc/passwd` |

`pathlib` 也一样会丢基目录，而且它自带的"逃逸判据"会在最该报的地方报 False：

| 表达式 | 结果 | `escaped` |
|---|---|---|
| `PurePosixPath('/safe/dir') / '/etc/passwd'` | `/etc/passwd` | **True** |
| `PurePosixPath('/safe/dir') / '../../etc/passwd'` | `/safe/dir/../../etc/passwd` | **False**（实际解析到 `/etc/passwd`） |
| `PureWindowsPath('C:\safe\dir') / 'C:\Windows\x'` | `C:\Windows\x` | True |
| `PureWindowsPath('C:\safe\dir') / '..\..\x'` | `C:\safe\dir\..\..\x` | **False** |

`..` 不会被 pathlib 判成逃逸，因为它没有解析（resolve）。**判据必须落在"解析之后还在不在基目录里"，而不是"像不像绝对路径"。**

实测在 `root/a/b` 里写 `../../escaped.txt`：文件落到 `root/escaped.txt`，`root/a/b` 里什么都没有（`landed_outside = True`）；而 `'..'` 在朴素清洗器里如果只被替换掉分隔符就没事，如果只被 `strip('/')` 掉就逃出去了——**清洗器写对了是运气，判据写对了才是工程**。

一条能用的判据（实测通过）：

```python
def stays_inside(base_dir: str, candidate: str) -> bool:
    base = os.path.realpath(base_dir)
    return os.path.commonpath([base, os.path.realpath(candidate)]) == base
```

实测：`../../escaped.txt` → False，`ok.txt` → True，`/etc/passwd` → False，`C:/Windows/x` → False。

## 九、给 Agent 的九条落地规矩

1. **永远不要用用户给的名字直接当文件名。** 先过一层生成器：ASCII 冒号、`<>"|?*` 全部替换（不是删除，删除会把 `a:b` 和 `ab` 撞成一个）；全角标点保留。
2. **去掉尾部所有点与空格**，并且**去掉后重新检查是否与已有名字冲突**（`报告.txt.` 与 `报告.txt` 是同一个文件）。
3. **长度预算按 UTF-8 字节算**，名字 + 扩展名 **≤ 251 字节**；需要给中文留空间时按 83 字算。校验器里**不要**出现 `len(name) <= 255`。
4. **写完回读 `os.listdir`**，要求名字逐字节相等。`exists()` 和"没抛异常"都不算。
5. **写完核对字节数**：`os.path.getsize(实际写入路径)` 必须等于 `write()` 的返回值。前面那个 0 字节文件就是这么发现的。
6. **归属判据用 `realpath + commonpath`**，不要用"以 `/` 开头"或 pathlib 的 `escaped`。
7. **写文件的工具链和读文件、打包、提交的工具链要各测一次**：git 默认不认长路径，`subprocess(cwd=深目录)` 直接 `WinError 267`，而 Python 自己读写全通。
8. **文件名里不要出现 ASCII 冒号**，尤其在跨平台项目里——它是唯一一个会把你写到另一个盘、或者把内容藏进另一个流的字符。
9. **落盘前后都记一条**：`(目录清单里的名字, 字节数, 实际路径)`。三格里任一格对不上，就是不成功，不管退出码是多少。

## 十、可复跑与边界声明

```bash
python tools/pathlim/path_probe.py selftest     # 23/23，纯断言，不依赖外部状态
python tools/pathlim/path_probe.py all          # Windows：名字规则 + 路径长度 + 拼接
wsl python3 tools/pathlim/path_probe.py linux   # ext4 与 drvfs 对照
```

退出码：`0` 全部按预期 / `2` 实测与内部预期不符 / `3` 前置条件不满足 / `5` 自检失败。纯标准库，写盘只在临时目录内，结束即清理。

边界（以下都不是读数）：

- 只测了 **NTFS（本机，`LongPathsEnabled=1`）与 WSL2 的 ext4 / drvfs**；未测 macOS APFS / HFS+、SMB 网络盘、FAT32/exFAT、大小写敏感的 NTFS 目录、OneDrive/网盘同步盘。
- 路径长度结论**依赖那个注册表开关**；开关为 0 的机器上边界在 260，本次没有复测。
- 裸设备名（`CON`/`NUL`）本次观测到的是 `errno 22` 拒绝，**没有**复现"内容写进控制台"的历史行为；带扩展名的 `CON.txt` 等是普通文件。
- emoji 用的是 `😀`（U+1F600，UTF-16 代理对 / UTF-8 四字节）；其它码点分布（例如 3 字节 UTF-8 的非 BMP 字符）未逐个测。
- 所有读数属于**本次、本机、这两个文件系统**。换机器请重跑 `all`，不要引用本文的数字当结论。
