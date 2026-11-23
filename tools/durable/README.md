# durable_write.py —— 「文件已保存」到底保存到哪一层？

配套文章：[Agent 回了一句「已保存」，进程被杀后文件里是 0 字节](https://felixwang007.github.io/awesome-content-tools/articles/agent-durable-write-semantics-guide.html)

把一次写盘拆成四层，并逐层测量真实故障：

| 层 | 代码 | 进程被杀 | 并发读者 |
|---|---|---|---|
| L0 buffered | `f.write(data)` | 全丢 / 丢尾巴 | 看到空文件 |
| L1 flushed | `f.flush()` | 保住已推给内核的 | 看到半份 |
| L2 fsynced | `os.fsync(f.fileno())` | 保住 | 看到半份 |
| L3 atomic | `os.replace(tmp, path)` | 保住旧全文 | 看不到半份 |

## 用法

```bash
python durable_write.py selftest          # 15 条断言，<15 秒，不需要网络
python durable_write.py probe --runs 20 --crash-runs 8 --polls 4000
python durable_write.py bench --iters 400 --size 4096
```

`probe` 会：①让子进程在写完后硬退出，量文件剩多少；②在写到一半时 `kill` 20 轮，数「旧全文 / 新全文 / 残缺」；③在写的同时用另一个循环读，数读者拿到多少次中间态；④量「读者持句柄时 `os.replace` 能不能成功」；⑤校准 `spawn` 到首个字节的延迟（用来解释②里那部分「旧内容」到底是不是安全）。

`bench` 量四种写法的 p50/mean/p95 与相对倍数。

退出码：`0` 通过 / `2` 观察到缺陷 / `3` 零输入或参数非法（≠ 干净）/ `5` 自检失败。

## 推荐写法

```python
import os

def save_atomic(path: str, data: bytes) -> None:
    tmp = "%s.tmp.%d" % (path, os.getpid())   # 同目录、唯一名
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())                  # 必须在 replace 之前
    os.replace(tmp, path)                     # 同一文件系统内才有原子性
```

Windows 上还要包一层 `PermissionError` 退避重试（读者持句柄会挡住 `os.replace`，本机实测 10/10 被拒），并定期清理被杀留下的 `.tmp.*` 残骸。

## 不做什么

- **不验证 `fsync` 的落盘语义**：本工具只能让进程死（`TerminateProcess`/`SIGKILL`），不能让机器死。断电真相得靠可注入故障的块设备。
- **不做静态扫描**：`audit` 这类「看见 `open(...,'w')` 就报」的规则在真实代码里精确率极低，宁可先给出可复算的运行时读数。
- **不测 SMB/NFS**：网络文件系统上的 `replace` 语义不同，未覆盖。
