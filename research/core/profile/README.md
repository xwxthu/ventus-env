# 单线程束 GVM 开销与退休前缀复核

本实验在同一版无缓存 Ventus RTL 上估算程序运行、在线检查和统计的成本。每个试次只运行一个内核实例、一个 32 线程的线程束。实验适合回答短程序的逐项开销和退休完整性问题。它未覆盖多线程束竞争、缓存行为、大型 OpenCL 程序或峰值显存需求。

## 实验对象与控制条件

[work.S](work.S) 经过一次按 lane 的向量读、固定轮数的向量算术和标量循环分支，再向另一段地址写回。每个元素执行 `t = (x + lane + 1) mod 2^32`、`x = t xor (t >> 7)`。输入包含全零、全一、有符号上下边界和由固定种子生成的 28 个字。Python 用整数直接计算 32 个输出，按字节核对输入未被改变。种子还控制 Verilator 和执行顺序。同一轮数只编译一次内核 ELF 和主机启动器，各试次共享这两个文件。编译及结果解析均不计入计时。

设轮数为 N。每轮 3 条向量运算、1 条标量运算和 1 条分支，另有 16 条固定开销指令，故总发射数为 5N+16。末条 `endprg` 释放当前线程束，预期其余 5N+15 条均有连续退休记录。当前检查表每轮跳过分支，另跳过向量存储和写 x0 的返回指令，故预期比对 4N+13 条。检查范围随实现变化时，应先复核这些断言。

| 代号 | 模拟器和参考库 | 核对项 |
| --- | --- | --- |
| rtl | 基线安装中的 RTL | 发射总数、活动周期、输出 |
| base | 默认原始 GVM，可用 `--base-overlay` 指定仅修订边界的 GVM | 额外检查退休序列和 GVM 诊断 |
| off | 由 `--overlay` 指定的 GVM，关闭统计 | 使用同一参考库，要求和 base 退休序列一致 |
| on | 与 off 字节相同的 GVM，设置 `VENTUS_GVM_COVERAGE` | 额外核验按次保存的覆盖 JSONL |

启动器在实际执行后从 `/proc/self/maps` 记录加载的库。运行器核对选择驱动、仿真驱动、RTL 或 GVM 实现以及 GVM 的参考库，试验前后检查其 SHA-256。一个试次的完整性、输出、诊断、发射数量、活动周期、退休序列、覆盖或亲和性不符合预期就拒绝整组配对统计。保留原始日志和失败行。无告警本身不足以证明检查器执行了完整比对。

## 准备

使用 Linux、Python 3.11 以上、GNU time、GNU timeout、C++17、已构建的 Ventus 基线安装和已构建的统计版 GVM。实验用的基线为 GPGPU `a17507dc69e269981e7ec8cc32fd44f64e880c03` 和 Spike `44b121e9f068ef8a2ddb50447d6ad2debdcc9948`，统计版为 GPGPU `b405cd7` 对应的 R4。基线与统计版都使用默认带 trace 的 Release 构建。编译实验本身只需运行 [run.py](run.py)，不会重编 RTL。隔离变量还需保留这版基线的 `build/libVentusGVM/release`、`Vdut.mk`、Verilator 头文件和匹配的 GNU 工具链。

从总仓库根目录操作。将 `r4` 换为实测统计版的目录。为主线程和 7 个 Verilator 工作线程选择同一 NUMA 节点上 8 个不同物理核心的逻辑 CPU 编号。可先用 `lscpu -e=CPU,NODE,SOCKET,CORE` 查看。示例来自双路机器，其他主机需要替换这些编号。

```bash
repo="$PWD"
prefix="$repo/install"
r4=/path/to/core-R4/overlay
lab="$repo/research/core/profile"
out="$(mktemp -d)"
cpus=84,108,240,122,253,97,111,244
python3 -m unittest discover -s "$lab" -p 'test_*.py'
python3 "$lab/run.py" --prefix "$prefix" --overlay "$r4" --cpus "$cpus" \
  --out "$out/original" > "$out/original.log" 2>&1
```

在本次基线配置中，默认试验返回 1。运行成功、输出通过且退休序列短缺的记录会标为 `unmatched GVM retirement sequence`。先阅读 `summary.json`、`records.jsonl` 和对应试次的 `sim.log`，确认没有环境错误。若发生超时或进程失败，保留失败目录并新建独立试验。不要从原始日志删除异常值，也不要将退出码 1 一概视为预期结果。

## 隔离边界检查

[isolate.sh](isolate.sh) 从固定 Git 对象提取 GVM 源码和参考接口，只重编 `gvm.cpp`、复制原始静态归档并替换其中的同名目标文件，最后用原始 RTL 和参考库重链接。其余实现均来自基准构建。四个版本只改变两处因素。stock 保持原状，bounds 在第二次遍历前检查迭代器是否已至末尾，init 只将两个局部对象值初始化，both 同时采用两项修改。脚本要求 stock 的目标文件、静态归档与动态库逐字节复原，其他构建配置或编译器版本可能无法满足此条件。诊断通过后才使用校正版本计时。

```bash
nice -n 13 bash "$lab/isolate.sh" "$repo" "$out/variants"
python3 "$lab/isolate.py" --workload "$out/original" --prefix "$prefix" \
  --variants "$out/variants" --out "$out/diagnosis"
python3 "$lab/verify.py" "$out/original" --variants "$out/variants" \
  --diagnosis "$out/diagnosis" > "$out/original-verified.json"
for n in 96 512; do
  python3 "$lab/run.py" --prefix "$prefix" --overlay "$r4" --cpus "$cpus" \
    --base-overlay "$out/variants/bounds" --rounds "$n" --out "$out/paired-$n" \
    > "$out/paired-$n.log" 2>&1 || break
  python3 "$lab/verify.py" "$out/paired-$n" > "$out/verified-$n.json"
done
```

96 轮的首轮试验中，原版的退休日志止于派发号 492。校正后还记录了派发号 493、494 和 495，对应地址 0x80000048 的向量地址生成、0x8000004c 的存储和 0x80000050 的返回。原版和单改值初始化的重链接版本均记录 492 条，单改边界和两项同改均记录 495 条。两组输出相同。这个差异说明当前构建中对迭代器末尾的保护足以改变尾部退休结果。它无法保证其他编译器、输入或线程束都呈现相同表现。原版的完整性失配保留在首轮日志，等量计时使用 bounds 作为 base。

## 计时和复核

- 每个配置先运行一次独立进程预热。默认再运行 12 个区组，每个区组每个配置一次。每四个区组随机重命名和打乱一组 4 阶 Williams 顺序，使各配置在每个位置各出现一次且每个不同配置组成的有序相邻对各出现一次。平衡性按四个区组内部计算，不含跨区组邻接。每次使用全新的进程。Linux 调度优先级为 nice 13 或更低，全部线程逐一绑定到指定的 CPU。
- `cpu_s` 为 Python 的 `RUSAGE_CHILDREN` 在本轮唯一子进程前后的用户与系统 CPU 秒数之差。墙钟 `wall_s` 由单调时钟测量。两者覆盖 GNU time 和 timeout 启动、驱动与模拟器初始化、内核、输入输出、日志、覆盖写入和进程退出。CPU 时间包含多个线程并行运行及自旋等待的成本。峰值 `peak_kib` 为 GNU time 记录的 Linux 最大常驻集，单位 KiB。它不能用于估算显存或单独归因于某个数据结构。
- `launch_cpu_s` 与 `launch_wall_s` 只测量主机端从 `vt_start` 前到 `vt_ready_wait` 返回的区间。它们不包含完整初始化与关闭时间，也不代表硬件周期数。活动周期来自仿真器的单独计数器。
- 每个区组先按同名指标相除，再汇总 12 个配对比值的中位数。base/rtl 表示仅校正退休边界的 GVM 相对 RTL 的成本，off/base 包含所有 R4 其他代码变更，on/off 隔离运行时统计开关，on/rtl 汇总了所有条件。区间取最窄的对称次序统计量区间，要求二项分布计算的标称覆盖率至少为 95%。12 对时取第 3 和第 10 个值，独立、同分布、连续样本下覆盖率为 96.14%。离散 RSS、同机重复与系统负载相关性会影响解释，区间仅供判断分散程度。跨越 1 不证明开销为零。
- `plan.json` 记录库、代码、启动参数、种子与试验顺序。`records.jsonl` 保存每次 CPU 亲和、前后负载和调度信息的索引及计时。各试次的 `pins.txt`、`libraries.txt`、`resources.txt`、`launch.txt`、`result.bin`、`sim.log` 与可选的 `coverage.jsonl` 是复查入口。运行 `python3 analyze.py DIR` 仅重算配对统计。`python3 verify.py DIR` 复核日志、内存、资源记录和统计。进程计时只能复核归档值及其计算关系，无法从仿真轨迹还原当时的主机负载。
