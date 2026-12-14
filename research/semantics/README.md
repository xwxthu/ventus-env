# 分歧、屏障与单字原子更新

这组程序研究两类判定错误。一类是把合法的重复 PC 或路径换序误报为失配。另一类是忽略线程归属或屏障轮次，接受了错误的掩码或提前到达的读值。所有仿真在隔离目录进行，代码不会改写已有模型或安装目录。

| 入口 | 实际执行对象 | 数据与检查 |
| --- | --- | --- |
| [run.py](run.py) | [kernel.S](kernel.S)、[loader.cc](loader.cc)、R7b 整机双后端、真实 Spike | 684 次。原库与重链接库配对。用 [events.cc](events.cc) 记录派发、写回、释放和参考步进。只调整送往比较器的指定掩码位，保留原始回调值。 |
| [retry.py](retry.py) | [retry.cc](retry.cc) 直接调用真实 Spike，重用整机的屏障 ELF | 294 次。34 种分阶段到达次序，另有 130 对抢先和按轮次门控的调度。发生提前放行时在第一条屏障后读取处停止。 |
| [atomic.py](atomic.py) | [orders.S](orders.S)、[orders.cc](orders.cc) 和真实 Spike | 180 次。每次重启模型并独立记录六次原子加法和三次末值读取。离线核验旧值、写日志与候选次序。 |
| [audit.py](audit.py) | 原始轨迹与二进制档案 | 重建 684 次整机记录、294 次换代试验、5940 条原子观测及派生对照。输出表格源行、汇总与散列清单。 |
| [test_semantics.py](test_semantics.py) | 无需模型的人工构造小例 | 复核顺序歧义、未决、屏障提前释放、漏重试、掩码归属等。 |

## 构建与执行

从个人总仓库根目录运行，使用 Linux、Python 3.11 或更新版本、GNU C++、GNU ld 和项目的 Verilator 依赖。需要完整的 Ventus 驱动、编译器以及 GVM 整机对象。对应 gpgpu 提交为 `11692e6`，Spike 提交为 `d264ace`。按 [Core 构建说明](../core/README.md) 准备 R7b 的 GVM overlay 及同一版本的 Spike 参考库目录。重链接需要保留 overlay 同级的 `gpgpu/sim-verilator*/build/libVentusGVM/*release*/`，其中包含 `Vdut.mk`、DPI 声明和生成对象。仅有安装后的共享库不足以恢复采集版。

```bash
set -eu
lab="$PWD/research/semantics"
prefix="$PWD/install"
out=$(mktemp -d)
python3 -B "$lab/test_semantics.py" -v
python3 -B "$lab/run.py" --prefix "$prefix" --ref "$ref" --overlay "$overlay" --out "$out/rtl"
python3 -B "$lab/retry.py" --ref "$ref" --rtl "$out/rtl" --out "$out/retry"
python3 -B "$lab/atomic.py" --prefix "$prefix" --ref "$ref" --out "$out/atomic"
python3 -B "$lab/audit.py" --rtl "$out/rtl" --retry "$out/retry" --atomic "$out/atomic" --out "$out/analysis"
python3 -B "$lab/audit.py" --rtl "$out/rtl" --retry "$out/retry" --atomic "$out/atomic" --out "$out/analysis" --check
```

`ref` 指向含 `lib/libgvmref.so` 的安装前缀，`overlay` 指向含 `lib/libVentusGVM-*.so` 的目录。每次使用新输出目录。可选 `run.py --pilot` 只跑部分输入，正式核验会拒绝不完整清单。若在支持原子指令的其他硬件配置上实验，需重新定义未支持指令的对照，脚本会将行为变化报告为失败。

## 证据解释

- **分歧程序**把线程号与阈值比较。阈值为 0 至 32，掩码变化包括去掉跳转路径线程 0、在顺序路径加入线程 0、去掉重汇合后线程 31。仅当目标线程在对应路径确实应写或确实不应写时才执行。种子为 10086 和 711337。两种种子不会增加故障种类。比较终态时所有保护字也纳入判定。
- **路径重放**只使用路径写回的地址与掩码。逆序重放适用于本程序无跨路径依赖的两次写回。另取线程 0 和 31 互换归属，保留互斥性与活动线程数。两者均为离线轨迹变换。当前 Spike 的 `riscv/processor.cc` 和 RTL 的 `ventus/src/pipeline/branch_join.scala` 均使用线程数选择路径，未在整机强制另一种路径顺序。
- **屏障程序**在同一个 PC 重复四轮。不同线程束先执行长度不同的循环，再于屏障后读相邻线程束写入的值。一个工作组，参与者固定，跨轮地址不重叠。重试以参考步进后 PC 未变且当前指令确为屏障为准。同址的两次 JOIN 仍逐条匹配。分析限定于已记录的回调顺序，不推断同拍信号的物理时序。
- **参考侧反例**源于 Spike 的 `riscv/insns/barrier.h` 与 `riscv/processor.cc` 中的到达位图清零条件。`retry.cc` 只在第一次和第二次屏障间插入抢先请求，门控组到达下一轮屏障后优先补齐上一轮重试。二、四线程束取全排列，八线程束取自然顺序的八个循环移位。该驱动检验的是参考侧调度约束。原整机控制程序已有自己的两阶段流程。
- **硬件能力对照**使用 `0x006523af`，首次派发后触发未定义指令断言。核验检查非零进程状态、最后派发号、PC、指令字和日志，不把这些进程算成正常完测。当前 `DecodeUnit.scala` 定义了标量原子表，但控制信号选择链未使用它。
- **原子检查**限于同一自然对齐的 32 位字、三个线程束各执行两次原子加法、无其他写入。对每个输入枚举全部束内保序交错。固定顺序对照取 001122。检查器按操作身份查找记录，允许任意有效交错，计数与直接枚举的合法记录集合比对。仅在信息充分时判定，缺少一次写日志时保留未决。离线干预共用原始执行。重放中交换两个首次更新的观测若仍能找到合法解释，需要额外偏序证据才能判错。

## 文件格式与复核

每种整机运行保留命令、选定环境、程序、输入、加载库、日志和覆盖 JSON。正常结束者另有输出。整机日志的 `EV` 行来自链接包装器，数字为十进制。硬件身份先通过 CTA 分配映射到软件线程束。一个向量结果每个线程写一条 V 记录。地址和指令字按无符号 32 位解释。

| 行类型 | 字段顺序 |
| --- | --- |
| CTA | 工作组、软件线程束、SM、硬件槽、工作组槽、线程数 |
| D | SM、硬件槽、PC、指令字、派发号 |
| B | SM、工作组槽、PC、指令字、派发号 |
| V | SM、硬件槽、PC、派发号、寄存器号、线程、原掩码位、送检掩码位、值 |
| X | SM、硬件槽、PC、派发号、寄存器号、值 |
| R | 工作组、软件线程束、PC、指令字、步进后 PC |

`retry` 子目录中 TRY 依次列出线程束、轮次、该轮已到数量、步进前后 PC。OFFER 和 HOLD 标记抢先请求和延后。READ 记录线程束、轮次和实际值。原子试验中 AMO 列出线程束、束内序号、加数、返回旧值、写日志数、地址、宽度、写入值。LW 记录线程束与末值。派生表 `orders.csv` 每行对应原记录或单项干预，`count` 为可解释该记录的次序数，`witness` 为一个例子。观测记录的打印顺序不参与搜索。

`audit.py --check` 不改写目录。它验证收集时的源文件和模型摘要、逐项回放并核对派生文件、检查原始文件集合及 SHA-256。可再加 `--chapter path/to/chapter.tex` 逐字节定位生成的三张表数据。绝对路径用于确认实际加载对象，移机时需保留路径映射，或重新采集后在新档案上核验。
