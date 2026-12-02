# PATH 只多了 1 个字符，所有命令一起报「内存不足」：环境变量的三种空、一次快照、四条硬边界

一台 32 GB 内存的机器，空闲 20 GB。

但从某一刻起，Python 起不来，`where` 起不来，`git` 起不来。它们返回 `3221225495`，也就是 `0xC0000017`——`STATUS_NO_MEMORY`。**内存不足。**

真实原因是 `PATH` 的长度到了 32,634 个字符。

环境变量平时被当成「一组键值对」，实际上它是四件东西叠在一起：一次**快照**、三种**空**、一组**解析规则**、一条**硬边界**。下面每个读数都是 2026-12-02 在本机（Windows 11 10.0.28000 / CPython 3.11.15 / 64 位）真实 spawn 出来的，工具 `tools/envvar/env_doctor.py` 可重跑复算，`selftest` 14/14。

## 一、三种空：不存在、空串、空块

同一行代码，三种「没有」，三种行为：

```python
os.getenv("TV_MISSING", "DFLT")   # 'DFLT'   —— 键不存在
os.getenv("TV_EMPTY",  "DFLT")    # ''       —— 键在，值是空串；默认值不生效
bool(os.getenv("TV_EMPTY"))       # False    —— 但它是「有值」的
"TV_EMPTY" in os.environ          # True
```

所以 `if os.getenv("API_KEY"):` 和 `if "API_KEY" in os.environ:` 量的是两件事。前者问「有值吗」，后者问「设过吗」。**判「配了没」必须用后者**——空串是一个合法的、会把默认值顶掉的配置。

再往前一步，`env={}` 不是「继承之后去掉一项」，是「这个世界的键只有这些」：

```
inherit      child 看到 179 个变量, PATH 在, SystemRoot 在
env={}       child 看到   0 个变量, PATH 不在, SystemRoot 不在
```

而这 0 个变量的子进程**照样能跑**：

| 子进程 | 继承 | `env={}` | 只给 `PATH` | `PATH`+`PATHEXT` |
|---|---|---|---|---|
| `python.exe -c "print(1)"`（绝对路径） | 0 | 0 | 0 | 0 |
| `cmd /c echo hi` | 0 | 0 | 0 | 0 |
| `git --version` | 0 | 0 | 0 | 0 |
| `where python` | 0 | **1** | **1** | 0 |

`git` 在零变量环境里能起、`where` 不能，差别不在 PATH，在 **PATHEXT**：`where` 自己要去猜扩展名，猜的规则来自它拿到的环境。少一个 `PATHEXT` 的后果不是「找不到 git」，是「找得到 git，但用 `where` 查什么都没有」——一句看起来像「这机器没装」的错误。

至于「怎么把一项删掉」，两个壳给的是相反的答案：

```
cmd:      set TV_Z=preset   →   set TV_Z=   →   TV_Z 不存在（errorlevel 1）
git-bash: export TV_E=      →   子进程读到 {"v": ""}        ← 空串，键还在
git-bash: unset TV_E        →   子进程读到 {"v": "<MISSING>"}
```

这就是为什么「清掉 PYTHONPATH」这件事会被写成 `os.environ.pop("PYTHONPATH")`，而不是 `os.environ["PYTHONPATH"] = ""`。后者在 Windows 上留着的是一个空串变量，`PATH`-类的变量被清成空串还能撑，而任何一个「存在即生效」的开关被清成空串，读数就和「设成了某个值」一样。

## 二、一次快照：改不了一个已经在跑的进程

```python
p = Popen([PY, "-c", "time.sleep(0.6); print(os.environ['TV_SNAP'])"],
          env={**os.environ, "TV_SNAP": "before"})
os.environ["TV_SNAP"] = "after"      # 父进程立刻改
p.communicate()                      # 子进程打印：before
```

子进程打印 `before`。孙进程也一样：给 child 传 `TV_G=spawn-time`，child 再 spawn 孙，孙读到 `spawn-time`。

三条推论，都是 Agent 里反复踩的：

1. **「我 export 了它却看不见」**——它对一个已经启动的子进程本来就不生效；只对之后 spawn 的生效。
2. **「它读到的还是旧值」**——不是缓存问题，是它的环境块在 spawn 那一刻就被拷走了。
3. **想改运行中进程的环境，只有重启它一条路。** 没有「热更新环境变量」这回事。

## 三、32,633 / 32,634：一条 PATH 专属的天花板

逐字符二分，同一个子进程、同一个脚本，只改 `PATH` 的长度：

```
len=32618  rc=0
len=32627  rc=0
len=32632  rc=0
len=32634  rc=3221225495   ← 0xC0000017 STATUS_NO_MEMORY
len=32633  rc=0
len=32634  rc=3221225495
```

边界是 **32,633 能起，32,634 起不来**，一位不差。

而这条边界**只对 PATH 存在**。同一台机器，把 32,700 个字符塞进一个普通变量：

```
TV_BIG = "x" * 32700   → 子进程读到 len=32700，rc=0
PATH   = "x" * 32700   → rc=3221225495，stdout 空
```

顺手把流传最广的那句话也测了：Windows 文档里「环境块最大 32,767 个字符」在本机**没有**复现——单个变量塞 4,000,000 字符，子进程照样读到 `4000000`。真正卡住的不是「块」，是 PATH 这一项。

### 同一堵墙，三种报法

| 可执行文件 | PATH=32,634 | 报什么 |
|---|---|---|
| `python.exe`（venv 里的 uv trampoline） | `0xC0000017` / 3221225495 | 什么都没有，连 stderr 都是空的 |
| `cmd.exe /c echo hi` | **0**，正常打印 `hi` | 完全无感 |
| `where.exe python` | 0（本级）；PATH≈46,686 时 `0xC0000017` | 视长度而定 |

PATH 再加到 46,686 个字符，同一个 venv 的 `python.exe` 换了一种报法：

```
rc=1
error: uv trampoline failed to spawn Python child process
  Caused by: out of memory (os error 8)
```

**「内存不足」这四个字在这里出现了两次，一次是系统状态码，一次是 trampoline 的转述，两次都和内存无关。** 这就是为什么「报错信息」不能当判据：同一堵墙，按启动的是哪个 exe、PATH 长多少，你能收到「空 stderr + 状态码」「out of memory (os error 8)」「一切正常」三种读数。

对 Agent 的意义很具体：`nvm`、`conda activate`、`pipx ensurepath`、`~/.local/bin`、以及每个往 PATH 里 append 一次的安装脚本，都在加长这一行。它不会报错，只会某一天让**全部**命令同时失效——包括你用来查问题的那个 `python`。

## 四、可执行文件是谁找到的：不是子进程的 PATH

一个很容易写错的假设：`env={"PATH": venv_bin}` 就能让 `"python"` 变成 venv 里的那个 python。

实测：把 `whoami.exe` 复制成 `zzprobe.exe` 放进临时目录，唯一的 PATH 指向它：

```
env={"PATH": tmp}          → OSError 2  (系统找不到指定的文件)
env={"PATH": <原 PATH>}    → OSError 2
```

子进程自己拿到的那份 PATH **不参与「它自己怎么被找到」**。解析发生在**父进程侧**，用的是父进程的搜索路径。所以：

- 想让 `"python"` 是 venv 的 python，唯一可靠写法是**绝对路径**，或者改父进程自己的 PATH（且要重新 spawn 才生效）。
- `shutil.which("git")` 在父进程里查，查到的就是子进程会用的那个。

## 五、大小写、重复键、非法名

Windows 的键名大小写不敏感，但这件事有三个不同的观测面，别混着说：

| 操作 | 读数 |
|---|---|
| 进程内赋值 `os.environ["t_up"]="1"` | 键名被写成 `T_UP`（putenv 大写化） |
| `"t_up" in os.environ` | `True`（成员判断大小写不敏感） |
| 子进程收到块里的 `t_up` | child 里看到 `T_UP` |
| dict 里同时有 `tv_path` 和 `TV_PATH` | 两种插入顺序都得到**后写的那个值**（`second`） |

后两条要分开记：**「大小写不敏感」不等于「不会出现两个键」**。你在 dict 里放两个只在大小写上不同的键，这个块是能建起来的，胜出者是最后写入的；等你换到 Linux 上跑同一个脚本，它们就是两个独立变量，两边都生效。

非法输入的两个失败点也不一样：

```
值里带 NUL：        TV_NUL="a\x00b"     → ValueError: embedded null character  （spawn 前就抛）
键名是空串：        {"": "empty-name"}  → OSError errno=22 winerror=87（参数错误）
值里带等号：        TV_EQ="a=b"         → 合法，子进程读到 'a=b'
```

注意第一行和第二行的异常类型不同：一个是 Python 层的 `ValueError`，一个是系统层的 `OSError`。只捕 `OSError` 的重试逻辑会漏掉第一种。

## 六、还有一个更隐蔽的：你 spawn 的 `bash` 是哪个 bash

在本机上从 Python 里 spawn `"bash"`：

```
subprocess.run(["bash","-c","uname -s"]) → stdout: Linux
```

`Linux`。因为 PATH 里 `C:\Windows\System32\bash.exe`（WSL）排在前面；而你的终端其实是 `C:\Program Files\Git\bin\bash.exe`，`uname -s` 是 `MINGW64_NT-10.0-28000`。

同一个名字，两个世界：命令在 WSL 里跑，路径是 Linux 的，`python` 可能根本不存在，退出码 127。**「我以为是同一个 shell」这件事，只有把 `uname -s` 打出来才能证伪。** 同理，任何「壳相关」的行为（`set X=` 删不删、路径怎么转换、`pipefail` 有没有）都要先确认壳是谁，再谈结论。

## 七、工具：`tools/envvar/env_doctor.py`

五个子命令，各量一件事，纯标准库零依赖：

```bash
python tools/envvar/env_doctor.py empty      # 三种空 + getenv 默认值 + cmd/git-bash 删除语义
python tools/envvar/env_doctor.py block      # 最小可用集合矩阵 + 子进程 PATH 不解析自身
python tools/envvar/env_doctor.py limit      # PATH 天花板二分（本机 32,633/32,634）
python tools/envvar/env_doctor.py dup        # 重复键 / 大小写 / 非法名
python tools/envvar/env_doctor.py snapshot   # 一次快照 + 孙进程
python tools/envvar/env_doctor.py selftest   # 14 项断言
```

本机 `all` 的真实输出（12 条判定全部 MATCHED，退出码 0）：

```
[OK  ] getenv_default_empty_is_not_default   {"unset":"DFLT","empty":"","empty_bool":false}
[OK  ] empty_block_child_sees_nothing        {"n":0,"path":"<MISSING>","pathext":false}
[OK  ] pathext_is_load_bearing               {"where_with_PATH_only":1,"where_with_PATHEXT":0}
[OK  ] cmd_set_equals_deletes                {"stdout":"DELETED | TV_KEEP=v"}
[OK  ] bash_export_is_empty_not_delete       {"export":"{\"v\": \"\"}","unset":"{\"v\": \"<MISSING>\"}"}
[OK  ] child_PATH_does_not_resolve_own_exe   {"verdict":"child PATH ignored for exe resolution"}
[OK  ] path_has_a_ceiling                    {"ok_at":32633,"fails_at":32634,"hex":"0xC0000017"}
[OK  ] same_wall_different_messages          {"python":0xC0000017,"cmd_exe":0,"where_exe":0}
[OK  ] limit_is_specific_to_PATH             {"TV_BIG 32700":"rc=0","PATH 32700":"rc!=0"}
[OK  ] duplicate_key_last_wins               {"both orders":"second"}
[OK  ] value_with_equals_ok                  {"child":"'a=b'"}
[OK  ] spawn_time_copy                       {"child":"before"}
[OK  ] grandchild_inherits_snapshot          {"grandchild":"spawn-time"}
```

退出码：`0` 与声明相符 / `2` 有判定不符 / `3` 前置条件不满足 / `5` 自检失败。**「没测到」不会返回 0**——边界声明里的每一条，都是这个工具本轮没测的东西。

## 八、上线检查清单

1. 判「配了没」用 `"KEY" in os.environ`，不要用 truthiness；空串是合法配置。
2. 清环境用 `pop` 或构造新 dict 过滤，不要 `= ""`；两个壳的语义相反。
3. 传环境给子进程用 `{**os.environ, ...}`；`env={}` 只在真要隔离时才用，且要接受「0 个变量」。
4. 找可执行文件用**绝对路径**；子进程的 PATH 不帮它自己被找到。
5. 需要 `where`/子命令解析时给 `PATH` + `PATHEXT`（本机 `SystemRoot` 不是必需，但换机器要重测）。
6. 给 `PATH` 加长度断言：`len(os.environ["PATH"]) > 30000` 就该报警——这条在越线之前是唯一能提前发现的地方。
7. 壳相关行为先打 `uname -s`：从 Agent 里 spawn 的 `bash` 可能是 WSL，不是 git-bash。
8. 退出码按 32 位无符号记录：`3221225495 == 0xC0000017`，「内存不足」可能一个字都不关内存。
9. 环境是快照：改了就重启子进程，没有热更新。
10. 判据落在**子进程实际读到的值**上，不是「我设过」。测环境就是测「对面读到了什么」。

## 九、边界声明（这次没测的）

- 读数只属本机本次：Windows 11 10.0.28000 / CPython 3.11.15 / 64 位。换机器、换位数、换 Windows 版本都要重测。
- `32,633 / 32,634` 是**本机读出来的边界**，不是规范值。文档写的是环境块 32,767，本机在块这一层没复现出上限（单个变量 4,000,000 字符仍可传），所以我不拿规范值解释实测值。
- 只测了 `CreateProcess` 这条路径。cmd 的 `setlocal` 环境块策略、Windows 服务的环境块、Windows Terminal 的继承链都没测。
- 没测 POSIX 侧：Linux 上没有这条 PATH 天花板，但 `ARG_MAX`、环境总量、`execve` 的 E2BIG 是另一组边界，读数不能搬过去。
- dup 的「后写的赢」只测了同一进程构造的 dict 传给 `CreateProcess`；由 cmd `set` 逐次追加形成的重复键没测。
- snapshot 只测了 spawn 时点；job object、environment block 复用、`os.execv` 家族的边界没测。
- `same_wall_different_messages` 里的 `where.exe` 在 32,634 这一格是 0、在 46,686 那一格是 `0xC0000017`，两格都记了，但**为什么分界在这里没查**——它依赖加载器当时要解析哪些 DLL，我没有做更细的分解。
- `pathext_is_load_bearing` 的结论只对 `where.exe` 成立；其它需要猜扩展名的工具是否同样依赖，没逐个测。

一行总结：**环境变量的每一个值都有三种「空」、一个快照时点、一套只有父进程能用的解析规则，和一条只对 `PATH` 生效的 32,633 字符天花板。** 报错信息里写着「内存不足」的那一次，通常一个字都不关内存。
