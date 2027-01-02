# `datetime(2027,1,1).timestamp()` 记下的是 2026 年 12 月 31 日 16 点：Agent 的日期时间六道边界

Agent 处理时间的方式来来去去就这几个动作：把日志里那行时间字符串解析成对象、把对象存成时间戳、比较两个时间谁先谁后、按本地时区显示给人看、算「三天后」是哪天。每一动作都有一半的行为是「不报错但改了值」——**不报错的错最容易活进数据库，然后在下一个月末的对账里炸出来**。

下面每个读数都是 2027-01-02 在本机（Windows 11 `10.0.28000`，本地时区 UTC+8 中国标准时间，CPython 3.11.15 与 3.14.9）真实跑出来的。工具 `tools/timecal/time_probe.py`，`selftest` 两版各 **30/30** 与 **32/32**（差异来自 tzdata 与 DeprecationWarning 两处，工具按实际环境断言），退出码 `0`=全部断言通过 / `2`=有断言失败 / `3`=无可观测输入 / `1`=用法错。

## 一、`fromisoformat` 收的比你想的多，也悄悄改一个值

13 个样本，两个版本结果完全一致：

| 输入 | `datetime.fromisoformat` 结果 |
|---|---|
| `2026-01-02T03:04:05Z` | 2026-01-02 03:04:05+00:00（`Z` 直接认，不用像 `strptime` 那样准备 `%z`） |
| `20260102T030405` | 2026-01-02 03:04:05（连字符全省、基本格式也收） |
| `2026-01-02T03` | 2026-01-02 03:00:00（只给小时也收） |
| `2026-01-02T03:04:05+08` | 2026-01-02 03:04:05+08:00（`+08` 没有分钟也收） |
| `2026-01-02T03:04:05+0800` | 同上（无冒号偏移也收） |
| `2026-01-02T03:04:05.123456789` | 2026-01-02 03:04:05.**123456**（纳秒被截断成微秒，向下丢，不四舍五入） |
| `2026-W01-1` | **2025-12-29 00:00:00** |
| `2026-02-30T00:00:00` | `ValueError: day is out of range for month` |
| `""` | `ValueError: Invalid isoformat string: ''` |

两格值得单独说：

**第一，`2026-W01-1` 字符串以 2026 开头，解出来是 2025-12-29。** 这是 ISO 周日期：周是从周一开始的，2026 年 W01 的周一落在上一年。**如果日志/文件名按字符串里的年份分组（`s[:4]`），1 月头几天会全被归到错误的年份桶里**，而且这种错只在跨年那一周出现——平时测不出来。

**第二，纳秒不是「报错」也不是「四舍五入」，是静默截断**：`.123456789` 存进来是 `.123456`（丢 789 纳秒）。反过来 `isoformat()` 输出永远是 6 位微秒或 0 位，不会出现 9 位——**如果对端系统靠字符串比较做幂等键，微秒以下的信息一开始就没进来**。

`email.utils.parsedate_to_datetime` 是另一把尺：RFC 2822 的 `Thu, 02 Jan 2026 03:04:05 -0800` 能解成带 `-08:00` 的 aware 对象，但**没有时区字段的 `Thu, 01 Jan 1970 00:00:00` 会返回一个 naive 对象而不报错**；喂它 ISO 格式（`2026-01-02 03:04:05`）直接 `ValueError: Invalid date value or format`。HTTP 头用这把，日志用 ISO 那把，两把不通用。

## 二、`strptime`：宽松到单位数月日，却在三处必炸

| 输入 + 格式 | 结果 |
|---|---|
| `"2026-1-2"` / `%Y-%m-%d` | ✅ 2026-01-02（月日不补零也收） |
| `" 2026-01-02"` / `%Y-%m-%d` | ✅（前导空格也收） |
| `"2026-01-02 extra"` / `%Y-%m-%d` | ❌ `ValueError`（尾部多余文本拒收） |
| `"2026-02-30"` / `%Y-%m-%d` | ❌ `ValueError: day is out of range for month` |
| `"2026-13-01"` / `%Y-%m-%d` | ❌ `ValueError` |
| `"23:59:60"` / `%H:%M:%S` | ❌ `ValueError: second must be in 0..59, not 60`（闰秒解析不了） |
| `"2026-01-02T03:04:05,123"` / `%Y-%m-%dT%H:%M:%S.%f` | ❌ 逗号小数拒收（ISO 允许逗号，`strptime` 不认，得换 `fromisoformat`） |
| `"2026-01-02T03:04:05Z"` / `%Y-%m-%dT%H:%M:%S%z` | ✅ `+00:00` |
| `"0102"` / `%m%d` | ✅ 但补的是 **1900 年** |
| `"0229"` / `%m%d` | ❌ `day 29 must be in range 1..28 for month 2 in year 1900` |

最后两行是同一个坑：**没写年份时 `strptime` 默认 1900 年，而 1900 不是闰年**，所以「只有月日的生日」里 2 月 29 日永远解析失败。3.14.9 对此还发 `DeprecationWarning`（3.11.15 不发，字符串为：`Parsing dates involving a day of month without a year specified is ambiguous and fails to parse leap day. The default behavior will change in Python 3.15 ...`）——**这行警告之前它已经静默跑了很多年**，3.15 之后要么直接抛要么换默认年，两种都会改掉老代码的读数。

## 三、naive 的 `.timestamp()` 用的是本地时区，Windows 还有 86,400 秒盲区

先看最日常的一行：

```python
>>> datetime(2027, 1, 1).timestamp()
1798732800.0        # 反解成 UTC → 2026-12-31T16:00:00+00:00
```

在 UTC+8 的机器上，**「本地元旦零点」被当成了「UTC 前一天下午四点」**。如果你把 `datetime.utcnow()`/`datetime.now()` 的 naive 结果直接 `timestamp()` 存库，存进去的数和 UTC 差 8 小时；若另一台机器是 UTC 时区，同一份代码存进去的又是另一个数——**同一个 naive 字面量在两个时区有两对不同的值**。

aware 就好：`datetime(1970,1,1,0,0,1,tzinfo=timezone.utc).timestamp()` → `1.0`。两把尺的差别不在算法而在「naive 会去问系统时区」。

**Windows 上还有更硬的墙**：naive `.timestamp()` 在 1970 年开头直接抛异常，aware 不抛。实测逐分钟扫：

| 本地时间（UTC+8） | naive `.timestamp()` | 同一 tuple 的 `time.mktime` |
|---|---|---|
| 1970-01-01 00:00 | ❌ `OSError: [Errno 22] Invalid argument` | 同刻抛错 |
| 1970-01-01 08:00（= epoch 0） | ❌ `OSError errno 22` | ✅ `0.0` |
| 1970-01-02 07:00 | ❌ `OSError errno 22` | ✅ `82800.0` |
| **1970-01-02 08:00** | ✅ `86400.0` | ✅ `86400.0` |
| 1969-12-31 23:00 | ❌ `OSError errno 22` | ❌ |

把 `TZ=UTC0` 再跑一遍，边界跟着时区平移，暴露了真正的条件：**前半段 `0.0 ≤ epoch < 86400.0` 这一段（UTC 1970-01-01 整个第一天，86,400 秒）在 Windows 上从 naive 对象走不到**——`datetime.timestamp()` 抛 `OSError errno 22`，而 `time.mktime()` 对同一 tuple 返回 `0.0`。另外 `datetime(9999,12,31,23).timestamp()` 在 Windows 也是 `OSError errno 22`。`datetime(1970,1,1,9).astimezone()` 同样抛 OSError（内部要走本地换算）。

两个可复算的旁证：`datetime.fromtimestamp(0)` → `1970-01-01T08:00:00`（本地），`datetime.fromtimestamp(0, timezone.utc)` → `1970-01-01T00:00:00+00:00`。**「epoch 0 一定是 1970-01-01 00:00」只对 UTC 那把尺成立**。

最后，`datetime.utcnow()` 与 `datetime.utcfromtimestamp(0)` 在 3.14.9 发 `DeprecationWarning`，3.11.15 不发。它们返回的还有是 naive 对象——**用了它省下的那 8 小时，会在下一次和 aware 比较时原样还回来**（见下一节）。

## 四、naive 和 aware 混在一起：`==` 说 False，`<` 直接抛

```python
naive = datetime(2026,1,1)
aware = datetime(2026,1,1, tzinfo=timezone.utc)
naive == aware      # False   ← 静默，不报错
naive <  aware      # TypeError: can't compare offset-naive and offset-aware datetimes
aware - naive       # TypeError
sorted([naive, aware])  # TypeError
```

这个不对称是这里最贵的一格：**`==` 不抛，它返回 False**。所以「这个时间对不对」的断言（`assert saved == expected`）在 naive/aware 混用时会安静地失败或（反过来 `!=` 时）安静地通过；一模一样的混用放到 `sorted()` 或 `<` 里才会当场报错。**你写测试时用 `==`，线上你写 `ORDER BY` 或 `min()`——两边看到的是不同的结果**。

同一个瞬间、不同偏移，相等性和哈希都对，但字符串不一样：

```python
a = datetime.fromisoformat("2026-01-02T10:00:00+08:00")
b = datetime.fromisoformat("2026-01-02T02:00:00Z")
a == b            # True
hash(a) == hash(b)  # True
a.isoformat(), b.isoformat()   # '2026-01-02T10:00:00+08:00' , '2026-01-02T02:00:00+00:00'
```

**它们能对进同一格 set/dict，但存成字符串是两行字**——所以「按 ISO 字符串去重」和「按 datetime 去重」在两个偏移混入时给的答案不一样。

比字符串大小更常见的错：**对带偏移的 ISO 串直接 `<` 比较**。实测这一对：

```python
la = "2026-01-02T01:00:00+08:00"   # 2026-01-01 17:00 UTC
lb = "2026-01-01T20:00:00Z"        # 2026-01-01 20:00 UTC
la < lb        # False —— 字典序说 la 更晚（因为 "01-02" > "01-01"）
datetime.fromisoformat(la) < datetime.fromisoformat(lb)   # True —— 真实顺序
```

**字典序在跨日偏移上是会撒谎的，撒起来还很安静**（这个比较不抛异常）。日志按字符串 sort 后看起来有序，其实乱。`date(2026,1,1) == datetime(2026,1,1)` 也是静默 False，`<` 抛 TypeError——又是一个只有 `==` 不吭声的家族。

## 五、`ZoneInfo` 不是标准库自带的，DST 的三种读数这台机器全测不到

**同一个代码，两个解释器两种命运**：3.14.9 上 `ZoneInfo("America/New_York")` → `ZoneInfoNotFoundError: No time zone found with key America/New_York`；3.11.15（venv 里装了 `tzdata` 2025.3）正常。Windows 没有系统级 IANA 时区库，**`zoneinfo` 在 Windows 上是「装了 tzdata 包才有」**；`import zoneinfo` 成功不代表 `ZoneInfo("Asia/Shanghai")` 能过。做三件事可以挡住：部署清单里钉 `tzdata`、启动时对目标 key 试构造一次、别把 `ZoneInfoNotFoundError` 捕获成「忽略时区」。

`tzdata` 装上以后，夏令时那两个缺口才看得见（2026 美国）：

| 场景 | 结果 |
|---|---|
| 2026-03-08 02:30（`fold=0` / `fold=1`） | UTC **07:30** / **06:30** —— 这分钟在America/New_York 里不存在，但两个 fold 都给出确定值，差 1 小时 |
| 2026-11-01 01:30（`fold=0` / `fold=1`） | UTC **05:30** / **06:30** —— 这分钟出现两次，相差 1 小时 |
| `before + timedelta(days=1)` 跨 3-08 | 墙钟差 **24.0 h**，真实经过 **23.0 h** |

**`+ timedelta(days=1)` 在时区感知对象上不是加 24 小时**——它加的是日历天，UTC 只走 23 小时。要求「24 小时后」得用 `+ timedelta(hours=24)` 或直接对 timezone.utc 做算术。`fold` 不传默认 0，gap 里选哪个值没有对有错：**这正是为什么这类值必须连偏移一起存**（存 `2026-03-08T02:30-05:00` 还是 `-04:00` 是两条不同的历史，只存 naive 的那个没得还原）。

本地这台机器（中国）测不到 DST，但有两个容易读错的数：`time.daylight == 0`，而 `time.tzname` 依然是 `('中国标准时间', '中国夏令时')`——**第二个名字存在不等于现在有夏令时**（中国 1991 年就取消了），判据是 `time.daylight`（或 `datetime`.astimezone().dst()`）而不是 tzname 的长度。`time.timezone == -28800` 是反向符号（西为正），`utcoffset()` 给的是 +8 小时。

## 六、周序号与月末：三种周编号互不相等，一月最后一天不能 `replace(month=2)`

| 日期 | `weekday()` | `isoweekday()` | `%w` | `%W` | `%U` | `%V` | `%G` | `isocalendar()` |
|---|---|---|---|---|---|---|---|---|
| 2026-01-01（Thu） | 3 | 4 | 4 | **00** | **00** | **01** | 2026 | (2026, 1, 4) |
| 2026-01-04（Sun） | 6 | 7 | **0** | 00 | 01 | 01 | 2026 | (2026, 1, 7) |
| 2026-12-31（Thu） | 3 | 4 | 4 | **52** | 52 | **53** | 2026 | (2026, 53, 4) |
| 2027-01-01（Fri） | 4 | 5 | 5 | 00 | 00 | **53** | **2026** | (2026, 53, 5) |

三个坑一起摆在这里：

1. **`weekday()` 周一=0，`isoweekday()` 周一=1，`%w` 周日=0**。同一个 `strftime` 的 `%w` 和其它格式的周编号基准还相反——「`d.weekday() == 6` 是周日还是周六」取决于你用的是哪一个函数，没有约定俗成。
2. **`%W`/`%U` 不是 ISO 周**：2026-01-01 用 `%W` 是 `00`（第一个周一之前算第 0 周），用 ISO 的 `%V` 是 `01`。跨年时更狠：**2027-01-01 的 `%G`-`%V` 是「2026 年第 53 周」，但用 `%Y-%V` 拼出来是「2027-53」——同一分量、不同年**。要拿 ISO 周标签就只能 `%G-W%V` 或直接 `d.isocalendar()`，不要用 `%Y`。
3. 年末 2026-12-31 有一个周是「ISO 53 周」，`%W` 说是 52——**按 `%W` 分组，最后一周会和上周并在一起**。

日历算术也一样直白：

| 表达式 | 结果 |
|---|---|
| `date(2026,2,28) + timedelta(days=1)` | 2026-03-01 |
| `date(2028,2,28) + timedelta(days=1)` | 2028-02-29（闰年） |
| `date(2026,1,31).replace(month=2)` | ❌ `ValueError: day is out of range for month`——「加一个月」不是 `replace` |
| `date(2026,1,31) + timedelta(days=30)` | 2026-03-02（不是「二月底」也不是「三月一号」） |

要算月末只能拿 `calendar.monthrange(y, m)[1]`，或者取「下月 1 号当天减 1 天」：`(date(2026,3,1) - timedelta(days=1)).day == 28`。**「三个月后/上个月同一天」这类需求在任何语言里都没有 `replace` 能答对。**

## 七、`strftime` 的补零开关本身是平台方言

```python
>>> datetime(2026,1,2,3,4,5).strftime("%-d")   # Windows 上
ValueError: Invalid format string
```

| 格式 | Windows 11 (3.14.9 / 3.11.15) |
|---|---|
| `%-d`（去前导零，POSIX/glibc 扩展） | ❌ `ValueError: Invalid format string` |
| `%e`（空格补位） | ✅ `' 2'` |
| `%#d`（Windows CRT 的「去零」） | ✅ `'2'`（Linux 上 `%#d` 是未定义格式） |
| naive 对象的 `%Z%z` | ✅ 但产出**空字符串**，不报错 |

**`%-d` 在 Windows 上不是「不支持数字」而是直接抛 ValueError**——同一行在 macOS/Linux 跑得出 `2`，在 Windows 上把整个脚本打挂。跨平台要空格/去零，用 `f"{d.day}"` 或 `str(d.day)`，别用润色标志位。最后一行也记一下：naive 对象上 `%Z%z` **静默返回空串**——日志里那行时间戳没有偏移，看着正常，其实是空的，`grep` 也看不出。

## 八、六条落地规矩

1. **解析一律走 `fromisoformat`（3.11+），不要自己拼 `strptime` 格式串**——`Z`、`+08`、基本格式、周日期它都认，逗号小数它认而 `strptime` 不认。唯一要记的是「周日期会跨年」和「纳秒截断」。
2. **存储只存两种：带偏移的 ISO 串（`2026-01-02T03:04:05+08:00`）或 UTC 的 aware 对象**；naive 对象一出解析函数就别进库，更不许进 `timestamp()`。
3. **比较前统一 `astimezone(timezone.utc)`**；别对带偏移的字符串做 `<`/`sort`，别用 `==` 当一致性断言（naive/aware 时它是静默 False，不是异常）。
4. **要经过时间就用 UTC 算术或 `timedelta(hours=...)`**；`timedelta(days=1)` 落在夏令时换日的时区上是 23 小时。要展示给人看再转本地。
5. **Windows 上部署清单里必须显式钉 `tzdata`**，启动时构造一次目标 `ZoneInfo(key)`；`fromtimestamp(0)` 给的是本地 08:00 不是 UTC 零点；1970-01-01 那 86,400 秒在 Windows 上用 naive `.timestamp()` 走不到（要测就拿 aware UTC）。
6. **周编号用 `isocalendar()` / `%G-W%V`**；月末用 `monthrange` 或「下月一号减一天」；补零自己用 f-string，不指望 `%-d` / `%#d` 跨平台。

门禁该怎么写：`time_probe.py selftest` 的 30/32 条断言就是照着「每条规矩都有一个已知会分叉的输入」立的——`2026-W01-1` 必须落到 2025-12-29、`2027-01-01` 的 `%G` 必须是 2026、naive/aware 的 `<` 必须抛 TypeError、同一时刻两个偏移必须 `==` 且 hash 相等、`%-d` 在 win32 必须抛 ValueError。**只断言「代码能跑完」的门禁，在这个题上一格都拦不住**（所有坑里只有三处会抛异常，剩下全是不吭声的改值）。

## 九、自己复算

```bash
python  tools/timecal/time_probe.py selftest   # 30/30（3.14.9）或 32/32（装了 tzdata 的 3.11.15），rc=0
python  tools/timecal/time_probe.py all        # 六张表一起打出 JSON
python  tools/timecal/time_probe.py parse      # fromisoformat / strptime 收与拒
python  tools/timecal/time_probe.py epoch      # timestamp / 1970 盲区 / 本地偏移
python  tools/timecal/time_probe.py compare    # naive vs aware / 偏移 / 字典序
python  tools/timecal/time_probe.py zone       # tzdata / DST gap-fold
python  tools/timecal/time_probe.py calendar   # 周编号 / 闰日 / 月末
python  tools/timecal/time_probe.py strftime   # 平台方言
```

本次原始读数两份：`tools/timecal/measurements_2027-01-02_py314.json`（3.14.9，无 tzdata）与 `measurements_2027-01-02_py311.json`（3.11.15，tzdata 2025.3）。想在 UTC 环境下复核 1970 盲区：`TZ=UTC0 python tools/timecal/time_probe.py epoch`——边界会从「1970-01-02 08:00」平移到「1970-01-02 00:00」，暴露其真正条件是 epoch < 86400。

## 十、边界声明（这些数不覆盖什么）

- **只在 Windows 11 `10.0.28000`、本地时区 UTC+8、CPython 3.11.15 / 3.14.9 上测**。Linux/macOS 的 naive `.timestamp()` 对 1970-01-01 是能用的（本工具 `selftest` 在 POSIX 上断言 `naive_1969_12_31 < 0`），**Windows 的 86,400 秒盲区是平台性质不是语言性质**：换系统跑断言会走另一分支。3.12/3.13 没测（`utcnow` 的弃用在 3.12 起，3.11 无警告已验证）。
- **DST 只测了 `America/New_York` 的 2026 年两处换时点**，用 venv 里那版 `tzdata 2025.3`；别的时区（`Australia/Lord_Howe` 的半小时 DST、`Pacific/Apia` 的整日跳）没测，规则不同。
- **没测 `dateutil.relativedelta`、`pendulum`、`pytz`**——「加一个月」正解里那几个库的行为没核；本文只覆盖标准库。
- **没有测 `time.monotonic()` 与墙钟的对比**（时钟刻度、跳变、NTP 回拨是另一个题，见本站 `agent-clock-calibration-guide`）。本文全部是墙上时间。
- **`strftime` 的平台方言只量了 Windows 的三个标志位**，`%c/%x/%X` 的本地化格式、`LC_TIME` 的作用没测。
- **`tzdata` 缺失时的 `DeprecationWarning` 计数**只断言「版本≥3.12 时出现」——3.15 起 `strptime` 无年行为会变（可能改抛异常），到时本文第 2 节那条读数会失效，需要重跑。
- **`fold` 在 gap 里的取值**是「两个都能构造出对象」，不代表哪个值语义上正确——Python 的文档也没有规定；所以结论只能是「连偏移一起存」，不能是「fold 设 0 就对了」。

一句话收口：**日期时间的坑不在「算错」，在「不报错地换了值」——naive 换时区、周日期换年、纳秒换微秒、`%W` 换周、`timedelta(days=1)` 换小时数。能挡住它们的不是更小心的代码，是把偏移写进存储、把版本写进读数、把每一个「已知会分叉的输入」写进门禁。**
