# `json.dumps` 之后再 `loads`，12 个值里有 4 个已经不是原来那个了

把一个 dict 写进 JSON 再读回来，看起来是最安全的一次往返。它确实几乎总是对的——所以没有人去检查剩下那几次。

本机 12 个值过一遍 `dumps -> loads`，**4 个回来已经不是原来那个**：一个不等于自己（`nan`），一个从元组变成列表，两个从「两个 key」变成一个 key。这 4 个都不报错、不告警、`json.loads` 返回 True，下游拿到手的是一份看着正常的数据。

下面每个读数都是 2026-12-28 在本机（Windows 11 `10.0.28000` / CPython 3.14.9 与 3.11.15 / 64 位）真实跑出来的。工具 `tools/jsonrt/json_probe.py` 可重跑复算，`selftest` 两个版本各 **48/48** 通过，退出码 0=无 HIGH / 2=有 HIGH / 3=零输入 / 1=用法错。

## 一、往返电池：谁回来已经不是原来那个

| 原值 | `dumps` 出来 | 回来是什么 | `==` 原值 |
|---|---|---|---|
| `float("nan")` | `NaN` | `float nan` | **False** |
| `float("inf")` | `Infinity` | `float inf` | True |
| `(1, (2, 3))` | `[1, [2, 3]]` | `list` | **False** |
| `{1: "a"}` | `{"1": "a"}` | `dict`（key 变 str） | **False** |
| `{1: "a", "1": "b"}` | `{"1": "a", "1": "b"}` | `dict`（1 个 key） | **False** |
| `[1, 2]` | `[1, 2]` | `list` | True |
| `-0.0` | `-0.0` | `float -0.0` | True |
| `9007199254740993` | `9007199254740993` | `int` | True |
| `1.0` | `1.0` | `float 1.0` | True |
| `None` | `null` | `NoneType` | True |
| `"a\ud83db"` | `"a\ud83db"` | `str` | True |
| `{"a": {"x": 1}}` | `{"a": {"x": 1}}` | `dict` | True |

第一行最刺眼：`nan == nan` 是 False，所以「往返相等」这条断言在遇到 NaN 时必然失败——它不证明往返坏了，它证明这条断言不适用于 NaN。**两条都错**：`assert json.loads(json.dumps(x)) == x` 会误报 NaN，也会对 `(1,(2,3))` 漏报（因为元组变列表后 `[1,[2,3]] != (1,(2,3))` —— 这条倒是能抓到）。真正的问题不是断言，是**类型信息不在 JSON 里**：元组、Decimal、datetime、set、int 键，全靠约定，往返一次就没了。

顺带一个不是 bug 但是坑的：`1` 和 `1.0` 在 Python 里 `==` 为 True，在 JSON 里是两种写法（`1` / `1.0`），`json.loads("1.0")` 回来是 `float 1.0`，`dumps` 也照写 `1.0`。对 schema 校验（整数 vs 数字）来说这一格是真的区分，对 `==` 来说不是。

## 二、Python 认的「合法 JSON」，node 只认一半

`json` 模块的默认行为是「宽容模式」，比 RFC 8259 多认三个 token：

| 字面量 | Python 3.14.9 | node v24.18.0（`JSON.parse`） |
|---|---|---|
| `NaN` | 接受 → `nan` | `SyntaxError: "NaN" is not valid JSON` |
| `Infinity` / `-Infinity` | 接受 → `inf` | `SyntaxError: Unexpected token 'I'` |
| `1e400` | 接受 → `inf` | 接受 → `Infinity` |
| `{"a":1,}` 尾随逗号 | 拒绝 | 拒绝 |
| `{"a":1} // x` 尾注释 | `Extra data` | 拒绝 |
| `{'a':1}` 单引号 | 拒绝 | 拒绝 |
| `01` 前导零 | `Extra data` | 拒绝 |
| 字符串里真实换行 | `Invalid control character` | 拒绝 |
| `{"a":1,"a":2}` 重复 key | 接受，取最后一个 | 接受，取最后一个 |

三个 token 的后果是不对称的：

- Python 写出去的 `NaN`/`Infinity`，**node / jq / 浏览器 / Java Jackson 读进来直接 SyntaxError**。多语言管线上，故障点永远出现在另一边。
- JS 的反方向更阴：`JSON.stringify({a: NaN, b: Infinity})` 实测输出 `{"a":null,"b":null}`——**NaN 变成 null，不报错**。同一个值在 Python 里是「非法 token」，在 JS 里是「null」，两边都觉得自己对。
- `1e400` 语法合法但数值溢出：Python 得 `inf`，node 也得 `Infinity`。也就是说 **JSON 能表达一个 Python/JS 都存不下的数**，往返一次就变成 inf 再也变不回去。

想严格要求，写出去时挂 `allow_nan=False`（`json.dumps(float("nan"), allow_nan=False)` → `ValueError: Out of range float values are not JSON compliant`），读进来时挂 `parse_constant`——这是唯一能只对「裸常量」触发的钩子：

```python
def reject(x):                      # x 会是 'NaN' / 'Infinity' / '-Infinity'
    raise ValueError(f"非法 JSON 常量: {x}")

json.loads(text, parse_constant=reject)
```

## 三、`dumps` 自己就会造出重复 key

`json.dumps({1: "a", "1": "b"})` 实测输出：

```json
{"1": "a", "1": "b"}
```

**一个 dict 里 2 个 key，写出来是一份带重复 key 的 JSON，`loads` 回来只剩 1 个 key（取最后一个 `"b"`）**。原因很短：JSON 的 key 只能是字符串，int 键被 `str()` 强转，`1` 撞上 `"1"`。同一件事还有第二种形态：`{1: "a", True: "b"}` 在 Python 里 `1 == True`，dict 自己就塌缩成 1 个 key（值 `"b"`），`dumps` 出来只剩一个 `"1"`。

重复 key 的检测只有一条路——`object_pairs_hook`，它在成 dict 之前先把 pairs 给你：

```python
def no_dup(pairs):
    seen = {}
    dups = []
    for k, v in pairs:
        if k in seen and seen[k] != v:
            dups.append(k)
        seen[k] = v
    if dups:
        raise ValueError(f"重复 key: {dups}")
    return seen

json.loads(text, object_pairs_hook=no_dup)
```

这里加了一句 `seen[k] != v`：`{"a":1,"a":1}` 这种同值重复不算问题（很多序列化器会重复写同值），只有两次值不同才是「静默丢数据」。本机语料里（下一节）重复 key 的文件数是 **0**，说明这条规则在真实数据上几乎不触发——但一旦触发就是两家解析器读出来两份不同的数据，且都不报错。

## 四、字节层：BOM 与编码，报错的和不报错的

### BOM：PowerShell 5.1 的默认产物，Python 直接拒收

本机 PowerShell 5.1 的 `Out-File -Encoding UTF8` 写出来的文件头 3 字节是 `ef bb bf`（实测 `b'\xef\xbb\xbf{"t":"中文"}'`）。这份文件：

- `json.load(open(p, encoding="utf-8"))` → `JSONDecodeError: Unexpected UTF-8 BOM (decode using utf-8-sig): line 1 column 1 (char 0)`
- node `JSON.parse(fs.readFileSync(p,"utf8"))` → `Unexpected token '\ufeff'`
- `json.load(open(p, encoding="utf-8-sig"))` → 正常

**`utf-8` 和 `utf-8-sig` 差一个参数，差一次线上解析失败。** Windows 上「某个进程写出来的 json 我这读不了」十次有八次是这个。

### 不是 UTF-8 的 json：一家报错，一家静默乱码

同一份内容用 C locale 的 Python（`PYTHONUTF8=0`，本机 preferred encoding 变成 `cp936`）默认 `open(p,"w")` 写出去：

- 字节是 `b'{"t": "\xd6\xd0\xce\xc4"}'`，13 字节（`中文` 在 GBK 里 4 字节，UTF-8 里 6 字节）
- `json.load(open(p, encoding="utf-8"))` → `UnicodeDecodeError`
- node 读同一份文件 → **不报错**，`t` 读成 `"����"`

后一条最关键：node 把非法 UTF-8 字节换成 `U+FFFD` 继续 parse，**JSON 结构合法、内容已经废了，没有任何异常**。

Hermes 这台机器上 `PYTHONUTF8=1`，所以 `locale.getpreferredencoding(False)` 是 `utf-8`、默认 open 也安全——**换一台没设 `PYTHONUTF8` 的 Windows 就是 cp936**。同一份代码，编码取决于环境变量，这类 bug 只在别人的机器上出现。

### `ensure_ascii` 默认值是一笔体积税

`json.dumps({"t": "中文测试"*250}, ensure_ascii=True)` = **6009 字节**；`ensure_ascii=False` = **3009 字节**。1000 个汉字，差 3000 字节，正好 2 倍——每个汉字从 3 字节 UTF-8 变成 6 字节 `\uXXXX`。

本机语料里 994 个 json 文件带 `\uXXXX` 转义，合计 256,488,504 字节；用 `ensure_ascii=False` 重灌一遍省下 7,909,964 字节（**3.08%**）。不是大事，但如果这些文件要进 LLM 上下文，6 字节/字 vs 3 字节/字是实打实的 token（大约 1 token/汉字 vs 2 token/汉字）。

## 五、递归上限：两个 CPython 版本差 11.4 倍

深度嵌套（`"["*d + "1" + "]"*d`）实测：

| | `loads` 最大可解析深度 | `dumps` 最大可编码深度 | 报错文案 |
|---|---|---|---|
| CPython 3.14.9 | **11,333** | **10,389** | `RecursionError: Stack overflow (used 1952 kB) while encoding a JSON object` |
| CPython 3.11.15 | **994** | **994** | `RecursionError: maximum recursion depth exceeded while decoding a JSON array from a unicode string` |

同一个脚本、同一台机器，3.14 能吃的 20,000 层在 3.11 里 1000 层就炸。所以「我们这边跑通了」这类结论，**换小版本就不成立**（这里是 3.11→3.14，不是 3.11→3.12）。文本形 JSON 的深度没有规范上限，递归解析器撞到的是 `sys.getrecursionlimit()`，不是格式。

真实数据的嵌套深度一般在 10-30 层；会撞到的场景只有两类：反序列化用户上传（恶意或自引用），以及 `json.loads(repr(some_deep_obj))` 式的调试代码。

## 六、默认参数会安静地吃掉东西

这四条全都不报错（除最后两条）：

| 写法 | 实测输出 | 后果 |
|---|---|---|
| `dumps({(1,2): "v", "ok": 1}, skipkeys=True)` | `{"ok": 1}` | **key 被静默丢弃** |
| `dumps({"x": Decimal("1.10")}, default=str)` | `{"x": "1.10"}` | **数字变成字符串**，下游 `float()` 才能用 |
| `loads('{"p":1.10}', parse_float=Decimal)` | `Decimal('1.10')`，但再 `dumps(default=str)` = `{"p": "1.10"}` | 文本保住了，类型没保住 |
| `dumps({1: "a", "b": 2}, sort_keys=True)` | `TypeError: '<' not supported between instances of 'str' and 'int'` | 混型 key 排序直接炸 |
| `dumps({(1,2): "a"})` | `TypeError: keys must be str, int, float, bool or None, not tuple` | 元组 key 不支持 |
| `dumps(circular_dict)` | `ValueError: Circular reference detected` | 自引用必炸 |
| `dumps("\ud83d", ensure_ascii=False).encode("utf-8")` | `UnicodeEncodeError: surrogates not allowed` | **孤代理码点**只在非 ASCII 模式下炸 |

最后一条值得单独说：`json.dumps("\ud83d")`（默认 `ensure_ascii=True`）**成功**，输出 `"\ud83d"`，`loads` 也能原样还回来——往返完全成立。但把这份字符串 `.encode("utf-8")` 就 `UnicodeEncodeError`。所以「json 模块能处理孤代理」这句话只在 `ensure_ascii=True` 下成立；`ensure_ascii=False` 的用处一多，这坑迟早踩到。修法是在写入前 `s.encode("utf-8", errors="replace")` 或先做 `unicodedata.normalize`，不要指望 json 帮你检查。

`skipkeys=True` 和 `default=str` 这两个参数最危险的地方在于**它们是「让程序先跑起来」的最短路径**：一个 key 是元组的 dict 报错了，加 `skipkeys=True` 就好了；Decimal 不序列化报错了，加 `default=str` 就好了。数据静默变形，代码一条都没红。

## 七、本机语料：17,277 个 json 文件，7 个 HIGH

扫描范围：`AppData/Local/hermes`、`awesome-content-tools`、`Desktop`、`tt_track`，跳过 `node_modules/.git/__pycache__/.venv/venv/scratch/examples/samples`，单文件 ≤5MB。命令：

```
python tools/jsonrt/json_probe.py scan <四个目录> --skip node_modules,.git,__pycache__,.venv,venv,scratch,examples,samples
```

```
files_scanned=17277  findings=1001  HIGH=7
JSN003 (HIGH) x 7          # 解析失败
JSN005 (LOW)  x 994        # \uXXXX 转义
JSN001 (裸 NaN/Infinity)   = 0
JSN002 (BOM)               = 0
JSN004 (重复 key)          = 0
JSN006 (非 UTF-8)          = 0
```

7 个解析失败逐条（都不是我的夹具）：

| 文件 | 大小 | 病因 |
|---|---|---|
| `hermes-agent/web/tsconfig.app.json` | 1,135 B | `//` 注释（JSONC） |
| `hermes-agent/web/tsconfig.node.json` | 653 B | `//` 注释（JSONC） |
| vim `tutor/sv/vim-01-beginner.tutor.json` | 1,867 B | 注释（JSONC） |
| Lightroom `Dictionary/fr_fr/locale.json` | 383 B | `Illegal trailing comma` |
| `tt_track/a2_list_20261012.json` | 50,176 B | `Unterminated string`（截断） |
| `tt_track/parsed_raw_erhao_20261023.json` | 2,667 B | `Extra data`（文件开头是 `10 rows` 文本，根本不是 JSON） |
| `tt_track/raw_erhao_20261028.json` | 51,061 B | `Invalid control character`（字符串里有真实换行） |

这 7 条里，前 4 个是**被 json 当 json 用但不是 json 的文件**（tsconfig 允许注释是 TypeScript 的共识，不怪它），后 3 个是**写文件的过程被打断**（半截、前面混了表头、字符串里带换行）——它们全都来自抓取脚本直接 `open(p,"w").write(s)` 落盘，没有落盘前先 parse 一遍。

### 一条自纠：grep 出来的 105 是字符串里的字

第一遍我用 `grep -E '(NaN|Infinity)'` 数含裸常量的文件，得 **105 个**。换成 `parse_constant` 钩子这个仪器重数：**0 个**。

那 105 个全是字符串内容（比如日志里写了一句 `reject bool/NaN claim`）——`grep` 分不出「裸 token」和「引号里的字」，`parse_constant` 只在真正解码一个常量时才被调用。**仪器选错，读数就多 105 条噪声**。所以这个工具里 JSN001 的判据只认 `parse_constant`，不认正则。

## 八、八条落地规矩

1. **往返相等只对「类型 + 值」同时成立时才有意义**，不要用它当通用不变量：NaN 恒不相等，元组/Decimal/日期/集合恒改形。
2. 写出去挂 `allow_nan=False`，读进来挂 `parse_constant=reject`。两边都挂，才叫拒绝非标准 token。
3. 跨语言交互时，**浮点用字符串或整数传**（`Decimal` 转 `str` 写明口径），ID 一律字符串（`9007199254740993` 在 node 里实测变成 `9007199254740992`）。
4. 读文件一律 `encoding="utf-8-sig"`（能兼容有/无 BOM），写文件一律显式 `encoding="utf-8"` 且 `ensure_ascii=False`。**不要用 open 的默认编码**，它在 `PYTHONUTF8=1` 和 `0` 下是两个世界。
5. 外部数据先 `json.loads` 再业务逻辑；落盘改成「先 parse 成对象 → 再 `dumps` 写」——直接 `write(text)` 是那 7 个 HIGH 的共性。
6. `skipkeys=True` 与 `default=str` 一律不用，改 `default=` 写显式序列化函数（Decimal → 字符串且标口径，datetime → ISO8601 且带时区）。
7. 重复 key 用 `object_pairs_hook` 检，只报「两次值不同」的。`{"a":1,"a":1}` 放行。
8. 深度：解析外部数据前先看第一层的形状（是对象还是数组）、不递归解析未设上限的输入；`sys.setrecursionlimit` 不是解药，3.14 的栈溢出是 C 层判的（`Stack overflow (used 1952 kB)`）。

## 九、工具与边界

```
python tools/jsonrt/json_probe.py selftest                     # 48/48（3.14.9 与 3.11.15 各跑一次）
python tools/jsonrt/json_probe.py roundtrip                    # 12 个值的往返电池
python tools/jsonrt/json_probe.py tokens                       # 非标准 token 清单 + extra 读数
python tools/jsonrt/json_probe.py scan <dir>... [--json out]   # JSN001-006，exit 0/2/3
```

**边界（明确不做的）**：不做 RFC 一致性认证；不测 `orjson`/`ujson`/`simplejson`（它们的 NaN 策略和深度上限与本工具无关）；不评 schema（那是 jsonschema/JSON Schema 的事）；不覆写、不修文件，只报；`scan` 只读 ≤5MB 的 `*.json`，`.jsonl`/`.jsonc`/`.geojson` 不认；重复 key 只在 `object_pairs_hook` 下判，字符串里的 `"NaN"` 不算常量。

最后一句：这篇文章里有两组数字是会被 CPython 小版本改掉的（递归上限、Cp936/UTF-8 默认值），它们不是规范的一部分。要复算，先跑 `selftest` 看你的版本长什么样。
