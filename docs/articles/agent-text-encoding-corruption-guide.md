# 同一句「中文标题」，bash 发出去是 UTF-8、cmd 发出去是 GBK、PowerShell 落盘是 UTF-16：Agent 的编码在哪一层被换掉

一个 12 字节的中文串，在 Windows 上走四条不同的路，线上收到三种字节，落盘收到三种字节。

更麻烦的是：三种里有两种**不会报错**。接口回 200，文件写得干干净净，等到第二天另一个进程去读，你才知道里面是 `锟斤拷` 或者 `\ufeff#!`。

下面每一行都是 2026-11-23 在本机（Windows 11 / ACP=936 / Python 3.11.15 + 3.14.6 / MSYS2 UCRT64 curl 8.23.0）跑出来的读数，原始字节贴了 hex，可以自己复算。

## 一、出口：同一条 curl，四个调用路径，两种字节

被测字符串 `中文标题`，UTF-8 是 `e4b8ade69687e6a087e9a298`（12 字节），GBK 是 `d6d0cec4b1eacce2`（8 字节）。

起一个把 request body 原样落盘的 server，然后让四条路径各发一次：

| 调用路径 | 线上字节 | 长度 | 服务端按 UTF-8 解出来的 |
|---|---|---|---|
| `bash` 里 `curl -d '{"text": "中文标题"}'`（MSYS2 curl 8.23.0） | `d6d0cec4b1eacce2` | 14 | `{"text": "\ufffd\ufffd\ufffd\ufffd"}` ← **坏** |
| `C:\Windows\System32\curl.exe -d` 同一字面量 | `e4b8ad…e9a298` | 12 | `{"text": "中文标题"}` |
| 先写 UTF-8 文件再 `--data-binary @file` | `e4b8ad…e9a298` | 12 | `{"text": "中文标题"}` |
| `cmd /c curl -d "…"` | `d6d0cec4b1eacce2` | — | curl 自己就 rc=3，`unmatched close brace`，请求根本没发成 |

第二条和第三条先别急着当成「配置对了」。**它不是配置问题，是二进制问题**：同一个 shell、同一句字面量，换一个 curl 可执行文件，字节就换了。

决定性的一测——字面量到底是谁换的：

```
$ printf '中文标题' | od -An -tx1
 e4 b8 ad e6 96 87 e6 a0 87 e9 a2 98      ← bash 看到的是 UTF-8，12 字节
```

bash 手里是干净的 UTF-8。同一串送进 MSYS2 的 curl，出来就是 GBK。也就是说**转换发生在 curl 进程内部**：MSYS2 那个 curl 在把 argv 序列化成字节时用了 ANSI 代码页（本机 `GetACP() = 936`），而 `System32\curl.exe` 没有这一步。

所以「我这条命令在别的机器上是好的」不算证据。字节取决于**哪个可执行文件**，不取决于命令长什么样。

## 二、落盘：四个写入者，三种字节

同一个 `中文标题`，四种最常见的写法：

| 写入方式 | 文件字节 | 长度 | 普通 UTF-8 读者 |
|---|---|---|---|
| `bash: printf '%s\n' '中文标题' > f` | `e4b8ad…e9a298 0a` | 13 | 读得出来 |
| `cmd /c echo 中文标题 > f` | `d6d0cec4b1eacce2 20 0d 0a` | 11 | `invalid continuation byte @0` |
| `powershell -c "'中文标题' > f"`（PS 5.1） | `ff fe 2d 4e 87 65 07 68 …` | 14 | `invalid start byte @0`（UTF-16LE **带 BOM**） |
| `python -c "open(f,'w').write(…)"` | `e4b8ad…e9a298` | 12 | 读得出来 |

第三行是 Agent 最常踩的一脚：`powershell -Command "…" > file.json` 在 PS 5.1 里默认是 UTF-16LE 带 BOM。下一环 `json.load(open(f))` 第 0 字节就炸，报错是 `'utf-8' codec can't decode byte 0xff in position 0`——一个跟 JSON 毫无关系的错误。

第二行也别以为只在中文机器上出现：`GetACP()` 是 936 时 `cmd` 的 `echo` 就是 GBK，容错心大的服务端收下就存了。

## 三、读回：六个失败，附原样报错

同一批文件用六种读法读，日志里看到的东西各不相同，而**它们指向同一个病因**：

```
json.load(utf-8 + BOM)                 JSONDecodeError: Unexpected UTF-8 BOM (decode using utf-8-sig): line 1 column 1 (char 0)
json.load(utf-8-sig, 同文件)            OK  {'t': '中文标题'}
json.load(utf-16 文件, 按 utf-8 读)     UnicodeDecodeError: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte
json.load(gbk 文件, 按 utf-8 读)        UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd6 in position 7: invalid continuation byte
json.load(gbk 文件, 按 gbk 读)          OK  {'t': '中文标题'}
subprocess.run(text=True)              AttributeError: 'NoneType' object has no attribute 'strip'
```

最后一行值得停一下。`subprocess.run(..., capture_output=True, text=True)` 去读一个输出 GBK 的子进程时，异常**不是在主线程抛的**：

```
Exception in thread Thread-1 (_readerthread):
UnicodeDecodeError: 'utf-8' codec can't decode byte 0xd6 in position 0: invalid continuation byte
```

读线程死了，主线程拿到的是 `stdout=None`。于是你看到的报错是 `AttributeError: 'NoneType' object has no attribute 'strip'`，去找 stderr 空空如也。**照这条错误去搜，永远搜不到编码问题。**

还有一个 rc=0 的坑。给一个 `#!/bin/sh` 脚本前面加 UTF-8 BOM，然后 `sh script.sh`：

```
$ sh /tmp/encprobe/bom.sh
/tmp/encprobe/bom.sh: line 1: \ufeff#!/bin/sh: No such file or directory
$ echo $?
0
```

**打印了错误，退出码是 0。** 任何只看退出码的门禁都会判它通过。

## 四、四种 mojibake 家族，只有两种可能救回来

把 `中文` 这一串用四种方式弄坏，再拿 956 篇中文 md、41,874 行含中文的文本逐行做可逆性普查：

| 家族（怎么坏的） | 样子（转义显示） | 41,874 行里能原样还原 |
|---|---|---|
| UTF-8 字节 / cp1252 读者 | `\u00e4\u00b8\u00ad\u00e6\u0096\u0087` | **20.4%** |
| UTF-8 字节 / GBK 读者 | `\u6d93…`（生僻字堆） | **15.5%** |
| GBK 字节 / UTF-8 读者 | `\ufffd\ufffd\ufffd\u00b1\u00ea` | **0.0%** |
| GBK 字节 / cp1252 读者 | `\u00d6\u00d0\u00ce\u00c4` | **0.0%** |

为什么只有 15%~20% 能救：一旦读者的编码表里**有洞**，那一步就已经把信息烧成了 `U+FFFD`（替换字符），后面无论怎么转都转不回来。

- cp1252 有 5 个未定义字节（`81 8D 8F 90 9D`），撞上就没了；
- GBK 读到不合法序列同样吐 `U+FFFD`。

同一批语料里，`U+FFFD` 已经落盘的占 **0.00%**——这是好消息，说明「读坏但没写坏」是常态；也说明只要在写之前查一次，几乎全部可救。

判据很干脆：**看见 `U+FFFD`，别再尝试还原，去重新生成或回滚；没看见 `U+FFFD`，可以机械还原。**

（本文里的 mojibake 一律用 `\u` 转义和 hex 显示。把真实 mojibake 贴进一篇 UTF-8 文档，文档本身就会被下面的体检工具判成 ENC004——这个自指没什么用，但挺说明问题。）

## 五、「往回解码能出中文」为什么不够

最直觉的检测法是：把可疑片段按 cp1252 / GBK 编回去，再按 UTF-8 解，能解出中文就是 mojibake。

这个规则在真实中文上会**疯狂误报**，因为正常中文往回解也会出中文：

```
'实战指南'  --(按 gbk 编回, 按 utf-8 解)-->  '\u7039\u70b4\u93b8\u56e7\u5d21'     两个方向都是「中文」
'\u7039\u70b4\u93b8\u56e7\u5d21' --(同上)-->                    '实战指南'        ← 真正要抓的是这个方向
```

两边都是汉字，光看「是不是中文」没有任何区分度。真正的差别在**用字**：正常文本是常用字，mojibake 是生僻字堆。

于是做了一张常用字表：本机 956 篇中文 md 里 1,287,794 个汉字做字频统计，取前 800 名，覆盖 **91.70%** 的字面出现次数。判别式只有两个阈值：

- 可疑片段侧常用字率 ≤ **0.20**（生僻字堆）
- 还原结果侧常用字率 ≥ **0.60**（读起来像人话）

实测：`\u7039\u70b4\u93b8\u56e7\u5d21`（0.00 / 1.00）判为 mojibake 且还原成 `实战指南`；`实战指南` 本身（1.00 → 被第一道阈值挡掉）不动；`café`、`これは日本語のテキスト` 都不动。

## 六、体检工具：`tools/enc/enc_doctor.py`

零依赖纯 stdlib，9 条规则，`selftest` 26 项断言全过：

```bash
python tools/enc/enc_doctor.py selftest        # 26 passed, 0 failed
python tools/enc/enc_doctor.py scan <目录>     # 0=干净 2=有发现 3=零输入(不是干净)
python tools/enc/enc_doctor.py scan <目录> --json
```

| 规则 | 级别 | 判据 |
|---|---|---|
| ENC001 | HIGH | 不是合法 UTF-8，且按 GBK/GB18030/CP1252 能解出 ≥3 个汉字 |
| ENC002 | HIGH | UTF-8 BOM（带 `#!` 时点明会破坏 shebang）/ UTF-16 BOM |
| ENC003 | HIGH | 已出现 `U+FFFD`（不可逆，别修，重生成） |
| ENC004 | HIGH | mojibake（常用字率双向闸门，过不了不报） |
| ENC005 | MEDIUM | 零宽/双向/软连字符等不可见字符 |
| ENC006 | MEDIUM | 同一文件混用 CRLF / LF / CR |
| ENC007 | MEDIUM | 声明 `coding: gbk`、`charset=gbk`、`encoding=…` 但字节其实是 UTF-8 |
| ENC008 | MEDIUM | C0 控制字符（`\t \n \r` 之外） |
| ENC009 | LOW | NFD 分解形式（跨平台字符串比对会不等） |

### 真实语料上的读数（这一步比自检重要）

自检全过只证明「按我写的样子它会响」，不证明「在真实世界它不乱叫」。三份语料：

| 语料 | 文件数 | HIGH | MEDIUM | LOW | 说明 |
|---|---|---|---|---|---|
| 本仓库 `awesome-content-tools` | 209 | 0 | 0 | 0 | 干净 |
| Hermes 技能库（中文密集） | 1,200 | 2 | 8 | 0 | 两条 HIGH **逐字节复核为真损坏** |
| CPython 3.14 标准库 | 2,368 | 25 | 16 | 2 | **41 条全部落在 `test/` 目录**，生产代码 0 条 |

这张表中间有个插曲：本文初稿有三处把 mojibake 当字面量贴了出来。扫本仓库时，工具在 `docs/articles/agent-text-encoding-corruption-guide.md` 第 112 / 113 / 123 行报了 3 条 ENC004，还原结果全对。改成 `\u` 转义显示后，本仓库才回到 0——所以这一格是「改过之后」的读数，不是「工具不响」。

技能库那两条 HIGH 复核结果：

```
context-length-exceeded-diagnosis.md:79
  bytes: ... ill-formed UTF-8 byte; last read: '\"\xcb\xb5\xd2\xbb\xef\xbf\xbd'` ...
                                                 ^^^^^^^^ GBK 残字节   ^^^^^^^ U+FFFD
clawhub_search_catalog_v1_*.json:1
  "name": "\u00cd\u00bc\u25a1…"  ← 16 个 U+FFFD，原名「图片…」被 GBK 化后截断
```

第一条尤其说明问题：那篇笔记讲的正是「curl 发中文 JSON 报 `parse_error.101`」，而它里面留着的演示字节**本身就是坏的**。损坏被复制到你讲解损坏的文档里——这类污染是会传染的。

标准库那 25 条 HIGH 全在 `test/tokenizedata/`、`test/xmltestdata/`：那是 CPython 故意放的畸形样例（`badsyntax_pep3120.py`、`bad_coding.py`、带 BOM 的 tokenize 夹具）。**在一个成熟代码库上，扫描器的 HIGH 全落在测试夹具里，就是精度合格的形态**；如果 HIGH 散在生产代码里，那是规则该修。

## 七、六条写死的规则

1. **跨进程传中文，只走「UTF-8 文件 + `@file`」或「UTF-8 字节的 stdin」，不走命令行字面量。** 字面量要经过 argv → 宽字符 → ACP 的往返，每一步都可能换编码。
2. **写文件显式 `encoding="utf-8"`，读文件显式 `encoding="utf-8-sig"`。** 后者多花 0 成本，直接吃掉别人留下的 BOM。
3. **禁止用 PowerShell 重定向生成 JSON/配置。** PS 5.1 的 `>` 是 UTF-16LE+BOM；要写就用 `[IO.File]::WriteAllText($p,$s,(New-Object Text.UTF8Encoding $false))`。
4. **`subprocess` 一律 `text=False` 收 bytes，再显式 `.decode("utf-8", "replace")`。** `text=True` 会让解码异常死在读线程里，主线程只拿到 `None`。
5. **看见 `U+FFFD` 就重生成，不要试图还原。** 它是不可逆标记，不是乱码。
6. **门禁不能只看退出码。** 带 BOM 的 shell 脚本会「打印错误 + 退出码 0」，断言要落在产物上（字节、行数、解码结果）。

## 附：一条命令自查

```bash
# 我这个目录里有没有已经坏掉的文本？
python tools/enc/enc_doctor.py scan . --json | python -c "import sys,json;d=json.load(sys.stdin);print(d['by_rule'] or 'clean', d['files_scanned'])"

# 单个文件到底该按什么编码读？
python -c "import sys;b=open(sys.argv[1],'rb').read(4096);[print(e,':',len(b.decode(e,'replace'))) for e in ('utf-8','gbk','cp1252','utf-16')]" <file>
```

工具与本文同仓库：`tools/enc/enc_doctor.py`（`selftest` 可独立复算全部 26 项）。
