# bigfile_probe — 大文件读取的内存峰值探针

零依赖（只用标准库），量的是「同一个字节，你打算付几份钱」。

## 为什么要它

`Path.read_text()` / `readlines()` / `json.load()` / `subprocess.run(capture_output=True)`
都把整份输入先搬进内存。文件一大（日志、API 全量响应、命令输出），峰值往往是文件大小的
2–4 倍，而**整读并不比流式快**——它只是更吃内存。

本工具把九种读法各自放在**独立子进程**里量一次峰值工作集，给出倍率与耗时。

> 为什么必须独立进程：CPython 把释放的对象留在自己的 arena 里不还给操作系统，
> 同一进程里连续测多种读法时，后测的会继承前测的水位。第一版自检就是这么错的——
> 得到「流式读法也随文件变大（19.9 → 37.8 MB）」的假结论。

## 用法

```bash
python bigfile_probe.py gen    --out C:/tmp/big.log --mb 120        # 生成夹具（89.5 B/行、含中文）
python bigfile_probe.py gen    --out C:/tmp/big.json --mb 120 --json  # 或 JSON 大数组
python bigfile_probe.py gen    --out C:/tmp/big.jsonl --mb 120 --jsonl
python bigfile_probe.py bench  --file C:/tmp/big.log --json-out C:/tmp/bench.json
python bigfile_probe.py one    --file C:/tmp/big.log --mode read_text
python bigfile_probe.py memcap --file C:/tmp/big.log --limit-mb 300 --modes read_text,iterate
python bigfile_probe.py selftest
```

读法（`--mode`）：`iterate` `chunk_count` `mmap_scan` `readlines` `read_bytes`
`read_text` `splitlines` `capture_bytes` `capture_text` `json_load` `jsonl_stream`。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 正常 |
| 2 | 前置不满足（文件不存在、读法名不认识） |
| 3 | 自检失败 |

「没有输入」和「输入干净」必须能分开：对不存在的文件 `bench` 返回 2，不是打印空表然后退 0。

## 本机参考读数（2026-12-07，Windows 11 / CPython 3.11.15 / 32 GB）

120.01 MiB 日志（1,406,000 行，含中文），基线 17.8 MB：

| 读法 | 峰值 | 倍率 | 耗时 |
|---|---|---|---|
| 逐行迭代 | 18.0 MB | 0.15× | 0.26 s |
| 分块 count | 19.8 MB | 0.17× | 0.08 s |
| mmap 扫描 | 138.9 MB | 1.16× | 0.11 s |
| readlines | 327.2 MB | 2.73× | 0.34 s |
| read_bytes().decode() | 327.6 MB | 2.73× | 0.10 s |
| read_text | 514.9 MB | 4.29× | 0.29 s |
| read().splitlines() | 518.5 MB | 4.32× | 0.29 s |
| capture_output | 234.0 MB | 1.95× | 0.22 s |
| capture_output + text | 515.1 MB | 4.29× | 0.38 s |
| json.load（120 MiB JSON） | 509.2 MB | 4.24× | 1.08 s |
| JSONL 逐行 loads | 17.8 MB | 0.15× | 0.77 s |

预算公式：`峰值 ≈ 18 MB + k × 文件大小`，`k` = 0（流式）/ 1.0（mmap）/ 1.7（capture bytes）/ 2.6（readlines）/ 4.1（read_text、capture text）。

## memcap 的两个坑

- **报错不一定是 `MemoryError`**：`capture_text` 超限额时 `MemoryError` 死在 `subprocess._readerthread` 里，主线程拿到 `stdout=None`，报的是 `TypeError: object of type 'NoneType' has no len()`；`capture_bytes` 更糟，读线程死后没人取管道，父子一起阻塞，表现为**挂死**而不是报错。
- **峰值工作集不能反推会不会被容器杀**：Job Object 限的是私有提交量，`mmap` 的映射页不计入（实测 128 MB 限额下峰值 146 MB 仍 rc=0）。
