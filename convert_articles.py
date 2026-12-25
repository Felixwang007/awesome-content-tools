#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert docs/articles/*.md into standalone SEO HTML pages (dark theme, meta tags)."""
import os, re, markdown

ARTICLES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "articles")

PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <meta name="description" content="{description}">
    <meta name="keywords" content="{keywords}">
    <meta name="robots" content="index, follow">
    <link rel="canonical" href="https://felixwang007.github.io/awesome-content-tools/articles/{slug}.html">
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{ font-family: -apple-system, "Microsoft YaHei", sans-serif; background: #0f0f1a; color: #e0e0e0; line-height: 1.8; }}
        .container {{ max-width: 780px; margin: 0 auto; padding: 40px 24px; }}
        h1 {{ font-size: 1.9em; color: #fff; margin-bottom: 16px; line-height: 1.4; }}
        h2 {{ font-size: 1.4em; color: #8b8bf0; margin: 40px 0 16px; padding-bottom: 8px; border-bottom: 2px solid #2a2a5a; }}
        h3 {{ font-size: 1.15em; color: #fff; margin: 28px 0 12px; }}
        p {{ margin-bottom: 16px; color: #c8c8d8; }}
        a {{ color: #8b8bf0; text-decoration: none; }}
        a:hover {{ color: #a29bfe; }}
        blockquote {{ border-left: 4px solid #6c5ce7; background: #1a1a35; padding: 12px 20px; margin: 16px 0; border-radius: 0 8px 8px 0; color: #b0b0d0; }}
        code {{ background: #1a1a35; padding: 2px 8px; border-radius: 4px; font-size: 0.9em; color: #a29bfe; }}
        pre {{ background: #1a1a35; padding: 16px 20px; border-radius: 8px; overflow-x: auto; margin: 16px 0; }}
        pre code {{ background: none; padding: 0; color: #e0e0e0; }}
        ul, ol {{ padding-left: 24px; margin-bottom: 16px; color: #c8c8d8; }}
        li {{ margin-bottom: 8px; }}
        table {{ border-collapse: collapse; width: 100%; margin: 16px 0; }}
        th, td {{ border: 1px solid #2a2a5a; padding: 10px 14px; text-align: left; }}
        th {{ background: #1a1a35; color: #fff; }}
        hr {{ border: none; border-top: 1px solid #2a2a5a; margin: 32px 0; }}
        .back {{ display: inline-block; margin-bottom: 24px; color: #6c5ce7; font-size: 0.9em; }}
        .footer {{ text-align: center; padding: 40px 20px; color: #555; font-size: 0.85em; border-top: 1px solid #1a1a35; margin-top: 40px; }}
        .footer a {{ color: #8b8bf0; text-decoration: none; }}
        strong {{ color: #fff; }}
        em {{ color: #a29bfe; }}
        @media (max-width: 768px) {{ .container {{ padding: 24px 16px; }} h1 {{ font-size: 1.5em; }} }}
    </style>
</head>
<body>
<div class="container">
    <a class="back" href="../index.html">← 返回导航站首页</a>
{content}
    <hr>
    <p>📚 <strong>更多创作资源</strong>: <a href="https://afdian.com/a/felix007">https://afdian.com/a/felix007</a></p>
</div>
<div class="footer">
    <p>© 2026 <a href="https://afdian.com/a/felix007">小帅在创作</a> · 自媒体创作与AI工具导航</p>
</div>
</body>
</html>
"""

META = {
    "agent-archive-extraction-boundaries-guide": {
        "title": "解压别人给的 tar/zip 前先过四道闸：3.11 会把文件写到上一级，3.14 整包拒收，zip 还会静默覆盖",
        "description": "2026-12-23 本机实测（Windows 11 10.0.28000 + CPython 3.11.15 与 3.14.9 同脚本各跑一遍，工具 tools/archive/archive_probe.py selftest 30/30 与 29/29）：①同一个 tar extractall 两版两结局：包里 ../rel_escape.txt 在 3.11.15 越界写成（目标目录只剩 ok.txt），3.14.9 抛 OutsideDestinationError 且整包一个文件都不解；绝对路径成员 3.11 写在指定位置、3.14 抛 AbsolutePathError；嵌套 sub/../../ 同样。shutil.unpack_archive 走同一条路，3.11 一样中招。②硬链接不是副本：LNKTYPE 指向 ../secret.txt 解出的 stolen.txt 与包外文件 os.path.samefile() 为 True，写一个字包外内容变 CHANGED；3.14 抛 LinkOutsideDestinationError。③闸在 helper 不在格式：zipfile.extractall 把 ../zslip.txt 与 /abs_head.txt 都削平在目标目录（inside=[abs_head.txt, ok.txt, zslip.txt]），但手写 for n in namelist() 循环解同一份包直接逃出去（parent_has_zslip=True）；反斜杠名字在 Windows 上被归一成 / 后同样被削平，没逃出。④zip 五个静默覆盖：重名 a.txt 两条→1 个文件且按名字/按下标读都是 LAST；Readme.txt 与 readme.txt→1 个文件内容 lower；data.txt + data.txt. + ' data.txt' 三条→2 个文件且 data.txt 被尾随点那条覆盖成 dot，全程无中断。⑤名字编码：flag bit 11 未置位的 GBK 名字包 zipfile 读出 ╨▐╕┤╖╜░╕ 2026.txt，PowerShell Expand-Archive 读出 修复方案 2026.txt，恢复式 n.encode('cp437').decode('gbk') 得正确中文，判据是 flag_bits & 0x800。⑥时间戳：zip 存本地时且 2 秒向下取整（UTC 13:14:15.987Z→date_time(2026,12,23,21,14,14)）且 extractall 不回写，解出文件 mtime 变成解压时刻 06:08:04Z；tar 还原到微秒。⑦64MiB 零字节→65,348 字节的 zip，声明比 1026.9，压缩 0.156s 解压 0.093s，闸门用 zipinfo.file_size 声明值可在解前算。⑧guard 子命令 7 条规则 GUARD001-007（绝对路径/.. 段/链接越界/声明大小/条目数/撞名/设备成员）先验后解，selftest 含 2 条必须通过的干净包反例；边界 12 条（3.12/3.13 未测、POSIX symlink 未测、重名 FIRST 未测、GBK 包为手写等）。",
        "keywords": "tarfile,zipfile,zip slip,路径穿越,目录穿越,解压缩安全,解压越界,shutil.unpack_archive,extractall,filter=data,OutsideDestinationError,AbsolutePathError,LinkOutsideDestinationError,硬链接,hardlink,symlink,符号链接,Python 3.14,Python 3.11,GBK 文件名,cp437,flag_bits,0x800,zip bomb,zip 炸弹,压缩比,解压炸弹,mtime,时间戳丢失,大小写冲突,尾随点,重名条目,静默覆盖,重复成员,增量同步,构建缓存,安全闸门,输入校验,Agent 安全,供应链安全,tarfile 过滤,CVE-2007-4559,archive_probe,GUARD001,GUARD002,GUARD003,GUARD004,GUARD005,GUARD006,GUARD007"
    },

    "agent-regex-catastrophic-backtracking-guide": {
        "title": "末尾多一个 $，49 个字符从 0.004ms 变成 703ms：Agent 写校验正则前先过四道尺",
        "description": "2026-12-21 本机实测（Windows 11 10.0.28000 + CPython 3.11.15 的 stdlib re，对照 regex 2026.7.10，数字全部原样输出，工具 tools/redos/redos_probe.py selftest 25/25）：①四道尺缺一条就不可复算：结构扫描只出候选、factor_per_char 定级（>1.5 EXPONENTIAL）、起点字母表决定这次测量算不算数、子进程超时兜底。②倍率实测：^(a+)+$ 每字符 ×1.950（n=14 0.3ms→n=24 318.5ms），^(a+a+)+$ ×1.999，^(\\w+\\s?)*$ ×1.959，^(a|aa)+$ ×1.626（≈φ=1.618，分解方式是斐波那契）；而 ^(a++)+b$ 与 ^(?>a+)+b$ 全程 0.0ms。③扫 60,235 个 .py（60,145 可解析、10,483 个字符串字面量模式）得 99 条候选 REDOS001 55/REDOS002 44，56 文件 80 种模式、42 个包（yt_dlp 9/transformers 7/nltk 6/IPython 5/markdown 5）；--skip-tests 后 53,622 文件 82 条（测试目录占 17 条，regex 自带测试 14 条）；覆盖率只有 77.0%（10,463/13,591 调用是字面量，23.0% 看不见）。④抽查 7 条只有 1 条真指数：dnsrecon __main__.py:1485 的 ^([a-z]+,?)+$ 倍率 2.019、n=26 跑 1868.8ms；html5lib/mintbase/asn1crypto/yt_dlp webvtt/本仓库 deai_lint 六条全 LINEAR（换模板输入重测仍线性）。⑤锚点是点火装置：同一个 (?:\r\n|\\r|\\n)+ 不加 $ 恒 0.004ms，加 $ 后 49 字符 703.496ms、57 字符 TIMEOUT；语料里 99 条只有 13 条以 $ 收尾。⑥换引擎不是万能药：regex 把 ^([a-z]+,?)+$ 从 1829.3→0.3ms 却把 (?:\r\n|\\r|\\n)+$ 从 627.8→1732.3ms（慢 2.8×），真正买到的是 timeout=。⑦超时只能靠子进程：^(a+)+$ n=30 时 thread join(1.0) 实测 20.08s 才返回（GIL 不放开），run_isolated 三次均在 1.02s 内 kill；本机无 SIGALRM。⑧十二条落地规矩与边界声明。",
        "keywords": "ReDoS,灾难性回溯,catastrophic backtracking,正则回溯,regex backtracking,嵌套量词,nested quantifier,交替重叠,alternation overlap,REDOS001,REDOS002,指数级正则,正则拒绝服务,输入校验正则,email 正则,正则超时,regex timeout,原子组,atomic group,占有量词,possessive quantifier,a++,?>...,Python 3.11 正则,regex 模块,regex.DEFAULT_VERSION,re.compile,re.match 卡死,GIL,线程超时无效,threading join 超时,signal.SIGALRM,Windows 无 SIGALRM,子进程隔离,subprocess timeout,回溯爆炸,输入长度上限,正则审计,正则静态扫描,AST 正则扫描,factor_per_char,增长倍率,锚点 $,fullmatch,first_cs overlap,正则改写"
    },

    "agent-numeric-equality-precision-guide": {
        "title": "同一笔账算出 250526.09000000008，其实一分不差：Agent 判「两个数相等」的六个层",
        "description": "2026-12-11 本机实测（Windows 11 10.0.28000 + CPython 3.11.15 + IEEE-754 双精度，数字全部原样输出，工具 tools/numeric/num_probe.py selftest 35/35）：同一句「这两个数一样吗」在六个层有六个答案。①表示层/对账：500 笔两位小数金额（种子 20261211）逐笔 float 相加得 250526.09000000008，按「分」求和再除 100 得 250526.09，`float_sum == cents/100` 是 False 而 round/int 转分后差额都是 0、abs 差 < 0.005 为 True——合计一分不差而 == 判不相等，差额 8e-9 元，Agent 每天会对同一笔正确的账报假错。②含税：逐行 round(a*1.1,2) 求和 275578.87999999983 vs 先合计再乘 1.1 得 275578.7，差 18 分（表示差）；Decimal+HALF_UP 逐行 275578.94 vs 汇总 275578.70，差 24 分（口径差）——两个数字日志里同形，修错方向：换 Decimal 留 24 分、改取整可能变 30 分。③金额：4.35*100 = 434.99999999999994，int() 得 434（少一分）、int(round()) 得 435、Decimal('4.35')*100 = 435.00，而 Decimal(4.35) 是 4.3499999999999996447286321199499070644378662109375；1.005*1000 = 1004.9999999999999；round(2.675,2)=2.67、round(0.125,2)=0.12、round(2.5)=2；逐行 round 与 HALF_UP 在 500 行里有 6 行差 1 分（1.2%）；f\"{4.35*100:.2f}\" 打印 435.00 而判等用的值仍是 434.999...——日志对、判据错。④NaN：nan==nan False、nan!=nan True，但 x=nan 时 x in [x] 为 True（CPython 走 is 身份比较）而 nan in [另一个 nan] 为 False；sorted([3.0,nan,1.0,2.0]) 排完原样不动、max 结果随 NaN 位置变（1.0 / nan）；json.dumps 默认输出裸 NaN（非标准 JSON）、allow_nan=False 才抛错、json.loads('NaN') 反而接受；inf-inf 与 0*inf 都是 nan，sum([1,nan,2])/3 = nan。⑤大整数：2^53+1 转 float 得 9007199254740992.0，int(float(...)) 少 1，float('9007199254740993') 同样被舍；float('1234567890123456789') = 1.2345678901234568e+18；json.loads 保持 int 且原样 dump 不变，风险在 pandas/parse_int=float 的类型推断。⑥字符串：\"1.0\"==1.0 为 False，int(\" 42 \")=42 但 int(\"42.0\") 与 int(\"1,000\") 抛 ValueError，float(\"１２３\")（全角）被接受为 123.0、float(\"nan\") 被接受为 NaN，NFC/NFD 两个肉眼相同的 'é' 长度 1 vs 2、== 为 False。⑦容差：isclose(1e20, 1e20+1e4) 为 True（默认 rel_tol=1e-9 吞掉 1 万），isclose(0.0,1e-12) 为 False（abs_tol 默认 0），「先取整再比」让 1.2349 与 1.2351 判等通过而真实差 0.0002 × 1e5 件 = 20 元。⑧给三档判据选型表（整数最小单位 / Decimal(str)+显式 quantize / isclose+显式双容差），核心规矩是返回差额而不是布尔、报告写「期望/实际/差额/口径」四格，加 10 条上线检查（金额入口即转分、禁 float==、禁 round 做会计取整、Decimal 只从字符串构造、isclose 必给 abs_tol、JSON allow_nan=False、ID 全程字符串、解析失败不兜底成 0 等）与 6 条边界声明（读数只属本机本次、金额分布是随机不是真实发票、未测 decimal 上下文/float128/float32/数据库 NUMERIC、口径差 24 分是算术事实不是 bug、种子写死）。",
        "keywords": "数值判等,浮点精度,float 比较,== 判等,0.1+0.2,浮点误差,累加误差,fsum,求和顺序,金额精度,整数分,以分为单位,Decimal,Decimal(str),round 半偶,银行家舍入,HALF_UP,ROUND_HALF_EVEN,四舍五入,取整,截断,int 截断,4.35*100,2.675,对账,发票合计,含税,逐行取整 vs 汇总取整,口径差,表示差,差额,容差,math.isclose,rel_tol,abs_tol,1e20,先取整再比,NaN,nan != nan,NaN in list,identity 比较,sorted NaN,max NaN,JSON NaN,allow_nan,非标准 JSON,Inf,inf-inf,雪花 ID,大整数,2^53,9007199254740992,float64,精度丢失,ID 字符串,json parse_int,字符串转数值,int(\"42.0\"),全角数字,Unicode NFC NFD,规范化,等值语义,判据设计,假负数,假通过,Agent 工程,财务对账,自动化可靠性,Python 标准库,selftest,退出码,可复现,Windows,CPython 3.11",
    },

    "agent-filename-path-boundary-guide": {
        "title": "写了 7 个字节，磁盘上是 0 字节，os.path.exists() 还说 True：Agent 拿标题当文件名「九道边界」实测",
        "description": "2026-12-14 本机实测（Windows 11 10.0.28000 + CPython 3.11.15 + NTFS LongPathsEnabled=1，对照 WSL2 ext4 与 /mnt/c drvfs，工具 tools/pathlim/path_probe.py selftest 23/23）：①把标题当文件名 write() 返回 7 字节、os.path.exists() 为 True，而目录里只有 'Episode 3'、磁盘上那个文件 0 字节——后半截变成了 NTFS 隐藏数据流（ADS），四个读数三个说「成了」；②冒号是唯一有四种结局的字符：'Episode 3: Undertow.txt'→截断+ADS（基文件 0 字节）、'log.txt:secret'→只藏流、'C:报告.txt'→丢前缀变'报告.txt'、'd:temp.txt'→写到 D:\\temp.txt 换了盘，而全角「：」是普通字符；ADS 不随 copy2 复制、删基文件即消失；ext4 上 'a:b.txt' 是合法独立文件，WSL 走 /mnt/c 却同样变 ADS（清单 12 vs 13）；③「255」不是一个数：NTFS 数 255 个 UTF-16 单位（中文×251=757 字节仍 OK），ext4 数 255 字节（中文只能 83 个，84 就 ENAMETOOLONG）——同一名字差 3 倍；而校验器 len(name)<=255 对 😀×130 放行（len=130）磁盘却 errno 22（UTF-16 260 单位），三把尺三个数；④名字『看起来一样』不等于同一个文件：连写 报告终稿.txt/.TXT/.txt./.txt␠ 只有 1 个文件（尾部点、尾部空格、大小写全被吃掉，无声覆盖），'a.'/'a '/'a...' 都坍缩成 'a'，'...' 报 PermissionError 13，ext4 上 'a.' 与 'a' 是两个文件；⑤真正非法的只有 <>\\\"|?* 六个（errno 22），控制字符 \\x01/\\x1f/\\x7f 反而允许，CON.txt 等带扩展名是普通文件；⑥NFC/NFD 两个肉眼相同的 café.md 在 NTFS 与 ext4 上都并存 2 条（都不归一化）；⑦同一 2797 字符深路径六工具三种判决：Python/Node/cmd/zip/tar/rmtree 全通、git add 默认 rc=128 而 core.longpaths=true rc=0、subprocess(cwd=) 直接 WinError 267、rmtree 加 \\\\?\\ 前缀反报 FileNotFoundError 3；⑧拼接与逃逸是两件事：ntpath.join 把 '/etc/passwd' 变成 '\\\\etc\\\\passwd'（盘根相对）、绝对路径丢基目录，pathlib 对 '../../etc/passwd' 的 escaped 判据返回 False 而实际逃到 /etc/passwd，实测 root/a/b 里写 ../../escaped.txt 落到 root/（landed_outside=True），给出 realpath+commonpath 判据（四例实测）；⑨九条落地规矩（禁 ASCII 冒号、按 UTF-8 字节 ≤251 预算、写完回读 listdir 逐字节比对+核对 getsize 等于 write 返回值、归属用 realpath+commonpath、各工具链各测一次等）与五条边界声明（只测 NTFS/ext4/drvfs、路径长度依赖注册表开关、裸设备名本次是 errno 22 拒绝而非写进控制台、未测 macOS APFS/SMB/FAT32、数字只属本机本次）。",
        "keywords": "文件名,路径边界,标题当文件名,文件名清洗,sanitize filename,非法字符,冒号,NTFS ADS,Alternate Data Stream,隐藏数据流,数据流,基文件 0 字节,write 返回字节数,os.path.exists 假成功,listdir 回读,路径遍历,path traversal,目录穿越,realpath,commonpath,pathlib escaped,PurePosixPath,PureWindowsPath,os.path.join,ntpath,盘根相对,UNC,长路径,MAX_PATH,260,LongPathsEnabled,注册表,git core.longpaths,git add rc=128,WinError 267,NotADirectoryError,subprocess cwd,rmtree,zipfile,tarfile,NAME_MAX,255 字节,255 字符,UTF-16 单位,代理对,emoji 文件名,len vs bytes,字节预算,尾部点,尾部空格,大小写不敏感,无声覆盖,NFC,NFD,Unicode 归一化,大小写敏感,ext4,drvfs,WSL,/mnt/c,FILE_FLAG_POSIX_SEMANTICS,设备名,CON,NUL,COM1,控制字符,文件名编码,跨平台文件名,Agent 落盘,产物命名,安全写文件,原子写,失败判据,假成功,退出码,可复现,selftest,Windows,Linux,Python 标准库",
    },

    "agent-durable-write-semantics-guide": {
        "title": "Agent 回了一句「已保存」，进程被杀后文件里是 0 字节：写盘的四个层，只有最后一层对读者成立",
        "description": "2026-11-23 本机实测（Windows 11 10.0.28000 + CPython 3.11.15 + NTFS/GM7000，数字全部原样输出）：open().write() 返回成功只说明数据进了用户态缓冲区，到读者打开文件那一刻中间还隔三层，而每一层失败时进程都回答「成功」。①L0 缓冲层：子进程写 3,000 B 后 os._exit（不 close 不 flush）→ 8/8 次文件 0 字节（小于 8 KiB 缓冲区，一个字节都没推给内核，「写几 KB 的配置/状态文件」是最危险的一档）；写 192,000 B 同样硬退出 → 8/8 次 186,000 B，少的那 6,000 B 正好是两块 3,000 B chunk＝落进 8 KiB 缓冲未推出的部分（丢多少是可算的，不是随机数）；加一次 flush 即 192,000 B 全额落地，但 kill 只杀进程、页缓存还活着，flush 保证的是「离开进程」不是「离开机器」。②写到一半被杀 20 轮：覆盖写 open(path,'wb') 得到 13/20 残缺（既非旧全文也非新全文）、7/20 旧内容；同目录临时文件 + fsync + os.replace 得到 0/20 残缺。但那 7 个「旧内容」不能读成安全——独立校准 spawn 到首个字节 87.1–102.8 ms（10/10 测到：101.3/96.9/90.7/96.0/92.6/102.8/97.6/92.0/87.1/97.4），kill 延迟 20–210 ms 里前 7 个（20–80 ms）还没走到打开文件，所以「被杀后文件还是旧的」里混着「还没开始写」与「已原子写完」两个世界。③并发读者：写进程每块 sleep 4 ms，读者轮询 2,900 次 → 覆盖写 1,130 次（39.0%）读到既非旧也非新，残缺尺寸 3,000–189,000 B（最短 3,000 B＝第一个 chunk 写出去而 truncate 已生效，是一份「短而合法」的残文件，被截断的 CSV/JSON 前缀照样能解析→不会报错只会算错），另有 105 次读到「已写完但马上被替换」的假完成态；原子写 0/4,000（NEW 一次未出现，因为读者 4,000 次轮询在替换生效前跑完，这一格证的是「看不到中间态」不是「一定看得到新内容」）。④Windows 特有失败两种：读者只是 open(target,'rb') 后 read(1)，os.replace 就 10/10 报 PermissionError(errno 13)（MoveFileEx 需要 FILE_SHARE_DELETE 而 CPython open 不带），句柄一关同一替换立刻成功；POSIX 配方最后那步目录 fsync —— os.open(dirname, os.O_RDONLY) 实测 PermissionError 13 且 os.O_DIRECTORY 根本不存在，照抄配方会得到一条谁也看不懂的权限错误而不是「可以不写」。⑤代价（4,096 B × 400–500 次，5 轮独立测量取 p50）：只写 167/178/204/221/234 µs；+flush 159–227 µs（0.95–0.97×，flush 不要钱，差在噪声里）；+flush+fsync 517/544/598/636/660 µs（2.21–3.80×）；原子 tmp+fsync+replace 953/1030/1041/1198/1256 µs（4.07–7.05×）——每 1,000 个状态文件多花约 0.5–1.1 秒。别用 mean 报：同一轮 p50=544 µs 而 mean=1,549 µs、p95=12,352 µs，一次扫盘就把均值拉到 2.8 倍、p95 拉到 22 倍，「平均 1.5 毫秒」是错的，「p50 0.54、5% 会到 12 毫秒」才对。⑥自检抓到自己的错：第一版 selftest 有 2 条断言 FAIL（期望 0 字节实得 3,000），因为 os._exit 写在 with open() 块外面，with 出口已 close+flush，根本没模拟出「缓冲区还活着就死」——自检的价值不是证明工具对，是证明它测的是它声称测的东西。⑦工具 tools/durable/durable_write.py：probe/bench/selftest 三子命令、纯标准库零依赖、15/15 自检、退出码 0 通过/2 观察到缺陷/3 零输入或参数非法（≠干净）/5 自检失败；含 12 项上线清单（同目录同文件系统、fsync 在 replace 之前、PermissionError 退避、残骸按龄清理、断言内容∈{旧,新} 而非文件存在或大小非 0）与 8 条边界声明（读数只属本机本次、fsync 那层没验证——本工具只能让进程死不能让机器死、kill 延迟含解释器启动成本、TORN 判定是字节全等、读者是轮询不是订阅所以 39.0% 不是概率、未测多写者并发替换、bench 只测 4 KiB、未测 SMB/NFS）。",
        "keywords": "原子写,atomic write,写盘语义,durable write,fsync,flush,缓冲区,BufferedWriter,os.replace,os.rename,临时文件,tmp 文件,进程被杀,数据丢失,0 字节文件,半份文件,torn read,截断文件,并发读者,读者看到中间态,crash consistency,崩溃一致性,断电,页缓存,page cache,FILE_SHARE_DELETE,PermissionError at replace,Windows 文件共享模式,目录 fsync,O_DIRECTORY,BufferIO,json 状态文件损坏,checkpoint 落地,state.json,产物完整性,内容哈希校验,Agent 工程,自动化可靠性,可观测性,写放大,fsync 成本,p50 vs mean,长尾延迟,selftest,退出码门禁,零输入不是干净输入,Windows,NTFS,Python 标准库",
    },

    "agent-reproducibility-probe-guide": {
        "title": "同一个脚本 20 次跑出 20 个结果，而它每次都退出码 0：可复现性要量的不是「不同」，是「哪一根轴」",
        "description": "2026-11-18 本机实测（Windows 11 10.0.28000 + CPython 3.11.15，数字全部原样输出）：同一段流水线跑 20 次出 20 个不同产物，而每次都退出码 0、字段齐全——「不一致」是一个读数，不是一个结论。①量：probe 给每次 stdout 记 sha256 数版本；有缺陷样本 20/20 不同、首个分歧在第 194 字节，修好的样本 1/20；把轮数提到 60 仍是 60/60——不同结果数上限就是轮数，20/20 是饱和读数不是「100% 不同」；单轴样本 print(hash(...)) 100 次得 100/100，而首个分歧出现在偏移 1（整数位数一变首字符就变），所以分歧偏移不携带原因。②归因：A 段累加修复（一根一根修、每步重测）到「修了四根」还是 12/12，只有五根全修才 1/12——累加只能读到「要全修」，四根互相遮盖读不出哪根算数；B 段留一法（五根里只留一根不修）4 根各自独力炸掉，唯独 DIR 单独留着是 1/12。③DIR 那一格不是「目录顺序安全」：24 个文件按固定乱序创建（首建 artifact_16.txt），换 20 个进程做 20 次 os.listdir → 1 种顺序且等于 sorted()——NTFS 用 B 树按名返回，这一根在本机天然不产生分歧（20/20 同序），换 ext4/APFS/overlayfs 未测；故归因只能在本机做、结论不能跨机器搬。④静态清单治不了产物字节：5 条规则扫 962 个真实文件，pip 398/40 条、setuptools 346/90 条、urllib3 36/1、flask 24/3、requests 18/0，HIGH 全 0；本仓库 tools/ 34 文件 2 条 HIGH 全在 samples/ 阳性样本里（阳性必中、成熟代码不乱报）。pip 那 40 条 MEDIUM 逐条看是 set() 局部累加器与库内部 listdir 返回值，无一条落进 pip 产物。⑤第一条规则自误报 23 条：RP004（hash() 进产物）首版在 pip 报 29 条 HIGH，其中 23 条是 __hash__ 里的 hash()（进程内哈希协议，永不跨进程比对）→ 改为分级+记账（__hash__ 豁免但计数 23 处／只进内存对象 MEDIUM／成为返回值或序列化参数才 HIGH），改后 29 HIGH → 0 HIGH，pip 剩 RP004 MEDIUM 7 条；「我不认识它」不该报成「你写错了」，「我不报它」也不能等于「我没看见它」。⑥门禁阈值必须能选：首版「有发现即退出 2」会让 pip(40)/setuptools(90) 永远红，等于逼人写 || true；加 --fail-on high|any|none 后成熟库全 PASS、自建阳性样本 FAIL，三档都有 selftest 断言。⑦跑不完的那次：setuptools 346 文件 12MB 首次 420 秒未完，单取 347KB 的 fastjsonschema_validations.py 一个文件也 >390 秒未完——根因是 CPython ast.get_source_segment 每次调用都 splitlines() 整个源文件，成本=节点数×文件字节；按 source 对象缓存行切片后 pip 96.4s→1.391s（约 69×，发现数 40 条逐条相同，纯性能修复判据未动）、347KB 单文件 >390s→283ms、setuptools >420s→1.376s；另加 --max-bytes 默认 1MB「跳过并记账」。⑧工具 tools/repro/repro_probe.py：probe/ablate/audit/selftest 四子命令、纯标准库零依赖、35/35 自检、退出码 0 一致或门禁通过/2 有分歧或门禁失败/3 零输入（≠干净）/4 INVALID 全轮失败（空输出的一致不是可复现）/5 自检失败；含 12 项上线检查清单与 9 条边界声明（读数只属本机本次、DIR 那一格不构成跨平台结论、probe 只看 stdout、20/20 是饱和读数不是概率、ablate 只对遵守 DET_* 约定的样本有效、audit 是语句级不跨函数、HIGH=0 不等于可复现、--max-bytes 会真跳过、selftest 不覆盖网络与文件系统行为）。",
        "keywords": "可复现性,reproducibility,可重现构建,reproducible builds,非确定性,nondeterminism,产物指纹,sha256,PYTHONHASHSEED,内建 hash,hash() 跨进程,__hash__ 协议,集合遍历顺序,set 顺序,os.listdir 顺序,NTFS 目录序,ext4 目录序,目录列举排序,sorted,时间戳进产物,now() 泄漏,SOURCE_DATE_EPOCH,随机数未播种,random seed,留一法,leave-one-out,ablation,归因,累加修复,对照实验,饱和读数,discrete oracle,INVALID 不是一致,空输出的一致,退出码门禁,fail-on,零输入不是干净输入,静态规则,误报率,精确率,AST 静态分析,ast.get_source_segment,splitlines 开销,超大文件跳过,max-bytes,记账豁免,AI Agent 工程,自动化可靠性,CI 门禁,Python 标准库,selftest,Windows,幂等对比,差异定位,first divergence",
    },
    "agent-secret-leak-boundary-audit-guide": {
        "title": "凭据扫描器在 3,517 个真实文件上报了 10 条 HIGH、0 条是真的：漏没漏出去，要问的是「我这条钥匙复制到了哪」",
        "description": "2026-11-11 本机实测（Windows 11 + Python 3.14.6 / CPython 3.11 stdlib，数字全部原样输出）：凭据泄漏只有很小一部分能靠「值长什么样」发现——同一个字符串在测试夹具、文档示例、真代码里长得一模一样，只看文本永远分不出来。①值形态层精确率实测 0/10：扫 5 份真实语料 3,517 个文件 42.1MB 得到 242 条发现、10 条 HIGH，逐条核对后真凭据 0 条（全是 mock 与文档示例）；一条捕获类缺少 ( [ { 三个排除字符，把「赋给敏感名字的表达式」当成字面量（标准库 3 条噪声降到 1 条）。②身份层给出可执行数字：拿本机 .env 当 vault 挑出 14 个键，扫 934 个文件发现同一把平台密钥有 81 份明文拷贝（80 个 .py + 1 个 .json），逐字节命中；同一个 vault 换扫另一个仓库是 0 份。81 份该不该动，先要知道是 81。③边界层三个桶：tracked（git ls-files）、history（git rev-list --objects --all + cat-file --batch，含已删除文件）、archives（zip 成员）。真实两仓库共 10,882 个对象（299+375、1,680+8,528）0 越界——但「没抓到过东西的检查器报 0」和「它坏了」长得一模一样，所以必须做阳性对照：合成仓库三种越界形态各一份，4 条全中，其中 ghp_SYNTH token 只存在于 history 桶、git grep 报 0。④26.8–28.8ms/blob：第一版每个 blob fork 一次 git cat-file，速率与 blob 大小无关（量的是 Windows 进程创建成本，不是 IO），换成一条 --batch 管道后加速 98.1x / 161.5x，8,528 个 blob 的仓库从约 4 分钟降到 14.16 秒。读 git 对象必须按字节（--batch 输出在第 1,196,266 字节处 UnicodeDecodeError，stdout 直接变 None）。⑤零输入不是干净输入：把 MSYS 路径交给原生 python.exe 扫了 0 个文件，第一版打印 crossed_boundary=0 并 exit 0，看起来是完美绿灯；现在返回 zero_input + 退出码 4，四个子命令统一 0 干净/2 有发现/3 前置不满足/4 零输入/5 自检失败。⑥工具 tools/secretleak/secret_leak_audit.py：scan/copies/boundary/selftest 四子命令，703 行纯标准库零依赖，40/40 自检，所有输出默认打码；阳性对照一条命令重建（samples/poscontrol/build_poscontrol.py，blob 哈希只由内容决定）。含 12 项上线检查清单与八条边界声明（高熵规则默认关闭：打开后标准库 1,429 个文件从 1 条变 17 条、全是 base64 常量与标识符；上下文分类只认 # 和 >>>，模块 docstring 里的示例会被当成真值；copies 只比字节完全相等，base64/拼接/截断的拷贝不在账本里；boundary 不做历史改写检测，也不知道有没有人 clone 过——真漏过一次的处置顺序是先轮换钥匙再清历史，不是反过来）。",
        "keywords": "凭据扫描,secret scanning,密钥泄漏,API key 泄漏,token 泄漏,git 历史泄漏,git grep 只看工作区,git rev-list,git cat-file --batch,历史 blob,已删除文件,zip 归档泄漏,值形态扫描,精确率,假阳性,高熵规则,entropy,掩码输出,敏感变量名,copied secrets,拷贝账本,边界越界,阳性对照,零输入,退出码门禁,假绿灯,false green,selftest,git filter-repo,轮换密钥,rotate credentials,.gitignore,.env,连接串泄漏,Windows 进程创建开销,subprocess,Agent 安全,供应链安全,DevSecOps,Python 标准库",
    },
    "agent-idempotency-side-effects-guide": {
        "title": "同一段重试，503 时只扣一笔、超时后收两遍钱：Agent 副作用幂等性的 10 个实测场景",
        "description": "2026-11-02 本机实测（Windows 11 + Python 3.14.6，真实 socket + 真实 JSONL 账本，连跑两遍结果相同，数字全部原样输出）：①同一段重试、同一个扣款服务，只把失败相位从「提交之前」换成「提交之后」，3 个意图的扣款笔数从 3 变成 6（6 次请求→6 笔扣款，同一意图两个不同凭据 rcpt_60cb1f98 / rcpt_677c864b）；日志里每一次都写「成功」，客户端读到的却都只是 status=None kind=transport——「请求从未到达」与「钱扣了、回包丢了」在客户端是同一个异常类别，没有能力分辨。②十个场景的完整矩阵：提交前失败+朴素重试 6 请求/3 笔/0 重复（安全）；提交后丢回包+朴素重试 6 请求/6 笔/3 重复；同故障下意图键+服务端原子去重 6 请求/3 笔/0 重复（第二次 replay=true，返回第一笔凭据，账本不增行）；每次尝试换新键（per_attempt）6 笔/3 重复=有键等于没键；内容哈希去重（两笔同额不同单）2 意图/1 笔/0 重复/1 丢失=少收 50% 而订单显示支付成功；check-then-act 并发（2 线程同键 10 轮，窗口 50ms）20 请求/20 笔/10 重复=10/10 轮全重复，不是偶发是必发；原子去重同样并发 10 笔/0 重复；at-most-once（不重试）3 单全丢（lost=3）；幂等窗口 0.1s 短于重试退避 0.35s 时键过期=没键（3 重复）；键存在内存、进程重启丢了 store 再用同一把键重试 1 意图 2 笔/1 重复。③三条硬要求：键由意图推导（规范化=键排序+去首尾空白）、去重窗口必须≥最坏重试跨度（含人工补单与隔夜重跑）、键必须与副作用同一次写入落地（重启后仍可查）。④验收三数 committed/distinct_intents/duplicates/lost，缺一条都能混过去：只看 dup=0 会漏掉「少收 50%」，只看 lost=0 会漏掉重复扣款；断言要落在账本行数与意图集，不能断言 HTTP 200 或客户端自报 success。⑤按相位给六行重试动作表（连接被拒/DNS 失败可原样重试、4xx 不重试、408/425/429 按 Retry-After、5xx 与超时与 200+半截 body 都必须带同一把键重试），以及 12 项上线检查清单（副作用接口是否接受幂等键、键是否前置持久化、并发路径用唯一约束而非 check-then-act、重试总预算、对账作业非零即报警等）。⑥工具 tools/idem/idem_probe.py：probe/classify/selftest 三子命令，纯标准库零依赖，31/31 自检，退出码 0 全一致/2 有场景与声明不符/3 前置条件不满足/4 零输入/5 自检失败。含七条边界声明（读数是本机一次实测换平台要重测、服务端是语义复现不是真实支付网关、故障注入确定不覆盖随机丢包与网络分区、只测单进程共享 store、TTL 0.1s 只为秒级复现、幂等不替代 T+1 对账、只对有副作用且可重试的调用成立）。",
        "keywords": "幂等性,idempotency,幂等键,idempotency key,副作用,重试,retry,重复扣款,双重扣款,double charge,at-least-once,at-most-once,exactly-once,提交前失败,提交后丢回包,丢响应,超时重试,请求已生效,结果未知,replay,重放,去重窗口,TTL,幂等窗口,意图键,内容哈希去重,少收钱,丢单,check-then-act,先查后写,原子去重,唯一约束,并发重复,竞态,账本对账,reconcile,duplicates,lost,断言账本,假成功,HTTP 200 不算证据,错误分类,4xx 不重试,429 Retry-After,5xx 重试,重试预算,指数退避,支付网关,发券,发短信,Agent 工程,自动化可靠性,Python 标准库,selftest,退出码门禁",
    },
    "agent-clock-calibration-guide": {
        "title": "time.monotonic 把 5 毫秒读成 0、本机时钟快 3.26 秒：Agent 计时的四个钟，只有一个是量具",
        "description": "Agent 的超时、限速、耗时统计、事件时间戳都默认「刻度够细、钟不会偏、时间戳能排序」，2026-10-30 在本机（Windows 11 + Python 3.14.6）实测三条全不成立，数字全部原样输出。①四个钟的真实刻度：20 万次连续读只统计「值变过」的次数——time.time 只推进 10 次（刻度 0.000500s）、datetime.now 78 次、time.monotonic 只推进 1 次（刻度 0.015000s，跨 5 秒 320 次推进＝0.016×200+0.015×120）、perf_counter 199,375 次（100ns）、perf_counter_ns 184,783 次；结论是「测耗时用 monotonic」这句流行建议在本平台只解决「不倒退」、没解决「看不清」。②同一负载三种钟记账（60 次 sleep(0.005)，真值 0.3257s）：time.time +0.064%、monotonic +0.720%、perf_counter −0.027%——但 monotonic 单次读数 65% 读成 0、35% 读成 15.6ms，量化误差求和时互相抵消、单点上完全不抵消（「平均值正确」掩盖「单点错误」）。③sleep 九档实测：请求 0.0001s 实得 0.000499（4.99×）、0.001 实得 0.001495（1.50×）、0.002→1.21×、0.005→1.08×、0.01→1.04×、0.0156→1.02×、0.02→1.02×、0.05 与 0.1→1.00×，固定开销约 +0.5ms，故 sleep 的语义是「不早于」不是「等于」。④限速两种写法同机器对比：naive（每轮 sleep(1/rate)）在 10/50/100/500/1000/2000 每秒下达成率 99.8/98.8/96.5/82.1/67.3/49.3%，绝对时刻表（next=last+1/rate，落后跳过睡眠）全部 100.0%——naive 误差逐轮累加，达成率＝interval/(interval+0.5ms)。⑤逐次记账 vs 一次测量，4 个 n × 每个连跑 3 次：墙钟累加误差 n=200 −100%/三跑、n=600 +16.1%/+14.2%/+129.5%、n=1500 −1.3%/−3.1%/−3.0%、n=3000 −0.5%/−26.2%/−75.6%（方向和幅度都在跳）；单调钟累加 12 次全部落在 −17.9%~−20.0%（漏的是循环体与第二次读钟的开销，有方向有解释）。⑥时间戳不能当顺序：2000 个快事件用 time.time 打戳只有 3 个不同取值、并列率 99.9%，perf_counter 并列率 0.0%——按时间戳排序等于按排序算法稳定性排序。⑦墙钟本身不准：UDP NTP 三源 offset time.windows.com +3.259s / pool.ntp.org +3.266s / ntp.aliyun.com +3.263s（极差 6.4ms），HTTP Date 头交叉 +3.496s / +4.020s（秒级分辨率）→ 本机比真实时间快 3.26 秒，此时「跨机比时间」「用本机 now 判过期」全部静默错 3 秒。⑧用墙钟判 50ms deadline：300 次里 202 次越界（67.3%）、最大越界 0.527ms＝一个刻度（1.05%）、32.7% 样本读成「小于预算」——精度下界由刻度决定不由代码决定。⑨工具 tools/clock/clock_calib.py（ticks/sleep/pacer/account/deadline/witness/ntp/all/selftest，纯标准库，22 项自检全绿，退出码 0 正常/2 发现异常/3 前置条件不满足/4 零输入/5 自检失败），今日 ntp 退出码就是 2（verdict=CLOCK_OFFSET）。⑩自检抓到的两个真问题：第一版断言「单调钟记账损失≤墙钟」当场 FAIL（mono 19.33% vs wall 3.97%，因为墙钟向上取整会把账记成比事实还多、损失可为负）；「零增量占多数」只能在「刻度>10×单笔耗时」时断言，否则记 SKIP 并打印原因，乱断言比跳过更糟。含 12 项上线检查、七行「钟–用途」绑定表与七条边界声明（读数只属本机本次、Windows monotonic 走 GetTickCount64 而 Linux 通常纳秒级要重测、SNTP 未认证只能测量级、HTTP Date 只作交叉印证、busy-wait 故意的、不测系统时钟被跳变、不替代 profiler）。",
        "keywords": "time.monotonic 分辨率,monotonic 15.6ms,GetTickCount64,time.time 刻度,perf_counter,perf_counter_ns,datetime.now,计时不准,耗时统计,量化误差,单次读数,求和误差,profiling 开销,sleep 精度,Windows timer,sleep 超时倍数,节拍器,限速写法,绝对时刻表,naive sleep rate limit,达成率,令牌桶,burst,逐次记账,累加误差,时钟刻度,事件时间戳,并列率,tie,排序稳定性,seq,单调递增,墙钟偏移,NTP,SNTP,时钟同步,offset 测量,HTTP Date 交叉验证,deadline 判定,超时精度,busy-wait,Agent 工程,自动化可靠性,可观测性,时间语义,跨机时间对齐,Python 标准库,selftest,退出码门禁,条件断言,伪不变量,Windows 计时,时钟校准",
    },

    "timeout-phase-splitting-guide": {
        "title": "同一个端口，timeout=2 判超时、timeout=3 判「拒绝连接」：把超时拆成五段，才知道该修哪一段",
        "description": "2026-10-28 本机实跑的请求超时分层测量（数字全部原样输出）：①一个 21 秒的悬案——会话开始时 curl https://github.com/ 返回 000 / time_total=21.025939，同一会话稍后同一 URL 返回 SLOW_UP / 71,240 字节 / 0.803 秒；单独测量「系统何时放弃」得到 21.015 秒（WinError 10060），两者只差 10.94 毫秒，证明那 21 秒不是任何人的超时，而是内核 SYN 重试放弃点——把阈值从 10 改成 30/60 在这一层等于什么都没做。②十个目标的逐阶段读数（DNS/TCP/TLS/首字节/整包 + 实等 elapsed）：api.github.com 0.0147/0.0963/0.2038/0.1579/0.7549、github.com 0.0066/0.0795/0.0827/0.2366/0.8030、Pages CDN 1.7553、api.deepseek.com 0.1461、本机开着端口 0.0472、raw.githubusercontent.com（TCP 从未建立）6.0003、10.255.255.1 6.0000、不存在的域名 0.0010——**最快与最慢的失败差 6000 倍，而在日志里都叫 timeout**。③同一个关闭端口、只改阈值就翻转判定：关闭环回端口的 RST 到达 2.0149/2.0090/2.0064 秒（三次复跑），timeout=2.0 判 CONNECT_TIMEOUT（tcp=2.0002）而 timeout=3.0 判 CONNECT_REFUSED（tcp=2.0129）——判定名不是事实，读数才是。④六态判定（UP/SLOW_UP/STALLED_NO_BYTES/STALLED_PARTIAL/TRUNCATED/CONNECT_*/TLS_FAIL/DNS_FAIL）与「有进展=字节到达，不是时间」的判据；相位占比不稳定（同一目标十分钟内 TLS 段 0.5202→0.0827，6.3 倍），相位拆分只用于定位断点、不用于容量估算。⑤每段归谁管（DNS/内核与过滤驱动/证书与服务端/上游排队/链路）与七行重试动作表，红线是「请求已发出且可能产生副作用之后不重试」。⑥重试预算公式与实测：3 次 × 6 秒阈值串行 18.01s（复跑 18.19s），并行 3 次 6.05s（3.0x），对「连不上」串行重试是纯乘法。⑦分相位超时的四种写法（requests (connect,read) 元组 / httpx Timeout 四段 / 裸 socket settimeout / curl 的 --connect-timeout 与 --max-time 之分，后者不是分相位）。⑧工具 tools/timeout/phase_probe.py（probe/classify/selftest，纯标准库，32 项自检，退出码 0 有进展/2 连上没走完/3 没连上/4 零输入/5 自检失败），classify 对今天十行读数离线复判与在线判定 10/10 一致，样本 tools/timeout/samples/live_readings_20261028.json。⑨写这个工具时自检抓出的三个真 bug：中途解析的头部被当成最终头部（正常 200 被判 TRUNCATED）、断言写成了平台假设（「关闭端口必 RST<0.05s」在本机实测 2.01s 直接打脸，改为锁不变量）、相位缺失被当成相位失败（https 且 tls_s 为空被判 TLS_FAIL，把两个「TCP 从未建立」的样本判成两种相反动作）——三条都已补成回归断言。含十条落地规则与七条边界声明（只描述一次测量、不预测下一次、read_cap 是工具自己的上限不冒充对端截断、无 deepest_phase 时不猜）。",
        "keywords": "超时,timeout,connect timeout,read timeout,分相位超时,DNS解析,TCP连接,TLS握手,首字节,TTFB,time_total,curl --connect-timeout,--max-time,requests timeout tuple,httpx Timeout,settimeout,SYN重试,WinError 10060,WinError 10061,RST,连接被拒绝,CONNECT_REFUSED,CONNECT_TIMEOUT,DNS_FAIL,TLS_FAIL,STALLED_NO_BYTES,STALLED_PARTIAL,TRUNCATED,Content-Length,chunked,假成功,重试预算,retry budget,指数退避,幂等重试,负期望重试,网络诊断,链路排查,CLI工具,退出码门禁,selftest,采样与判定分离,离线复判,classify,AI Agent工程,自动化可靠性,Python标准库,Windows网络,过滤器驱动,页面无响应排查",
    },
    "agent-output-truncation-detection-guide": {
        "title": "翻到空页不等于读完了：533,692 条里拿到 1,000 条，服务端在你越过上限之后把「总量」也改成了 0",
        "description": "Agent「读到」与「读完」之间隔着一个必须有人提供的数字（数字均为 2026-10-26 本机原样读数）。①四种「读了一半」只有一种会喊出声：好截断（读 465,000 字节/5,000 行文件返回 1,042 行，同时给 truncated_by=bytes + total_lines=5000 + next_offset=1043）、坏截断（GitHub commits per_page=1000：5/5 次 200+半截 body，IncompleteRead(49311 bytes, 16225 more expected)，49311+16225=65536 正好一个 64KiB 分块）、静默封顶（请求 limit=5000 实得 1000 且无 total/has_more/next/Link 任何总量字段）、假完整（翻到空页被当成读完）。②同一端点只改每页条数：per_page=1 一次成功、per_page=100 十八次只成功一次（5.6%）、per_page=1000 五次全半截——「接口不稳」多半是「一次要得太多」；且那唯一一次干净的 200（634,981 字节/100 条）自身带着 rel=next 指向第 1,102,337 页。③Algolia 现场：nbHits=533,689 但 hitsPerPage=5000 只给 1,000 条且 nbPages=1；hitsPerPage=100 翻到 page=9 正常（第 1,000 条），page=10 越过硬顶返回 200 + hits=0 + nbHits=0 + nbPages=0——行业默认的「空页即结束」循环会安静成功退出、拿到 1,000/533,692（0.19%）且没有任何字段与「已取全集」矛盾；三次读到的总量 533,688/533,689/533,692 分钟级漂移，故对账不能要求纯相等。④判定必须是三态而非两态：COMPLETE 需要正面证据（total==items / has_more=false / 结束标记 / 行数字节都对上），TRUNCATED 需要截断证据，UNKNOWN 是默认结局而非「应该没问题」。⑤八条规则 TR001-TR009 分三层（流层 Link/字节数、集合层 total/has_more/覆盖区间、语义层截断措辞/空页归因），其中 TR006「请求大于实得且实得命中常见上限且零总量字段」故意判 UNKNOWN 而不是 TRUNCATED——分不出来就别写成已确认。⑥工具 tools/trunc/trunc_probe.py（judge/selftest，纯标准库，25/25 自检，退出码 0 COMPLETE/2 TRUNCATED/3 UNKNOWN/4 零输入/5 自检失败）+ 六份快照（四份现场实测：Algolia、GitHub 两个、本地大文件；两份文件名里直说 constructed_ 的构造样本），六条判定输出逐字贴出。⑦四条落地硬规则：工具返回必须带总量三件套之一、UNKNOWN 不许写成产出、终止判据不能只看空页且要允许总量漂移、重试前先分类错误（200+parse fail=半截要降 page size，4xx=请求错，200+parse ok+零总量字段=去补证据）。含六条边界声明（快照是调用方提供的事实、不做语义判重、TR006 是怀疑不是结论、抖动时不判 COMPLETE 是故意的、续读点只是建议 Algolia 那条路径 1,000 就是硬顶、自检不覆盖网络行为）。",
        "keywords": "输出截断,truncation,分页,pagination,翻页,空页即结束,终止判据,total vs items,nbHits,nbPages,has_more,next_offset,Link rel=next,分块传输,chunked,IncompleteRead,半截正文,HTTP 200,parse fail,静默封顶,silent cap,limit 上限,数据完整性,全集证明,三态判定,COMPLETE TRUNCATED UNKNOWN,假绿灯,退出码门禁,selftest,GitHub API,Algolia,HN 搜索,大文件读取,read budget,续读点,resume,重试分类,错误分类,降 page size,AI Agent 工程,上下文截断,context truncation,RAG 取全,爬虫翻页,数据对账,零输入不是干净输入",
    },
    "parallel-tool-call-safety-guide": {
        "title": "同一个追加写，Linux 丢 0 条、Windows 丢 309 条：并行工具调用里什么能并、什么必须排队",
        "description": "并行工具调用的三层判据与全程实测（数字均为本机原样输出）：①并行到底能省多少——四类负载同一并发度差 10 倍以上：24 个 3MB 文件 sha256 串行 0.658s，P4 0.416s/P8 0.413s/P24 0.420s 封顶 1.59x；20 次进程启动 0.400s→P4 0.039s（10.4x）；12 次纯等待 3.004s→P4 0.753s(3.99x)/P12 0.252s(11.94x)；12 次真 HTTP 11.521s→P4 0.642s(17.96x) 但 P12 掉到 0.886s(13.00x)。并给出「加速比 19.53x 超过并发度 4」的假象来源：串行基线里含每次约 0.4s 的进程开销，纯线程复测立刻回到 3.99x——加速比衡量的是固定开销占比，不是并发能力。②写为什么必须排队：8 写者×10 轮的读改写丢 87%（期望 80 实得 10/11/10）；追加写也丢（18/29/24）。2×2 实测定位变量：屏障同步+每条重开丢 67/240、屏障同步+单 fd 只活 15/15/16 条（丢 194/240）、错峰启动两格全 0；同一脚本在 WSL Ubuntu 四格全 0/240——Windows 261 条 vs Linux 0 条，得出「Windows 的 O_APPEND 是打开时取位置、不是每次 write 原子」，并说明错峰不丢只是时序没重叠的运气（probe 复跑读到 0 条与 20 条两种结果）。③三层判据分离（声明的 plan / 实际的 ledger / 底层的 probe）与各自单独使用的失效方式。④真实 9 任务文档站刷新 spec：9 调用→5 批、最大宽度 4、理论加速仅 1.73x（受最长串行链 sitemap→commit→push 限制，调大 max_parallel 无效）。⑤分批器第一版真实 bug：贪心只查冲突不查方向，把 render_sitemap 排到其生产者 build_index 之前（输出自洽、accounting_ok 为真），修法=批号必须大于所有冲突前置 job 的批号，批数 3→5、加速 2.69x→1.73x，并补 5 条方向断言。⑥批内失败无回滚实测（[T,F,T,T,T] → 落地 4 个文件、rolled_back 为空），批边界是唯一恢复点。⑦ledger 对账抓到的那一对正是丢掉更新的那一对（并发 final_n=5 丢 3 → RACE 检出 w7×w6 重叠 0.0150s；串行 8/0 → NO_OVERLAP），含读读重叠不算竞态、边界相接不算重叠两条判定。⑧工具 tools/parbatch/par_batch.py（plan/ledger/probe/selftest，纯标准库，44 项自检，退出码 0/2/3/5）+ make_ledger_samples.py 现场生成真实 ledger。含一页并行规则表与边界声明（plan 只知道你声明的效果、贪心非最优、probe 只测 append 语义、毫秒数为本机一次实测）。",
        "keywords": "并行工具调用,并发安全,丢失更新,lost update,读改写,WW冲突,RW冲突,exclusive冲突,文件锁,O_APPEND,append原子性,Windows文件并发,Windows丢数据,Linux原子追加,WSL对照,跨平台差异,竞态检测,race detector,ledger对账,声明与实际,原子性探测,分批,分批执行,批边界,回滚,部分失败,依赖排序,贪心着色,生产者消费者顺序,串行链,理论加速上限,max_parallel,并发度,进程启动开销,HTTP并发,P12更慢,AI Agent工程,自动化正确性,Python标准库,selftest,退出码门禁",
    },
    "agent-skill-supply-chain-audit-guide": {
        "title": "装 AI 技能/工具之前的三层验尸：1105 星的仓库里只有一个 README，写着「不要信这个仓库」",
        "description": "2026-10-21 本机实跑的供应链审计记录，三个样本对应三层检查，任何一层单独用都会给出「看起来正确」的错误结论。①结构取证（离线读 GitHub API 回包，不解包不 import）：30 个 created:>10-14 的仓库判 FARM_SUSPECT=1/NEEDS_EYES=2/ORGANIC=27，4 个无 license、4 个体积<60KB、星数中位数 1093；同一套阈值在 10-14 那轮是 FARM_SUSPECT=0/NEEDS_EYES=7/ORGANIC=23——阈值是触发器不是测量。star:watch 被显式弃用：农场的 39.5 落在正常库 40.8~570.4 区间内，完全重叠。②内容静态审计（tar.gz 不解包、不落盘）：某 MIT 红队技能库 97 文件出 203 条 HIGH/MEDIUM（H5×125/M4×25/H6×21/M6×15/H4×8/H3×7/M3×1/H9×1），按文件类型拆开后 201 条在 .md、2 条在 .json、可执行代码 0 条，安装面 install.sh 是纯拷贝零网络——命中条数不携带风险，落点才携带。给出「安装即执行 > 导入即执行 > 需调用 > 仅文档」四档判别表。③读那个文件：被判 FARM_SUSPECT 的 1105 星仓库内容扫描 exit 0 CLEAN（1 个文件 0.00MB 零命中），而那唯一的 README 内容是作者本人声明「这里没有官方 XScreenSaver 仓库……你应当不要相信它」——结构层对、内容层对，结论只有第三层给得出。附带反直觉对照实验：两轮 60 个样本把 events 全部拿掉重跑，判定 0 处变化、reasons 含到达形态 0 条，说明 WatchEvent 挤簇判据在这批样本上从未当过判据，只是解释字段。含退出码四态语义（0 干净/2 需看/3 拒绝/4 零输入/5 自检失败，「没输入」不是「输入干净」）、两个工具 selftest 20/20 与 11/11 当场读数、扫描成本 158ms/206ms/944ms、今日踩坑「--quiet 会连 --json 审计证据一起安静掉」、装之前 12 项检查清单与边界声明。",
        "keywords": "供应链审计,AI技能安全,装工具之前,GitHub仓库取证,star农场,farm suspect,star:watch,fork比,首发延迟,tar.gz不解包扫描,静态规则,curl|bash,install hook,安装即执行,在场不等于危险,命中落点,退出码门禁,零输入假绿灯,selftest,WatchEvent,到达形态,挤簇,阈值校准,启发式不是事实,codeload,gh api,repo_forensics,supply_audit,AI Agent工程,零依赖Python",
    },
    "github-push-blocked-fallback-publish-guide": {
        "title": "git push 卡死 21 秒，api.github.com 却 548 毫秒返回：把产物送上线的三条通道与 226 个 blob 的对账",
        "description": "同一天同一台机器的两次实测（数字全部为本机原样输出）：一次 git push 完全推不上去、40 分钟后又能推。核心是三条判据与一次内容寻址对账。①通道判活三态：github.com 网页与 smart-http 的 connect=0.000000、total 21.005s/21.021s、HTTP 000（TCP 根本没建立，重试无意义），同一链路 api.github.com connect=0.0966s/total 0.548s 返回 200、codeload 0.515s、Pages CDN 1.238s；恢复后 smart-http 匿名探测返回 401（=端点可达只要认证，不是失败），git ls-remote 实测 1047ms。②三条通道对比：git push 1 次连接 1 次构建 vs Git Data API 2+N 次调用 1 次构建 vs Contents API 每文件一次提交即 N 次构建；Pages 构建记录实测最近 6 次提交对应 6 次构建，耗时 16.8/17.5/18.8/21.7/26.1/56.7 秒，逐文件推等于把 17 秒乘以文件数并留下半生效窗口。③五步配方（GET ref → GET commit 取 base_tree → POST blobs → POST tree → POST commit → PATCH ref force:false）与三个静默毁结果的坑：漏 base_tree 会用新树替换整棵树、漏 mode 脚本丢可执行位、删除必须显式 sha:null、422 是并发写者信号必须中止不可 force。bench 实测六步 8 次调用 7.40s、单次往返 582–1593ms。④内容寻址对账：推送后 226 个 blob 中 224 个 SHA 相同、2 个不同，不同的两个全是纯 CRLF 文件；根因 core.autocrlf=true 且无 .gitattributes——工作区 21499B/309 CRLF/0 裸LF vs 索引 21190B/0 CRLF/309 LF，delta 恰为 309 行；blob SHA 索引 530dc37 vs 工作区原始字节 ea76284（=远端），本地树 6aaca1ec ≠ 远端树 330aed73。修法：用 git cat-file 取索引字节而非工作区字节，两侧 SHA 才恒等、树 SHA 才可作证据。⑤一次翻车：git add -A 把 33 个文件（7 个一次性脚本、2 个 .pyc、5.1MB 样本目录）塞进一次发布提交，改成点名 9 个路径 + .gitignore。⑥上线验证三件套（新页 200/21499B + 线上 sitemap 6775B + 线上 index 18531B，均需真实 UA 与 ?cb= 破缓存）。⑦工具 tools/publish/gh_tree_push.py：probe/bench/push/verify/selftest 五子命令、纯标准库、20 项自检、退出码三态（0 通过 / 2 对账不一致 / 3 前置条件不满足）。含 12 项上线检查清单与边界声明（不支持 tag/LFS/签名提交/合并）。",
        "keywords": "git push失败,github无法推送,smart-http,info/refs,401,connect超时,HTTP 000,git ls-remote,Git Data API,Git Trees API,base_tree,blob SHA,内容寻址,对账,reconcile,CRLF,core.autocrlf,.gitattributes,git hash-object,cat-file,索引字节,工作区字节,Contents API,Pages 构建次数,构建耗时,force:false,422非快进,并发写者,发布流水线,上线验证,cache buster,git add -A,.gitignore,自动化发布,Agent工程,Python标准库",
    },
    "cli-gate-false-green-audit-guide": {
        "title": "门禁工具自己怎么查体：一条静态规则命中率只有 11%，而它漏掉的那个才是真缺陷",
        "description": "给校验脚本/linter/自检工具做体检的实战记录（全部数字为本机实跑）：核心缺陷形态「空集合满足全称命题」——扫描范围 0 个文件时「没有发现问题」自动成立，于是 0 个文件被判成满分/可以合并（真实样本：某代码审查包 SKILL.md 自证「可直接拿来做 CI 门禁」，指向空目录却输出「审查范围: 0 个文件，0 行」「健康分: 100/100 — ✅ 可以合并」并 exit 0）。三轮判据迭代：①静态规则 6 条扫 29 个技能包 141 个 .py（GATE_FAIL 24/WEAK 29/CLEAN 88；G001×20、G002×8、G003×9、G004×4、G005×30、G006×33 即 positional 26/flag 3/两套都有 4）②动态探针（48 个 scripts 脚本 × 空目录/无参数各一次，44/48 正确拒绝空输入，2 个确认缺陷、4 个只打用法退 0）③契约层（读 SKILL.md 判断工具是否自称门禁）。关键读数：静态 G003 precision 1/9=11%、recall 1/2=50%，8 个误报中 5 个把 `%d 个文件` 格式串读成真实零；G004 precision 1/4=25% 且其中一个静态指对了工具说错了机制（静态称无参数成功，实测 exit 1，真洞在空目录维度）；G001 命中 20 个但动态 18/20 都正确拒绝空输入——事实与含义是两回事。动态层自身也会误报（把性能计时器当门禁），故引入契约层 reads_as_gate；三层读数并排放让矛盾显形（license_check.py 三层互斥=需人看）。工具 gate_lint.py 纯标准库 selftest 38/38、退出码三态（0 通过/2 有 high 或抓到放行/3 零输入不算通过）、probe 默认拒绝执行需 --allow-exec、台账核对行保证每个观测恰好落进一个桶（第一版曾静默吞掉 1 行）。含 12 项上线检查清单与边界声明。",
        "keywords": "门禁工具,自检工具,false green,假绿灯,零输入,空集合全称命题,exit code,退出码三态,扫描范围,健康分,linter自检,selftest,静态规则精度,precision,recall,动态探针,契约层,SKILL.md契约,CI门禁,pre-commit,判据外置,一致性核对,观测台账,CLI体检,Python标准库,Agent工程质量,AI工具可靠性",
    },
    "windows-agent-automation-pitfalls-guide": {
        "title": "Windows 上跑 AI Agent 自动化：同一个 /tmp 有两个、端口被系统留着、PYTHONPATH 会劫持 import",
        "description": "Windows 上跑 AI Agent 自动化的三类环境坑与实测数据：bash 与原生程序的 /tmp 指向不同目录（文件写了下游读不到）、端口落在 Hyper-V/WSL 保留段报 WinError 10013、PYTHONPATH 继承导致子进程 import 别人项目的模块。含 11 条规则的自检工具 win_env_doctor（29 项 selftest）、原生命令编码 GBK/UTF-8 混用的解码策略、后台进程脱离会话与安全杀进程、12 项上线检查清单。",
        "keywords": "Windows,AI Agent,自动化,/tmp,PYTHONPATH,WinError 10013,端口保留,Hyper-V,git-bash,MSYS,编码GBK,自检工具,环境变量污染,Playwright自动化",
    },
    "agent-multimodal-input-guide": {
        "title": "AI Agent 多模态输入实战指南：图片、PDF、音频的预处理管线与成本悬崖",
        "description": "2026年AI Agent多模态输入工程实战（全部数字为本机实跑）：三类模态的计费公式（视觉瓦片85+170×瓦片数／音频按秒／文本按字符，同一页合同送图3485 token vs 转文本391 token差8.9倍）、图片缩放五档实测（1.0x→0.5x省68.3% token而错误率仅0.26%→0.51%，0.35x崩到11.51%、0.25x崩到25.32%）、放大不回血（0.25x放大4倍后错误率反升到35.29%且token花回满额）、PDF两条路线（文本层get_text 0.0112s/0token/0错误 vs 渲染200dpi+OCR 2.62s/3485token，快234倍）、扫描件静默失败（空字符串不报错0.0083s，只看调用成功会拿到0字）、渲染dpi从72到300（token涨7.9倍而错误率始终0-0.26%，「提分辨率买准确率」是伪命题）、字高悬崖实测（≥10px稳定0%，≤6px崩到12-24%，7-8px抖动且诚实标注样本仅25字不足）、大图缩小vs直接渲染小字（同一等效7px，一条0%一条32%）、音频静音计费（拼60s静音token 1461→4461，墙钟2.5s→52.65s，VAD开回到2.54s）、不可复现实证（同一文件同参数连跑三次段数11/6/12、字符179/102/179、CER 113.21%/44.34%/113.21%）、VAD开三次完全一致、评测口径的三层假误差（文本层23.53%→0%；ASR严格25.64%/归一化20.75%/去数字书写形式0.00%；繁简导致45.28%而真实同音错误仅2处）、可跑工具mm_budget.py（15项selftest零依赖）与bench_multimodal.py（五个子命令复现全部表格）、12项上线检查、边界声明。",
        "keywords": "多模态输入,视觉token,图片压缩,OCR,字符错误率,CER,PDF文本层,get_text,扫描件,VAD,静音裁剪,faster-whisper,语音转写,瓦片计费,tile,渲染dpi,字高,复现性,评测口径,繁简,数字规整,AI Agent工程,预处理管线,RapidOCR,PyMuPDF",
    },
    "ai-flavor-detection-rewrite-guide": {
        "title": "AI味检测与去AI化改写实战指南：零依赖检测脚本 + 4份真实文本实测",
        "description": "2026年中文AI味检测与去AI化实战（全部分数为本机实跑原样输出）：零依赖检测脚本deai_lint.py（纯标准库·不调用模型·同一文本永远同一分数）、4个统计量（句长变异系数CV·段落长度离散度·具体数字密度·句首最高重复次数）+6类词表与句式库（空转连接词·升华口号·空洞形容·无源数据·元话语说教·直呼读者·破折号密度）与完整计分公式（扣分按次数封顶·加分项存在导致总分非单调）、4份真实文本实测（模型原生68分REWRITE·同模型加4条要求改写后90分·通讯社特稿100分·气象通报100分·含数字密度0.0→39.51/千字对比）、两条被样本否掉的规则全过程（列举≠排比：第一版2-8字顿号三连规则命中30次=该稿判0分；CV硬门槛：同一稿件三种取文方式CV漂0.038>人机差距0.018）、4条硬门槛不许互相补偿（为什么不能只卡总分）、10条改写对照表、边界声明（文字层≠行为层：同一账号后台展现3536/3540而阅读为0）、13项selftest断言、复现命令与取文代码、上线检查清单11项。",
        "keywords": "AI味检测,去AI味,AI写作痕迹,文本检测脚本,零依赖,deai_lint,词表检测,句长变异系数,变异系数CV,数字密度,列举与排比,评分卡设计,硬门槛,内容门禁,改写对照表,文字层与行为层,假成功,内容质检,自媒体写作,写作规范,selftest,统计量,中文写作工具",
    },
    "agent-rule-binding-audit-guide": {
        "title": "AI Agent规则绑定实战指南：为什么「自报成功」会掩盖零产出（附绑定审计工具）",
        "description": "2026年AI Agent验收工程实战（全部数字为本机实跑输出）：读侧计数器vs写侧计数器（规则被读到12次、产物0件=在场≠绑定）、三档证据分级（SELF自报/PROC过程/ARTF产物·为什么exit 0不算证据·零输入返回非成功状态）、四象限判定（BOUND/UNBOUND_GREEN绿灯无产物/MIRAGE状态失真/HONEST_FAIL）、可跑工具tools/bind/bind_audit.py（账本六字段·file/ledger/url三类证据核验·0字节文件不算产物·未核验URL记DECLARED不参与绑定率·退出码即门禁）、样例账本23条记录6种故障形态真实输出（绑定率0.25·静默12.2天·门禁退出码2）、对真实26个定时任务的脱敏扫描（启用17/26·产物证据0·过程证据8·仅自报18·绿灯残留在未启用任务上7个最长59.3天）、URL证据真请求核验（200→VERIFIED/404→BROKEN）与「不带UA时不存在页面也返回200空壳」的审计陷阱、19项selftest断言、五个反模式、12项落地清单、边界声明。",
        "keywords": "AI Agent验收,规则绑定,binding,自报成功,假绿灯,false green,last_status,静默失败,零产出,外部产物,判据外置,验收外置,证据分级,exit code不算证据,缺勤检测,账本对账,JSONL账本,URL核验,User-Agent空壳,门禁设计,selftest,Agent工程,自动化可靠性,cron监控",
    },
    "agent-record-replay-tape-guide": {
        "title": "AI Agent调试成本控制实战：工具调用磁带（record-replay）与行为漂移检出",
        "description": "2026年AI Agent调试工程实战（全部数字为本机实跑输出）：工具调用磁带record-replay设计——append-only JSONL七字段（seq/tool/key/args/result/ms/side_effect）、缓存键=工具名+规范化参数哈希、三种事件区分（命中/漂移TapeDrift/落空TapeMiss）、严格模式与replay+record补录模式对比、副作用短路（回放实测live_tool_calls=0/real_side_effects=0）、五种规范化用例实测（dict键序·首尾空白·全角空格U+3000·数字vs字符串·布尔vs整数）、五轮演示真实输出（录制252.68ms→回放0.06ms）、注入式回放离线复现上游500降级分支、Windows文本模式CRLF导致工具自报70字节而磁盘72字节的真实字节差异、磁带边界声明（不做验收测试/会固化上游漂移）、与monkeypatch/HTTP层录制/fixture五种方案对比、七个反模式、上线前12项检查清单。",
        "keywords": "Agent调试,record replay,磁带回放,工具调用录制,行为漂移,drift检测,回归测试,确定性调试,JSONL磁带,参数指纹,规范化canonicalization,mock副作用,注入式回放,CI断言,Agent工程,LLM成本控制",
    },
    "agent-model-routing-guide": {
        "title": "AI Agent模型路由实战指南：健康探测、错误分类与降级链",
        "description": "2026年AI Agent多模型路由实战（全部数据实测）：liveness与readiness双探测设计（端点活着≠能推理）、五类错误分类表附带真实响应体（400 invalid model ID / 403地区限制含routing_funnel归因 / 404模型下线墓碑文案 / 429 / 5xx / 超时）、HTTP 200但content为空的假成功（reasoning_tokens吃光token预算，16→64复现验证）、约150行可跑的route_probe.py降级链脚本与实测trace、先约束后价格再延迟的选路策略、OpenRouter 460个模型真实价格分布（中位$0.42/M、p90 $3.00/M、357倍价差、24个免费、175个≥1M上下文）、粘性路由与提示词缓存税（cached_tokens实测）、按usage.cost记账、七个反模式、12项上线检查清单。",
        "keywords": "模型路由,Model Routing,多模型降级,fallback chain,健康探测,health check,liveness,readiness,模型下线404,429退避,假成功,reasoning_tokens,finish_reason length,提示词缓存,prompt caching,cached_tokens,OpenRouter,LLM网关,成本记账,Agent工程",
    },
    "video-batch-editing-automation-guide": {
        "title": "AI视频批量剪辑自动化实战指南：脚本化拼装、字幕烧录与质量门",
        "description": "2026年视频批量剪辑自动化实战（Windows+ffmpeg 8.1实测）：值不值得自动化的判断表、manifest清单驱动四段流水线、两种合轨路线对比（concat demuxer -c copy vs filter_complex concat，附实测时长）、静图zoompan运镜参数、字幕三大坑（Windows路径冒号被当选项分隔符报错原文/中文字体显式指定/硬字幕vs软字幕）、配音与BGM混音比例、loudnorm响度两遍法（实测-21.58→-16.00）、setpts+atempo时长对齐、六项质量门检查脚本、断点续跑账本、剪映草稿draft_content.json结构路线、十个实测踩坑对照表、15项上线检查清单。",
        "keywords": "视频批量剪辑,ffmpeg批量处理,自动剪辑,字幕烧录,subtitles滤镜,Windows路径转义,zoompan,Ken Burns,响度标准,loudnorm LUFS,concat拼接,剪映草稿,draft_content.json,短视频自动化,图文成片,口播视频,pix_fmt yuv420p,ffprobe质量检查",
    },
    "agent-long-task-resume-guide": {
        "title": "AI Agent长任务实战指南：断点续跑、幂等与进度对账",
        "description": "2026年AI Agent长任务（批量生成/批量爬取/数据集构建/批量转码）工程实战：可恢复执行单元四要素（清单manifest/账本ledger/幂等键/恢复入口）、四档执行粒度选择表、append-only JSONL账本字段设计、幂等三写法（幂等键/读回校验/自然键去重）与tmp+原子改名防呆、配置指纹防陈旧状态、约60行可照抄的ResumableRunner执行器、令牌桶限流与并发隔离熔断、三方对账与缺勤检测、五个真实踩坑对照表、上线前15项检查清单。",
        "keywords": "AI Agent长任务,断点续跑,checkpoint,幂等,idempotency,进度账本,JSONL,任务恢复,resumable,批量任务,对账,reconciliation,闲时续跑,Agent工程,批处理流水线,状态管理",
    },
    "agent-structured-output-guide": {
        "title": "AI Agent结构化输出实战指南：JSON Schema、约束解码与校验修复",
        "description": "2026年AI Agent结构化输出工程实战：四条约束路线对比（提示词/原生json_schema/约束解码/校验层）、schema设计十条规则、七类解析失败对照表（代码块包裹/截断/类型漂移/幻觉枚举/全角标点）、机械修复与校验重试循环代码、错误回注三条纪律、假成功三防护、版本钉扎与字段级不变量回归、宁失败不猜原则、14项上线检查清单。",
        "keywords": "结构化输出,Structured Output,JSON Schema,JSON Mode,约束解码,guided decoding,GBNF grammar,function calling,Agent工程,输出校验,jsonschema,大模型输出解析,提示词工程",
    },
    "agent-tool-calling-guide": {
        "title": "AI Agent工具调用实战指南：从工具设计到权限边界",
        "description": "2026年AI Agent工具调用（Tool Calling）工程实战：按副作用给工具分域（读/算/写/通信）、工具schema与description写法对照表、渐进式工具披露三跳、六类失败分类与重试纪律、写工具幂等键、假成功的三种来源与回读产物修法、权限即注册边界三档模型、大结果指针化、并行与冲突检测、五个可观测指标、14项上线检查清单。",
        "keywords": "AI Agent工具调用,Tool Calling,Function Calling,工具schema设计,MCP工具,权限边界,幂等,重试策略,假成功,Agent工程,LLM工具,function calling最佳实践",
    },
    "agent-browser-automation-guide": {
        "title": "AI Agent浏览器自动化实战指南：从Playwright MCP到登录态持久化",
        "description": "2026年AI Agent浏览器自动化落地指南：五种驱动方式选型对比、MCP服务在Windows上的三个部署坑（stdio失效/守护进程被杀/交互提示卡死）、登录态三层降级策略与Chrome v20 Cookie加密的破解路线、SPA页面点击三件套（自定义元素坐标点击/富文本输入/文案选择器）、反检测真实边界（假成功/Cloudflare全站挑战识别）、上线检查清单。",
        "keywords": "AI Agent浏览器自动化,Playwright MCP,浏览器自动化,browser use,登录态持久化,Cookie导出,反爬,反检测,SPA自动化,Agent工具,网页自动化,CDP",
    },
    "agent-cost-optimization-guide": {
        "title": "AI Agent成本优化实战指南：把Token花在能验证的产出上",
        "description": "2026年AI Agent成本工程实战：Token成本结构拆解、三类最贵浪费（静默成功/同因重试/常驻上下文臃肿）、六个降本手法（模型分层路由/提示词缓存/上下文压缩/本地模型/max_tokens设置/状态指纹缓存）、流水线四道门控、单位产出成本度量五指标、七天成本审计清单。",
        "keywords": "AI Agent成本,Token优化,大模型成本控制,提示词缓存,模型路由,本地模型,Agent自动化,成本工程,API费用优化,LLM成本",
    },
    "rag-knowledge-base-guide": {
        "title": "RAG检索增强生成实战指南：从零搭建企业知识库问答系统",
        "description": "2026年RAG落地完整指南：文档清洗/文本切分/Embedding选型/向量数据库对比/混合检索与重排优化/Agentic RAG/评估与调优/真实踩坑清单,附四周起步路线图。",
        "keywords": "RAG,检索增强生成,知识库,向量数据库,Embedding,混合检索,Rerank,Agentic RAG,企业知识库问答,大模型应用",
    },
    "agent-skills-guide": {
        "title": "AI Agent技能化实战指南：从一条提示词到一个能卖钱的技能包",
        "description": "2026年Agent技能(Skill)工程完整指南：SKILL.md结构与渐进披露原理、为什么技能化取代大提示词、四个生产环境踩坑记录、经验转技能五步法、技能市场变现地图(虾评/Agensi/Apify/Capafy)、上架实操要点与自查清单。",
        "keywords": "AI Agent技能,SKILL.md,Agent Skills,技能市场,提示词工程,Claude Skills,技能变现,渐进披露,Agent工程,技能化",
    },
    "ai-agent-automation-guide": {
        "title": "AI Agent自动化实战指南：从踩坑到真正落地",
        "description": "2026年AI Agent自动化落地指南：MCP协议详解、自动化五步法、真实踩坑记录（HTTP 200陷阱/状态漂移/批量垃圾）、免费工具清单与实战案例。",
        "keywords": "AI Agent,自动化,MCP,Agent框架,Claude Code,工作流自动化,AI工具,爬虫自动化",
    },
    "headline-formulas": {
        "title": "头条号标题怎么写才能爆？9大标题公式拆解（附30+案例）",
        "description": "头条号爆款标题9大公式：数字反差、悬念钩子、热点借势、痛点直击、对比冲突、权威背书、情感共鸣、反常识、指令引导，附30+实战案例和自检清单。",
        "keywords": "头条号,标题公式,爆款标题,自媒体写作,头条运营,点击率",
    },
    "ai-video-guide": {
        "title": "AI视频创作入门：从Seedance到成片全流程",
        "description": "AI视频创作完整流程：ComfyUI+Ideogram 4.0生成参考图、Seedance 2.0图生视频、ffmpeg合成、TTS配音，新手常见问题解答。",
        "keywords": "AI视频,Seedance,ComfyUI,图生视频,视频创作,ffmpeg,短剧",
    },
    "agent-subprocess-stuck-triage-guide": {
        "title": "命令超时了三分类：管道背压、日志滞留、孤儿进程（19个场景实测）",
        "description": "子进程卡住的三种真身实测：没人读 stdout 时 2MB 输出只写出 4096 字节、5KB 就阻塞；90 行日志被 kill 后剩 0 字节；5 种终止方式里 4 种留下占端口的孙进程。含判据表与修复清单。",
        "keywords": "子进程,管道背压,subprocess,communicate,超时,孤儿进程,进程树,taskkill,日志丢失,Python",
    },
    "agent-text-encoding-corruption-guide": {
        "title": "同一句「中文标题」，bash 发出去是 UTF-8、cmd 发出去是 GBK、PowerShell 落盘是 UTF-16",
        "description": "2026年中文文本编码损坏实测（Windows 11 ACP=936，全部字节为本机抓到）：「中文标题」在四条 curl 路径上线上收到两种字节（MSYS2 curl 内部换成 GBK，System32 curl 保持 UTF-8 e4b8ad…e9a298）、四种写入者落盘三种字节（bash UTF-8 / cmd GBK / PowerShell 5.1 UTF-16LE+BOM）、六种读法六条原始报错（含 subprocess text=True 解码异常死在读线程→主线程只拿到 None→AttributeError、以及带 BOM 的 sh 脚本「打印错误却 exit 0」）、四种 mojibake 家族在 956 篇/41,874 行真实中文语料上的可逆性普查（UTF-8→cp1252 读者 20.4%、UTF-8→GBK 读者 15.5%、GBK→UTF-8 读者 0.0%、GBK→cp1252 读者 0.0%，因为 U+FFFD 一旦落盘不可逆）、为什么「往回解码能出中文」必然误报（正常中文往回解也是中文）以及常用字率双闸门判别（本机 1,287,794 汉字取前 800 字覆盖 91.70%）、零依赖体检工具 tools/enc/enc_doctor.py（9 条规则 ENC001-ENC009、26 项 selftest 断言、退出码 0/2/3 让「零输入」不等于「干净」）、三份真实语料校准读数（本仓库 209 文件 0 条 / 中文技能库 1200 文件 2 条 HIGH 逐字节复核为真损坏 / CPython 3.14 标准库 2368 文件 25 HIGH+16 MEDIUM 全部落在 test 目录生产代码 0 条）、六条写死的落地规则。",
        "keywords": "文本编码,GBK,CP936,UTF-8,BOM,mojibake,乱码,U+FFFD,替换字符,encoding,ACP 936,代码页,PowerShell UTF-16,cmd echo GBK,curl 中文 JSON,parse_error.101,subprocess text=True,UnicodeDecodeError,json.load BOM,utf-8-sig,shebang BOM,常用字率,编码检测,enc_doctor,selftest,Agent工程,Windows 中文,数据损坏",
    },
    "agent-pagination-completeness-guide": {
        "title": "行数正好等于 total 的那一次，其实少了 27 条：六种分页写法，六种静默丢数据",
        "description": "2026年11月分页完整性实测（Windows 11 / Python 3.11.15，底表 1000 条 / 每页 100 条，工具与轨迹全部可复算）：六种最常见翻页写法，六种丢数据方式，没一种报错——①offset 分页 + 头部插入 3 条，10 页取回 1000 行（正好等于 total）但唯一只有 973，重复 27 = 丢失 27，「拿够 total 就收工」把缺 2.7% 变成完全静默；②游标建在 created_at 这类不唯一字段上（条件 ts > last），丢失率完全取决于并列密度与页大小能否整除：每桶 1 条 0%、2 条 0.1%、3 条 1.7%、5 条 0.4%、7 条 4.4%、10 条 0.9%、20 条 1.9%、50 条 4.9%、100 条 9.9%（我第一版夹具用 10 条一桶跑出 99.1% 差点判「没问题」）；③服务端硬顶 500 条时 has_more=false，读者以为结束，实得 50%，真实样本 GitHub 搜索 API total_count=1,447,695 / Link 无 next / 实得 1000 条 = 0.069%（且 total_count 在 10 次请求里出现 1,447,694 与 1,447,695 两个值，分母自己是活的）；④中途一页返回 200+空数组+has_more=true，按空页终止的循环只剩 300/1000=30%（最惨、最易发生、报错率 0）；⑤total 是查询快照，翻页期间删 54 条 → 946/1000，而缺失到底是「被删」还是「被跳过」，只看轨迹无法区分（归因必须靠第二个独立计数）；⑥游标没推进，同一页发 6 次 = 600 行 / 唯一 100 / 重复 500，while has_more 写法直接变死循环。含证据分级实测（抽掉全集真值后，「丢 44 条」只剩两条 MEDIUM、0 条 HIGH——只有「出现重复」和「行数凑够 total 而唯一不足」两类升得到 HIGH），以及零依赖审计工具 tools/paging/page_audit.py（12 条规则 PAG001-PAG012、31 项 selftest 全通过、退出码 0 无发现 / 2 有发现 / 3 无法审计——「没输入」不等于「干净」）、六个失败场景生成器 tools/paging/lab.py（含 S0 干净对照）、真实 API 轨迹抓取器、7 份可审计轨迹样本，和七条写死的落地规矩。",
        "keywords": "分页,pagination,offset 分页,游标分页,cursor,has_more,next_cursor,total_count,数据丢失,静默失败,重复记录,唯一性,翻页一致性,时间戳并列,快照漂移,GitHub 搜索上限,1000 条上限,证据分级,page_audit,selftest,Agent 抓取,数据完整性,枚举全集,退出码 3,零输入"
    },
    "agent-env-var-semantics-guide": {
        "title": "PATH 只多了 1 个字符，所有命令一起报「内存不足」：环境变量的三种空、一次快照、四条硬边界",
        "description": "2026-12-02 本机实测（Windows 11 10.0.28000 + CPython 3.11.15，全部真实 spawn，工具 tools/envvar/env_doctor.py 可复算，selftest 14/14）：①一条 PATH 专属的天花板：逐字符二分得到 32,633 个字符能起、32,634 起不来，失败时子进程返回 3221225495 = 0xC0000017（STATUS_NO_MEMORY），stdout 与 stderr 都是空——机器空闲 20 GB 内存，报的是「内存不足」；同样 32,700 字符塞进普通变量则子进程照读 len=32700，单个变量 4,000,000 字符也能传进去，所以流传的「环境块上限 32,767」在本机没有复现，真正卡住的是 PATH 这一项。②同一堵墙三种报法：PATH=32,634 时 python.exe 给 0xC0000017、cmd.exe /c echo hi 照常打印 hi（rc=0）、where.exe 此时 0 而 PATH≈46,686 时也给 0xC0000017；加到 46,686 个字符后同一个 venv 的 python.exe 换口径为 rc=1 + 「error: uv trampoline failed to spawn Python child process / Caused by: out of memory (os error 8)」——「内存不足」出现两次，一次是状态码一次是转述，两次都和内存无关。③三种空：os.getenv 的默认值对「键在值为空串」不生效（'DFLT' vs ''）、bool('') 为 False、'KEY' in os.environ 为 True；env={} 不是「继承后去掉一项」而是子进程只看到 0 个变量；cmd 的 set X= 是删除（bat 里读到 DELETED）、git-bash 的 export X= 是空串（子进程读到 {\"v\": \"\"} 而不是 MISSING），所以清 PYTHONPATH 只能 pop 不能赋空串。④最小可用集合矩阵：只给 PATH 时 where python rc=1（缺 PATHEXT），补上 PATHEXT 才 0，而 python（绝对路径）/cmd/git 在零变量环境里全部照跑。⑤子进程的 PATH 不解析它自己：把 whoami.exe 复制成 zzprobe.exe 放进唯一 PATH 目录，OSError 2 找不到——解析发生在父进程侧，所以 env={\"PATH\": venv_bin} 不会让 \"python\" 变成 venv 的 python。⑥一次快照：父进程 spawn 后立刻改值，子进程仍打印 before，孙进程继承 spawn 时点（spawn-time），想改运行中进程的环境只能重启。⑦大小写与非法名：进程内赋值被 putenv 大写化为 T_UP、成员判断大小写不敏感、dict 里同时有 tv_path 与 TV_PATH 时两种插入顺序都得到后写的值；值里的 NUL 抛 ValueError: embedded null character（spawn 前、不是 OSError）、空键名抛 OSError errno=22/winerror=87、值里带等号合法。⑧还有一个更隐蔽的：从 Python spawn \"bash\" 拿到的是 C:\\Windows\\System32\\bash.exe（WSL），uname -s 返回 Linux，而终端里那个是 MINGW64_NT-10.0-28000。⑨工具 tools/envvar/env_doctor.py：empty/block/limit/dup/snapshot/selftest 六子命令、纯标准库零依赖、12 条判定 all 全 MATCHED 退出 0、退出码 0 相符/2 不符/3 前置不满足/5 自检失败，含 10 条上线检查清单与 8 条边界声明（读数只属本机本次、32,633/32,634 是实测不是规范值、只测 CreateProcess 路径、未测 POSIX 的 ARG_MAX、未测 cmd set 逐次追加形成的重复键、where.exe 在两级长度上的分界未做更细分解）。",
        "keywords": "环境变量,environment variables,PATH 长度上限,32,767,STATUS_NO_MEMORY,0xC0000017,3221225495,进程起不来,out of memory os error 8,uv trampoline,CreateProcess,env={},os.environ,getenv 默认值,空字符串,unset,set X=,export,Python pop,PYTHONPATH,PATHEXT,where 找不到,最小可用集合,可执行文件解析,shutil.which,绝对路径,spawn 快照,子进程继承,孙进程,大小写不敏感,putenv 大写,重复键,embedded null character,OSError 22,winerror 87,setlocal,WSL bash,MINGW64,uname -s,Agent 工程,自动化可靠性,Windows 子进程,selftest,退出码门禁,零输入不是干净输入",
    },
    "agent-shared-state-locking-guide": {
        "title": "两个进程各加 200 次，落盘只剩 196：原子写保证的是「不残缺」，共享状态要的是「不丢更新」",
        "description": "2026-12-04 本机实测（Windows 11 10.0.28000 / NTFS / CPython 3.11.15，RTX 无关，工具 tools/lockstate/shared_state_probe.py 可复算、selftest 14/14）：一个 counter.json，两个进程各读-改-写 200 次，期望 400。①七种写法的落盘读数（三轮独立取样）：朴素读改写 199/196/197（丢 201/204/203，另有 JSONDecodeError 13/14/16——open('w') 先截断，读者读到半截）；写临时文件+os.replace 195/194/196（丢 205/206/204，另有 PermissionError 201/202/198 即 198/197/195 次 winerror=32 共享冲突 + 3/2/2 次 winerror=5 + 零星 CRT 层 errno=13）——原子写把「读到残缺」换成「替换被拒」，丢得不比朴素写法少；msvcrt.locking 400/400/400；O_CREAT|O_EXCL 锁文件 400/400/400；SQLite BEGIN IMMEDIATE 400/400/400；append 模式追加 373/369/378 行（丢 27/31/22）；os.O_APPEND 追加 372/363/361 行（丢 28/37/39），两种追加都是 torn=0 dup=0——没有坏行也没有重行，就是凭空少几十行（定位到末尾与写入不是同一个原子操作）。②耗时代价：naive 0.78-0.81s、replace 1.44-1.47s、xlock 1.67s、flock 1.86s、sqlite 3.01-3.05s，锁买的是 expected==final。③写者数扩展（每个 150 次、临界区 2ms）：naive 1/2/4 个写者落盘 150/151/159（丢 0/149/441，比例 49.7%/73.5%），flock 与 sqlite 全对；去掉人为延迟（每个 500 次）：naive 2 写者 513/1000（丢 487=48.7%）、4 写者 606/2000（丢 1394=69.7%），flock 全对——「加了 sleep 才复现」是自我欺骗。④崩溃语义（杀掉持锁者，2 次重复）：flock 锁文件留在盘上（2/2）但下一个写者 0.000s 拿到锁（2/2）；xlock 锁文件留下 2/2 且下一个写者 6.003s/6.001s 超时拿不到（2/2）——「文件在」不等于「锁还在」。⑤Windows 特有点：锁文件处于 delete-pending 时 CREATE_NEW 返回 ERROR_ACCESS_DENIED（PermissionError errno=13）而不是 ERROR_FILE_EXISTS，把它当致命错误 8 轮里 4 轮落盘 399/396/399/399（3200 次丢 7 次=0.22%），同一个分支改成「忙、继续自旋」后 8/8 轮精确 400 零报错。⑥判活的坑：OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) 在测试进程自己还攥着句柄时对已退出进程返回句柄、GetLastError=0（判成活着，0.003ms），CloseHandle 之后才返回 NULL + winerror=87（0.003ms）；tasklist /FI 在「没查到」时退出码仍是 0、输出中文提示「没有运行的任务匹配指定标准。」，耗时 50.4-61.5ms（5 次）。⑦自纠一段：先怀疑 O_EXCL 不原子，专门做了双进程 268 次进入事件的时间戳交叠检测，跨进程交叠 0 次；真正的差额来自我自己的记账代码——把 traceback 列表塞进「异常类型→次数」字典导致 sum(int+list) 抛 TypeError，worker 在 return 处崩溃被主进程读成 done=0/errors=1。⑧验收断言与 12 条上线清单、7 场景选型表（单进程多线程/多进程同机/长临界区/只读快照/跨机器/追加日志/需审计），工具六子命令 race/crash/all/selftest 与退出码 0/2/3/5，样本文件 7 个（三轮七种写法、写者数扩展、崩溃接管、互斥交叠、判活耗时）。⑨边界声明 8 条：只测本机本文件系统、进程级并发非线程/非分布式、2ms 临界区是人造的、msvcrt 只测 Windows 未测 fcntl、SQLite 未测 WAL 与共享盘、时钟刻度 0.5ms/100ns、A/B 各 8 轮只够说差异稳定复现、只量化丢更新不谈一致性级别。",
        "keywords": '共享状态,并发写文件,丢更新,lost update,竞态条件,read-modify-write,原子写,os.replace,MoveFileEx,ERROR_SHARING_VIOLATION,winerror 32,winerror 5,PermissionError 13,JSONDecodeError,半截文件,文件锁,msvcrt.locking,fcntl.flock,锁文件,O_CREAT O_EXCL,CREATE_NEW,delete-pending,ERROR_FILE_EXISTS,锁超时,死锁,崩溃恢复,持锁进程被杀,pid 判活,OpenProcess,GetLastError 87,tasklist 退出码 0,SQLite BEGIN IMMEDIATE,busy_timeout,WAL,O_APPEND,追加日志丢行,日志原子性,多进程 CLI,Agent 状态文件,计数器,幂等,事件表,队列单写者,验收断言,expected==final,selftest,退出码门禁,Windows 并发,自动化可靠性',
    },
    "agent-large-file-memory-budget-guide": {
        "title": "120 MB 的日志要 515 MB 才读得动：九种读法九个峰值，限额 300 MB 时它报的是 TypeError",
        "description": "2026-12-07 本机实测（Windows 11 10.0.28000 / CPython 3.11.15 / 64 位 / 32 GB 内存，工具 tools/mem/bigfile_probe.py 可复算、selftest 15/15）：同一份 120.01 MiB 日志（1,406,000 行、平均 89.5 B/行、70.3 字符/行、含中文），九种读法的峰值工作集（基线 17.8 MB）——①逐行迭代 18.0 MB（0.15×，0.26 s）②二进制分块 read(1MB).count(b'\\n') 19.8 MB（0.17×，0.08 s，最快且不解码）③mmap 分块扫描 138.9 MB（1.16×，0.11 s）④readlines 327.2 MB（2.73×）⑤read_bytes().decode() 327.6 MB（2.73×）⑥read_text 514.9 MB（4.29×）⑦read().splitlines() 518.5 MB（4.32×）⑧subprocess capture_output 234.0 MB（1.95×），加 text=True 515.1 MB（4.29×）⑨json.load 读 120 MiB JSON（352,921 条）509.2 MB（4.24×），而同等内容 JSONL 逐行 json.loads 只用 17.8 MB（0.15×）。两点定斜率（30.04 MiB → 120.01 MiB，每多 1 MB 文件多占多少）：流式 ≈ 0、mmap 1.00、capture_output(bytes) 1.73、readlines/read_bytes 2.56、read_text/capture_text 4.14，即整读是线性放大而不是常数。4.14 可逐项验算：日志 0.785 字符/字节，中文使紧凑表示为 2 B/字符（sys.getsizeof = 51+2n）→ 解码整串 1.57，加原始 bytes 1.0 = 2.57（read_bytes 实测 2.56 吻合），read_text 走 TextIOWrapper 再持一份分块串 +1.57；readlines 按行记账（51 B 头 + 2 B/字符 + 8 B 列表指针 + 1.125 扩容），因此行越短越亏——同为 30 MB 纯 ASCII 夹具，20 B/行 157.6 MB（5.25×）而 200 B/行 60.1 MB（1.97×），翻 2.7 倍，同时 read_text 纹丝不动（2.61/2.60×）。真实限额实测（Windows Job Object 私有提交上限，不是 ulimit）：300 MB 限额下 read_text/splitlines/readlines 全部 rc=1 MemoryError（0.13/0.12/0.49 s），但 capture_text 报的是 TypeError: object of type 'NoneType' has no len()——MemoryError 死在 subprocess 的 _readerthread 解码里，主线程拿到 stdout=None，按 MemoryError 过滤日志永远抓不到；128 MB 限额下 capture_bytes 更糟，它不报错而是把管道读端卡死、子进程写阻塞，直到 300.01 s 被我超时杀掉（OOM 表现为挂死）；mmap 在 128 MB 限额下峰值 146.0 MB 仍 rc=0，因为 Job Object 限的是私有提交量、文件映射页不计入——峰值工作集不能反推会不会被容器杀；同限额下逐行迭代 19.24 MB、分块 21.19 MB 照常跑完。流式改写实测：筛 351,500 条 ERROR、留 5 条样本，峰值 16.6 MB、0.296 s（同任务 read_text 515 MB、0.29 s——时间一样、内存 31 倍）。含预算公式（峰值 ≈ 18 MB + k×文件大小，k = 0/1.0/1.7/2.6/4.1）与容器反查表（512 MB→整读上限 120 MB、1 GB→255 MB、8 GB→2.0 GB）、五条可直接抄的流式模板（二进制分块 count、逐行早退、JSONL 或 raw_decode、子进程输出落文件、入口 getsize 闸门）、10 条上线清单、9 条边界声明（重复 6 次 read_text 成 515.3–515.4 与 540.4–540.6 两簇、倍率是「文件形态×读法」的属性而非读法自身属性、未测 pandas/32 位/ijson）、工具四子命令 bench/one/memcap/selftest 与退出码 0 正常/2 前置不满足/3 自检失败，以及一次自纠：第一版自检在同一进程里连测六种读法，CPython arena 不把内存还给系统导致后测的读法继承水位，得到「流式也随文件变大（19.9→37.8 MB）」的假结论，改成每种读法独立子进程后假象消失。",
        "keywords": "大文件读取,内存峰值,峰值工作集,WorkingSet,GetProcessMemoryInfo,MemoryError,read_text,readlines,splitlines,read_bytes,json.load,capture_output,text=True,流式读取,分块读,二进制 count,mmap,JSONL,raw_decode,Job Object,进程内存限额,容器 OOM,cgroup,私有提交量,TypeError NoneType has no len,读线程,_readerthread,管道死锁,超时,字符宽度,UCS-2,str 头开销,列表扩容,行长度 短行 长行,预算公式,线性斜率,agent 工程,自动化可靠性,selftest,退出码,零输入不是干净输入"
    },
    "agent-unicode-string-measurement-guide": {
        "title": "同一句「已完成✅」，len 说 4、字节说 12、显示列说 8：Agent 字符串处理要先写死用哪把尺",
        "description": "2026-12-16 本机实测（Windows 11 10.0.28000 + CPython 3.11.15，纯标准库，工具 tools/unistr/uni_probe.py selftest 29/29）：①同一个字符串五个长度：已完成✅ len=4 / UTF-8 字节 12 / 显示列 8；👨‍👩‍👧‍👦 len=7、字节=25、UTF-16=11、字素=1、显示列=8；NFD cafe\\u0301 len=5 而肉眼 4 字；𠮷 len=1 但 UTF-16 单位=2（JS/bcrypt/MySQL 那条链按 2 数）。②截断按字节：'订单已完成✅，共3件商品' UTF-8 34 字节取前 8 直接 UnicodeDecodeError(pos 6)，errors='ignore' 只剩 '订单'；按码点切 ZWJ 家庭 emoji 得到 '👨\\u200d👩\\u200d' 半截序列（列 4 字素 1）；NFD 切前 4 码点 'café'→'cafe' 重音消失；'a\\u00a0b'.split() 得 ['a','b']（NBSP 也当空白）而 split(' ') 得一条。③相等：NFC≠NFD（len 4 vs 5），normalize('NFC') 后相等，dict 用 NFC 做键拿 NFD 查得 None；全角 ＡＢＣ１２３≠ABC123 而 NFKC 后相等；int('１２３')=123、'²'.isdigit() True 但 isdecimal() False 且 int('²') 抛 ValueError、'٣'.isdecimal() True 且 int('٣')=3；'admin\\u200b'≠'admin' len=6；\\u202e RTL override。④大小写：ß.upper()='SS'（len 1→2）、ﬁ→FI、İ.lower() 长度 2、straße.upper() 长度 6→7；'STRASSE'.lower()=='straße'.lower() 为 False 而 casefold() 相等。⑤排序默认码点序：sorted 得 ['10','2','B','Z','a','e','é','中','阿','😀']，大写全在小写前，'中'(20013) < 'é'(233) 为 False，数字串 ['10','2','1'] 排成 ['1','10','2']，img10 在 img2 前。⑥正则：\\w+ 把 '你好 world_1 混合abc' 切成 ['你好','world_1','混合abc']、\\d+ 匹配全角 '１２3'、[0-9]+ 只取 '3'、. 对 '中文' 给两个匹配、\\b\\w+\\b 得 ['中文abc','你好']（中文之间无词边界）、^.+$ 对 'a\\n' 为 True 而 'a\\nb' False（用 \\Z/fullmatch）。⑦列宽：ljust(10) 拼中文表格必歪（订单号 len=3 占 6 列、已完成✅ len=4 占 8 列、e\\u0301 len=2 占 1 列），给按 east_asian_width 补列的写法。⑧JSON：同对象 ensure_ascii=True 124 字符/124 字节 vs False 49 字符/79 字节；非 BMP 转义 \\ud83d\\ude00 往返相等。⑨十条落地规矩（入口 NFC、长度校验写明哪把尺、截断不按字节、别切 ZWJ、casefold、显式 key、正则写 [0-9]、isdecimal+int、清隐形字符且 strip() 删不掉 \\u200b/\\u2060/\\ufeff/\\u202e、列宽对齐+ensure_ascii=False）与五条边界（字素是近似算法、列宽终端相关、未测 ICU locale 排序、未穷举局部化大小写、JS/数据库那几列按规范推算）。",
        "keywords": "Unicode,字符串长度,UTF-8 字节,UTF-16 代理对,码点,字素,grapheme,emoji,ZWJ,组合符,NFC,NFD,NFKC,normalize,unicodedata,截断,truncate,UnicodeDecodeError,显示列宽,east_asian_width,wcwidth,ljust 表格对齐,casefold,大小写,ß,İ,排序,码点序,locale,拼音排序,正则,\\w,\\d,词边界,全角数字,isdigit,isdecimal,零宽空格,隐形字符,RTL override,ensure_ascii,json,agent 工程,字符串处理,Python,selftest",
    },

}

def main():
    for slug, meta in META.items():
        md_path = os.path.join(ARTICLES_DIR, slug + ".md")
        if not os.path.exists(md_path):
            print(f"SKIP {slug}: md not found")
            continue
        with open(md_path, encoding="utf-8") as f:
            md_text = f.read()
        # Strip the final CTA line already duplicated by template footer? Keep body as-is.
        body_html = markdown.markdown(md_text, extensions=["tables", "fenced_code", "nl2br"])
        html = PAGE_TEMPLATE.format(
            title=meta["title"],
            description=meta["description"],
            keywords=meta["keywords"],
            slug=slug,
            content=body_html,
        )
        out_path = os.path.join(ARTICLES_DIR, slug + ".html")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"OK {slug}.html ({len(html)} bytes)")

if __name__ == "__main__":
    main()
