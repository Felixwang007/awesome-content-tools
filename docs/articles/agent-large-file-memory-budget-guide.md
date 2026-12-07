# 120 MB 的日志要 515 MB 才读得动：九种读法九个峰值，限额 300 MB 时它报的是 `TypeError`

Agent 接到一句话：「看下这个日志，为什么昨天同步失败了」。

它选了最自然的一行：`text = Path("app.log").read_text()`。

文件 120 MB。脚本跑完，什么都没打印，进程退出码 1。如果你在容器里跑，通常连退出码都看不到——沙箱直接把它杀了。

同一份文件，换成逐行读，19 MB 就够，还更快（0.26 s vs 0.29 s）。

下面每个读数都是 2026-12-07 在本机（Windows 11 10.0.28000 / CPython 3.11.15 / 64 位 / NTFS / 32 GB 内存）真跑出来的。工具 `tools/mem/bigfile_probe.py` 可重跑复算，`selftest` 15/15。夹具是自己生成的两份日志（30.04 MiB / 352,000 行，120.01 MiB / 1,406,000 行，平均每行 89.5 字节、70.3 个字符），外加一份 120 MiB 的 JSON 与等量 JSONL。

## 一、先把「读一个文件」拆成九种动作

同一个 120 MB 文件，九种读法，九个峰值。表的最后一列是我最想让你看的：**整读并不更快**。

| 读法 | 峰值工作集 | 相对文件 | 耗时 | 说明 |
|---|---|---|---|---|
| `for line in fh` 逐行迭代 | **18.0 MB** | 0.15× | 0.26 s | 流式，峰值 ≈ 解释器基线 |
| 二进制分块 `fh.read(1MB).count(b"\n")` | **19.8 MB** | 0.17× | **0.08 s** | 不做解码，最快 |
| `mmap` + 分块 `count` | 138.9 MB | 1.16× | 0.11 s | 映射页算 RSS，但不占提交量 |
| `fh.readlines()` | 327.2 MB | 2.73× | 0.34 s | 每行一个 str 对象 |
| `Path.read_bytes().decode()` | 327.6 MB | 2.73× | 0.10 s | 字节 + 整串 |
| `Path.read_text()` | **514.9 MB** | **4.29×** | 0.29 s | 字节 + 分块串 + 拼接串 |
| `fh.read().splitlines()` | 518.5 MB | 4.32× | 0.29 s | 整串 + 行列表 |
| `subprocess.run(capture_output=True)` | 234.0 MB | 1.95× | 0.22 s | 抓 120 MB 输出（bytes） |
| 同上 + `text=True` | **515.1 MB** | 4.29× | 0.38 s | 再解码一份 str |
| `json.load` 读 120 MB JSON | 509.2 MB | 4.24× | 1.08 s | 35.3 万条记录对象 |
| 逐行 `json.loads`（JSONL） | **17.8 MB** | 0.15× | 0.77 s | 同等内容，峰值回到基线 |

基线（一个只 import 了标准库的空 Python 进程工作集）是 17.8 MB。所以「流式读法占 18 MB」不是它省到了 0，而是它**根本没有文件大小的项**。

两份不同大小的文件一比，这条更硬：

| 读法 | 30.04 MiB | 120.01 MiB | 斜率（每多 1 MB 文件） |
|---|---|---|---|
| 逐行迭代 | 18.1 MB | 18.0 MB | **≈ 0** |
| 分块 count | 19.9 MB | 19.8 MB | **≈ 0** |
| `mmap` 扫描 | 48.9 MB | 138.9 MB | 1.00 MB |
| `capture_output`（bytes） | 78.5 MB | 234.0 MB | 1.73 MB |
| `readlines` / `read_bytes` | 96.6 / 97.2 MB | 327.2 / 327.6 MB | 2.56 MB |
| `read_text` / `capture_text` | 142.0 / 142.7 MB | 514.9 / 515.1 MB | **4.14 MB** |

斜率 4.14 的意思是：**文件每多 1 MB，进程要多占 4.14 MB**。它们不是同一个数量级，差的是一个常数。

## 二、4.14 倍和 2.56 倍，不是玄学，是三个可验的加数

先把字符和字节的关系称出来：这份日志 125,837,000 字节解码出 98,841,800 个字符，**0.785 字符/字节**。日志里有中文，所以 CPython 的紧凑表示退化成每字符 2 字节（`sys.getsizeof` 实测：`51 + 2×字符数`，纯 ASCII 串是 `51 + 1×字符数`）。

于是每个「文件字节」在内存里的成本可以逐项算：

| 项 | 每文件字节的成本 | 怎么验的 |
|---|---|---|
| 原始 bytes 缓冲 | 1.00 | `read_bytes()` 峰值 = 2.56×，减去下面的 str 项正好 1.0 |
| 解码后的整串 str | 0.785 × 2 = **1.57** | `read_bytes().decode()` = 1.00 + 1.57 = 2.57×（实测 2.56×） |
| `read_text()` 的中间分块串 | **+1.57** | `read_text()` 4.14× − `read_bytes()` 2.56× = 1.58× |
| **合计（`read_text`）** | **4.14** | 实测斜率 4.14，两点各差 0.2 MB 以内 |

`read_text()` 走的是 `TextIOWrapper.read()`：它先把字节按块读进来做增量解码，把每块的结果塞进一个列表，最后 `"".join(parts)` 再拼出一整串。于是同一批字符在内存里存在过两份——**列表里的块**和**拼好的整串**——峰值撞在 join 的那一刻。

`readlines()` 的 2.56 倍是另一套账，按行算：

```
每行成本 = str 头 51 B + 2 B × 70.3 个字符 + 列表指针 8 B ≈ 200 B
200 B ÷ 89.5 B/行 ≈ 2.23 倍
× 列表扩容的 1.125 倍 ≈ 2.5 倍（实测 2.56）
```

**这条公式最重要的推论是：行越短，`readlines()` 越亏，而且会亏到比 `read_text()` 还狠。** 我另造了两份纯 ASCII 夹具验证（各 30 MB）：

| 夹具 | 每行字节 | 行数 | `readlines` 峰值/倍率 | `read_text` 峰值/倍率 |
|---|---|---|---|---|
| 20 字节/行（短行） | 20 | 1,575,000 | **157.6 MB / 5.25×** | 78.4 MB / 2.61× |
| 200 字节/行（长行） | 200 | 160,000 | 60.1 MB / 1.97× | 79.4 MB / 2.60× |

同样 30 MB，仅仅把行从 20 字节拉长到 200 字节，`readlines` 的倍率就从 5.25 掉到 1.97——**翻转了 2.7 倍**，而 `read_text` 几乎不动（2.61 → 2.60）。按公式验算：短行 79 B/行 ÷ 20 B = 3.95×，长行 259 B/行 ÷ 200 B = 1.30×，比值 3.0 倍，与实测的 2.7 倍同量级（差额是列表扩容比例随元素数变化）。

这解释了为什么**日志文件**比**正文文件**更容易把 `readlines()` 撑爆：日志恰恰是多行、短行。也解释了为什么「按行读一个 500 MB 日志」的脚本，在自己机器上跑得好好的，换到行更短的机器日志（每行 40–60 字节的访问日志）就 OOM——同样的字节数，行数翻了 3 倍，每个行头都是纯开销。

顺带一个对照：纯 ASCII 文件里 `read_text` 的边际成本只有约 2.0 MB/MB（字节 1.0 + 整串 1.0），比含中文日志的 4.14 低一半——**那 2.14 全是「非 ASCII 字符要用 2 字节/字符」付的**。

`json.load` 的 4.24 倍是第三种账：35.3 万个 dict、字符串、列表，每个对象都有头。它不是「文件 + 一份」，而是「文件 + 一棵对象树」。

## 三、把内存限额真的加上去：崩的样子不是 `MemoryError`

峰值读数只能说明「会吃掉多少」，不能说明「到多少会死」。Windows 上没有 `ulimit`，但有 Job Object：给子进程设 `JOBOBJECT_LIMIT_PROCESS_MEMORY`，超了就是分配失败。

同一个 120 MB 文件，两档限额，各跑一遍：

| 读法 | 限额 300 MB | 限额 128 MB |
|---|---|---|
| `read_text` | rc=1，`MemoryError`，0.13 s | rc=1，`MemoryError`，0.10 s |
| `splitlines` | rc=1，`MemoryError`，0.12 s | — |
| `readlines` | rc=1，`MemoryError`，0.49 s | rc=1，`MemoryError`，0.22 s |
| `capture_text` | rc=1，**0.34 s**，但报的不是 `MemoryError`（见下） | — |
| `capture_bytes` | — | rc=1，但**先卡了 300.01 s** 才被我超时杀掉 |
| 逐行迭代 | **rc=0**，峰值 19.19 MB，0.34 s | **rc=0**，峰值 19.24 MB，0.37 s |
| 分块 count | **rc=0**，峰值 21.32 MB，0.17 s | **rc=0**，峰值 21.19 MB，0.18 s |
| `mmap` 扫描 | **rc=0**，峰值 145.72 MB | **rc=0**，峰值 146.01 MB |

四个细节值得单独说，因为它们决定了 agent 会怎么「误诊」：

**1. 最像线上事故的是 `capture_text`。** 它确实 OOM 了，但 traceback 是这样两段叠起来的：

```
File "subprocess.py", line 1599, in _readerthread
    buffer.append(fh.read())
File "<frozen codecs>", line 322, in decode
MemoryError
Traceback (most recent call last):
  ...
    out["result"] = len(payload)
TypeError: object of type 'NoneType' has no len()
```

`MemoryError` 死在**读线程**里（`subprocess` 的 `_readerthread` 在解码子进程输出时爆掉），主线程拿到的 `r.stdout` 是 `None`，于是抛了个 `TypeError`。**如果你的日志/告警只按 `MemoryError` 过滤，这一条永远抓不到。** 你会看到「代码有 bug：对 None 取 len」，然后去查类型错误，查一整天。

**2. 另一种失败是挂死，不是报错。** 128 MB 限额下 `capture_bytes` 没能在 300 s 内返回：读线程死了以后没人从管道里取字节，子进程写满管道就阻塞，父子一起等着——**OOM 表现为「命令卡住」**。这类事故在 agent 里最容易被记成「超时」，而按超时处理的修法（重试、加大 timeout）只会让它多卡几次。

**3. 峰值超过限额也能跑完：`mmap` 在 128 MB 限额下峰值 146 MB，rc=0。** 因为 Job Object 限的是**私有提交量**，而 `mmap` 那些页是文件映射、可回收、不计入提交。所以「峰值 RSS」和「会不会 OOM」不是同一个数：

- 判断会不会被容器杀：看提交量（私有字节）；
- 判断会不会把整机拖进换页：看工作集。

两者都能用同一套代码量，但**不能互相替代**。写文档时说「本脚本内存占用 ≈ 峰值工作集」是对机器说的真话，对容器可能是假话。

**4. 快崩是好事。** `read_text` 在 0.13 s 内就 `MemoryError`，因为它在一次大分配上直接失败；而 `capture` 路径把失败挪到了线程里，于是从 0.13 s 变成了 300 s。

## 四、这几种写法是怎么混进自动化里的

它们都不是「错误写法」，每一行都在某个场景下是正确选择。问题是它们出现在**文件大小未知**的入口上。

| 出现的地方 | 那句话 | 代价（120 MB 输入） |
|---|---|---|
| 「帮我看下这个日志」 | `Path(p).read_text()` | 515 MB，300 MB 限额下 0.13 s 崩 |
| 「统计一下多少行」 | `len(fh.readlines())` | 327 MB；分块 count 只要 20 MB 且快 4 倍 |
| 「解析这个接口响应」 | `json.load(fh)` | 509 MB；同内容 JSONL 逐行只要 18 MB |
| 「跑一下这个命令看输出」 | `subprocess.run(..., capture_output=True)` | 234 MB（bytes）/ 515 MB（text） |
| 「把结果全读进来排序」 | `f.read().splitlines()` | 519 MB，且必须先有全量才能排序 |

还有两条「看起来安全」的错觉：

- **编辑器能打开 500 MB，不代表脚本能读。** VS Code / `less` 是映射或分页读，它们是流式的；`read_text()` 不是。
- **第二次读变快了，不代表省内存了。** 第二次是文件进了系统缓存，省的是磁盘 I/O；进程的峰值工作集一分不少。

## 五、改成流式：同一份文件 16.6 MB、0.296 秒

需求是「找出 ERROR 行，看几条样本」。逐行读，边读边聚合：

```python
n = 0
samples = []
with open(path, encoding="utf-8", errors="replace") as fh:
    for line in fh:
        if " ERROR " in line:
            n += 1
            if len(samples) < 5:
                samples.append(line[:200])
```

实测：**16.6 MB 峰值（基线 16.3 MB）、0.296 s、命中 351,500 条**。同一件事用 `read_text()` 做，峰值 515 MB、0.29 s——**时间一样，内存 31 倍**。

四条可抄的模板：

```python
# ① 只要行数/字节数：二进制分块，不解码（最快、最省）
n = 0
with open(path, "rb") as fh:
    while chunk := fh.read(1 << 20):
        n += chunk.count(b"\n")

# ② 只要部分行：逐行 + 早退
with open(path, encoding="utf-8", errors="replace") as fh:
    for line in fh:
        if needle in line:
            return line          # 不再读剩下的 119 MB

# ③ 大 JSON：能改格式就改 JSONL，一条一行，逐行 json.loads
#    不能改格式就用 json.JSONDecoder().raw_decode 增量解，别 json.load

# ④ 子进程输出：不要 capture_output，落文件再流式读
with open(out_path, "wb") as out:
    subprocess.run(cmd, stdout=out, stderr=subprocess.STDOUT, check=False)
# 需要尾部 N 行？读文件末尾，或让子进程自己 head/tail
```

`errors="replace"` 不是可选装饰：流式扫描跑到一半撞上一个坏字节，`UnicodeDecodeError` 会把整次扫描废掉，而你本来只是来数 ERROR 的。

## 六、先算预算，再决定用哪种读法

峰值对文件大小是线性的，起点是解释器基线：

```
峰值 ≈ 18 MB + k × 文件大小(MB)

k = 0     逐行 / 分块（流式）
k ≈ 1.0   mmap（工作集，不计提交）
k ≈ 1.7   capture_output（bytes）
k ≈ 2.6   readlines / read_bytes().decode()
k ≈ 4.1   read_text / capture_text（text=True）
k ≈ 4.2   json.load
```

反过来算「这个限额最多能整读多大的文件」（`(限额 − 18) / 4.1`）：

| 容器限额 | `read_text` 能整读的上限 | 流式能读的上限 |
|---|---|---|
| 512 MB | 120 MB（刚好卡在 120 MB 这份文件上） | 磁盘有多大就能读多大 |
| 1 GB | 255 MB | 同上 |
| 2 GB | 514 MB | 同上 |
| 8 GB | 2.0 GB | 同上 |

这就是为什么「本机测试通过、线上容器 OOM」：开发机上 32 GB 内存，120 MB 文件的 515 MB 峰值连 2% 都没占到；同一个脚本进 512 MB 容器，峰值正好贴着天花板，多一条日志就崩。

**入口闸门写一行就够**：拿到文件先 `os.path.getsize()`，超过 `(可用内存 / 4)` 就拒绝整读，改流式或改分片。

## 七、上线检查清单

1. 任何 `read_text()` / `readlines()` / `json.load()` / `capture_output=True`，都要能回答「这个文件最大多大」；答不出来就改成流式。
2. 统计行数用二进制分块 `count(b"\n")`，不要 `readlines()`——本机 0.08 s vs 0.34 s，内存 20 MB vs 327 MB。
3. 大 JSON 优先 JSONL；必须读单个大 JSON 时用增量解码，别 `json.load`。
4. 子进程输出落文件，不要 `capture_output`；确实要抓就设上限（`head`/`tail`/字节截断）。
5. 判断 OOM 别只看 `MemoryError`：`TypeError: object of type 'NoneType' has no len()` 和「命令卡到超时」都可能是它。
6. 容器里限的是提交量，`mmap` 的峰值工作集可以超过限额而照跑；别用峰值 RSS 反推「会不会被杀」。
7. 流式读取一律带 `errors="replace"`，避免单个坏字节废掉整次扫描。
8. 早退：命中就 `return`/`break`，别为了「顺手统计」再扫完全文。
9. 同一个任务要读两遍文件时，先想清楚能不能一遍聚合（本例：计数 + 5 条样本一遍拿到）。
10. 把 `bigfile_probe.py bench` 写进 CI 或上线前自检，量的是**你自己的**文件和你自己的容器限额，不是本文的数字。

## 八、边界声明

- 只测本机：Windows 11 10.0.28000 / CPython 3.11.15 / 64 位 / NTFS / 32 GB 内存。Linux 上 `getrusage(RUSAGE_SELF).ru_maxrss` 的口径与 Windows 工作集不同，绝对值不可直接比较；倍率关系（流式 ≈ 0，`read_text` ≈ 4）是 CPython 的对象布局决定的，跨平台可迁移，但**要用你自己的文件重量一遍**。
- 峰值工作集是**单次运行**的读数，而且不完全可重复：`read_text` 在同一份 120 MB 文件上重复 6 次，读数成两簇——4 次在 **515.3–515.4 MB**，2 次在 **540.4–540.6 MB**（4.29× 与 4.50×）；`readlines` 在 327–349 MB 之间。原因不是代码，是 Windows 会在内存压力下把工作集里的页修剪/压缩掉，峰值工作集因此少算一截。所以：**倍率的量级（0 / 1 / 1.7 / 2.6 / 4.1）稳定，绝对 MB 不承诺。**
- 夹具是「多行、短行、含中文」的日志，这是最容易踩坑的形态，不代表所有文件。纯 ASCII 文件里 `read_text` 的边际成本约 2.0 MB/MB（30 MB 夹具实测 2.60× 总倍率），而同样含中文的日志是 4.14；`readlines` 更极端，20 字节/行 5.25×、200 字节/行 1.97×（同为 30 MB）。**倍率是「文件形态 × 读法」的属性，不是读法自己的属性。**
- 未测：pandas / polars 的 `read_csv`（它们有自己的块读与 dtype 推断开销）、32 位进程（地址空间 2 GB 的天花板比内存更早起作用）、`ijson` 等第三方增量 JSON 解析器。
- Job Object 的进程内存限额限的是私有提交量，不含文件映射页、不含共享 DLL；它和 Linux cgroup 的 `memory.max` 不是同一个度量，不要混着汇报。

## 九、复现

```bash
# 生成夹具（89.5 字节/行、含中文的日志）
python tools/mem/bigfile_probe.py gen   --out C:/tmp/big.log --mb 120
# 九种读法逐个量，子进程隔离，输出峰值/倍率/耗时
python tools/mem/bigfile_probe.py bench --file C:/tmp/big.log --json-out C:/tmp/bench.json
# 单种读法（可被别的脚本调用，输出 JSON）
python tools/mem/bigfile_probe.py one   --file C:/tmp/big.log --mode read_text
# 在 Windows Job Object 限额下跑（300 MB）
python tools/mem/bigfile_probe.py memcap --file C:/tmp/big.log --limit-mb 300 --modes read_text,iterate
# 自检（4 MB 夹具，15 项断言）
python tools/mem/bigfile_probe.py selftest
```

退出码：`0` 正常 / `2` 前置不满足（文件不存在、读法名不认识）/ `3` 自检失败。**「没有输入」和「输入干净」必须能分开**——`bench` 对不存在的文件返回 2，不是打印一张空表然后退出 0。

一条方法论上的提醒：这个工具的第一版自检是**错的**，我把六种读法放在同一个进程里依次测，得到「流式读法也随文件变大」（19.9 MB → 37.8 MB），差点据此否掉整个结论。真相是 CPython 把释放的对象留在自己的 arena 里不还给操作系统，后一种读法继承了前一种的水位。**每种读法必须在新进程里量一次**——这也是为什么所有读数都是 `one` 子命令跑出来的，而 `bench` 只负责派发和汇总。

内存不是「够不够」的问题，是「你打算为同一个字节付几份钱」的问题。字节 1 份、字符 1.57 份、拼接又 1.57 份——`read_text()` 的 4.29 倍，就是这么加出来的。
