# Ventus 矩阵指令验证

[原生 MMA 写回与开销复验](FRAGMENTS.md)说明参考模型中跨寄存器的写入检查、逐槽回放以及位图优化。[分块与在线监视器](ONLINE.md)包含全形状程序、分块计算和硬件侧的单次干预。下文保留最初的译码及数值对照，分清每阶段的证据。

这个目录验证两种指令路径。旧 `vftta.vv` 可以进入当前 RTL 的 FP32 TensorCore。新 `mma.*` 有编译器和 Spike 支持，本次检查的 RTL 尚无对应译码。这里的 WMMA 指 warp 协同矩阵运算，实际汇编助记符采用 Ventus LLVM 的拼写。

## 复现

从 Ventus 总仓库根目录运行。准备完整的 Ventus 安装和该仓库中已构建的 `spike/build`，包括开启 commit log 的中间文件。运行器适用于 Linux 小端主机，使用 Python 3、C++17、Bash、Git。输出根目录必须未创建。

```bash
root="$PWD"
lab="$root/research/wmma"
prefix="$root/install"
out="$(mktemp -d)/results"
bash "$lab/reproduce.sh" "$root" "$prefix" "$out"
cat "$out/exit-code" "$out/full/summary.json"
```

若从实验区运行，直接把 `lab` 换成该目录的绝对路径。脚本不执行安装。以下两项额外诊断依赖 GDB，分别观察真实分派函数和 GVM 的参考模型修正次数。

```bash
bash "$lab/trace.sh" "$prefix" "$out/variants" "$out/full"
bash "$lab/observe.sh" "$prefix" "$out/full"
```

- [rebuild.sh](rebuild.sh) 固定从 Spike 提交 `44b121e9f068ef8a2ddb50447d6ad2debdcc9948` 用 `git archive` 提取源文件。在独立目录分别编译原版和应用[译码补丁](spike-mma.patch)后的 `processor.cc`，复用同版本 Spike 构建的其余目标文件和归档。链接映射检查归档中旧 `processor.o` 没有被提取。当前子模块可含此次处理器修复与测试。若其余相关实现发生变化，需切换到兼容的基准构建树；浅克隆需包含上述对象。
- [selfcheck.sh](selfcheck.sh) 跑 Spike 原有两级静态与运算测试及 [5 项独立检查](test_oracle.py)。[decoder.sh](decoder.sh) 通过 `mmu_t::load_insn` 比较真实译码函数，使用模拟内存页，未执行枚举指令。[scan.py](scan.py) 实际汇编并反汇编 64 种新 MMA 和 VFTTA，核对机器码、RTL 的 `BitPat` 表和两种 GVM 的向量比较表。
- [experiment.py](experiment.py) 使用 [start.S](start.S) 和 [matrix.S](matrix.S)，由 [loader.cc](loader.cc) 经 `vt_*` 驱动执行一个 32 线程 warp，逐条记录命令、种子、库、ELF、反汇编、输入和输出。实际 Spike 加载路径由 `/proc/self/maps` 验证。可加 `--no-rtl` 只做 Spike 与头文件对照。[direct.cc](direct.cc) 直接调用 `ventus_mma.h`，单独验证运算逻辑，绕开取指和译码；[oracle.py](oracle.py) 独立计算结果。
- `$out/commands.log`、`variants/rebuild.log`、`decoder.log`、`selfcheck.log`、`scan/scan.json` 和 `full/results.csv` 是主要复查入口。每项有 `commands.jsonl` 和 `sim.log`。陷阱处理程序将 `0x74726170`、`mcause`、`mepc`、`mtval` 写入输出前四字。进程返回 0 仍可能对应陷阱或 GVM 报警，不能单独判通过。
- 总退出码 0 表示既定回归断言成立。逐条结果中的 `match` 指输出符合该实现的计算模型。旧指令的树形和顺序累加分别核对，两种模型的差异及 GVM 是否报警另列。新指令的基准陷阱和 RTL `undefined_rtl` 均保留在明细中，不计为指令执行成功。

## 样本与结果

2026-12-12 的首轮测量使用开发树的 Spike 构建对象、隔离重链接的两个 `libspike_main.so`，以及已有官方安装的驱动、编译器和 RTL/GVM 库。两个编译器分别完成了静态扫描，输出一致。两次完整实验的 134 条 CSV 记录逐字节相同。参见[版本与哈希](evidence/provenance.json)、[逐项结果](evidence/results.csv)、[扫描结果](evidence/scan.json)、[原有与新增测试](evidence/tests.txt)。该组结果没有将修补版链接进 `libgvmref.so`。

| 验证项 | 观测 |
| --- | --- |
| 16 个新 MMA 配置，每个精确和边界输入各 1 组 | 独立 Python 结果与直接调用 Spike 运算头文件 32/32 一致。走真实取指和驱动，原版 14/32 一致、18 次陷阱（12 次非法指令、6 次加载访问异常），修补后 32/32 一致 |
| LLVM 的 64 个模式 × 32³ 个寄存器编号组合 | 按固定顺序进行 2,097,152 次分派。原版 393,440 次没有进入对应形状的处理函数，修补后 0 次 |
| 现有 `insn_length` 判为两字节的输入 | 46,080 个编码在两版的函数符号表逐字节一致，含非法编码的处理函数。测试未判定所有压缩指令的运算语义 |
| RVC 和非法输入 | 4 条非冲突压缩指令组成的程序在两版均返回 9。无效类型、非法类型组合和 VL=31 各触发 `mcause=2`，两版均保持陷阱 |
| 旧 VFTTA | 4 组输入在两个 Spike、两种 RTL、两种 GVM 上各运行一次。消去输入两套 GVM 各报一次 `VREG_FP32`，其余三组未报 |
| 新 MMA 进入 RTL | 选取一条 `0x1062340a`，两种 RTL 和两种 GVM 都在 PC `0x80000084` 报 `UNDEFINED INSTRUCTION`。其余 63 种的结论来自静态检查 |

共 134 条记录，包括 96 条新 MMA 数值对照、24 条旧 VFTTA、4 条新 MMA 的 RTL 可达性、8 条压缩与非法对照、2 条预热压缩指令的顺序测试。这些记录包含不同执行层次和预期失败，不能合并计算通过率。

## 译码冲突与兼容性

Ventus 的 `spike/riscv/decode.h` 已指定低七位为 `0x0a` 的指令长度是四字节。其低两位同时符合 RVC 象限 2。原始 `processor_t::decode_insn` 线性搜索时选首个掩码匹配项，初始排序和命中后移到队首都会影响结果。例如 `0x1062340a & 0xe003 == 0x2002`，与 C.FLDSP 相符。相同 ELF 上的 [GDB 断点](evidence/gdb.txt) 显示目标 PC 原来进入 `rv32i_c_fldsp`，修补后进入 `rv32i_mma_m8n8k16`。在 `warm-rvc` 用例预先执行 `c.slli` 后，原版甚至将本来能执行的 `0x1062040a` 当作压缩指令，下一陷阱位于目标 PC 加 2。修补后输出与计算值一致。

补丁只对既有保留值 `0x0a` 要求候选项约束完整低七位，并保留 `mask == 0` 的非法兜底。具体编码、寄存器、类型和 warp 状态仍交给现有处理函数检查。这个约束依赖当前 Ventus 取指约定。标准 RVC 里低七位也为 `0x0a` 的编码在这版 Ventus 中已经被保留，无法同时按普通压缩指令解释。补丁没有改变另外五个 Ventus 扩展的保留值，也没有验证它们的语义。

[分派统计](evidence/decoder.txt)的枚举顺序是先全部两字节编码递增，再遍历形状、类型、布局、三个寄存器编号。原版误分派数依赖顺序，不能当作实际负载的错误概率。寄存器编号遍历包括窗口重叠等组合，仅检验到达的处理函数。数值用例另行采用不重叠的寄存器窗口。

## 新 MMA 的矩阵映射

`D[m,n] = C[m,n] + Σ A[m,k] B[k,n]`。本次动态试验固定 M=N=8，形状、精度和布局字段以 `llvm/llvm/lib/Target/RISCV/VentusInstrInfoV.td` 和 `spike/riscv/ventus_mma.h` 为实现依据。

| A/B | C/D | K | A/B 每个 lane 的数据 | C/D 寄存器 |
| --- | --- | ---: | --- | --- |
| FP16 | FP32 | 16 | 两个 FP16 | v8、v9 |
| FP16 | FP16 | 16 | 两个 FP16 | v8，v9 作为未写守卫 |
| BF16 | FP32 | 16 | 两个 BF16 | v8、v9 |
| TF32 | FP32 | 8 | 一个 FP32 位型，乘前清零低 13 位 | v8、v9 |

每种精度分别测试 row.row、row.col、col.row、col.col。A 在 v4、v5，B 在 v6、v7。第一布局字段描述 A，row 的线性下标为 `m*K+k`，col 为 `k*M+m`。第二字段描述形状为 N×K 的 B 转置片段，row 为 `n*K+k`，col 为 `k*N+n`。C 和 D 均为 `m*N+n`。16 位数据下标 i 对应寄存器偏移 `i//64`、lane `(i//2)%32`、半字 `i%2`，先低后高。32 位数据对应寄存器偏移 `i//32`、lane `i%32`。

输入使用小整数、二进制分数和独立的累加初值，矩阵非对称。所有选定的乘积都可精确表示为 FP32。Python 按 k 递增，在每次加法后显式舍入为 binary32。TF32 通过 `bits & 0xffffe000` 截断，不做就近舍入。FP16 C 先扩展为 FP32，最后才将 D 按最近偶数舍入成 FP16。边界组检查相邻偶数与奇数尾数的中点、负的最小 FP16 次正规数及 TF32 尾位截断。此处没有覆盖 NaN、无穷、溢出或所有舍入模式。

## 旧 VFTTA 的高 lane 与数值容差

32 线程配置中，`gpgpu/ventus/src/top/parameters.scala` 的 `tc_dim` 为 4、8、4。旧指令 `vftta.vv v8,v6,v4` 使用 v4 的 `8*m+k`、v6 的 `8*n+k` 和 v8 的 `4*m+n`，每个输出做 8 对 FP32 乘加。v8 的低 16 个 lane 保存 4×4 结果。

- `gpgpu/dependencies/fpuv2/src/main/scala/Tensor.scala` 先将全部输出置零，再接通低 16 个点积。乘积按前后半段配对做树形归约，最后加 C。`execution.scala` 的 `vTCexe` 将全部 lane 写回。
- `spike/riscv/insns/vftta_vv.h` 对低 16 个结果从 C 开始顺序执行 `f32_mulAdd`，对高 16 个写入 `f32(i+7)`，实测原始位为 `0x17` 至 `0x26`。见[逐组 lane 值](evidence/lanes.csv)。
- 随仓库提供的《乘影GPGPU架构文档手册》v2.01 第 10 页和《乘影架构文档手册：指令集架构及软硬件接口》v2.02 第 13、15 页描述卷积加累加操作。相关条目未指定高 16 个 lane 的位值或 FP32 归约次序。因此这里只记录实现分歧，不能据此裁定哪端违反规范。
- 两套 GVM 的 `gvm_care_insns.cpp` 都将 VFTTA 纳入向量单指令和 FP32 比较。实际[写回掩码](evidence/writeback.txt)为 32 个 1。高 16 个位型按 FP32 解释为 `23 × 2^-149` 至 `38 × 2^-149`，和零的差至多约 `5.32e-44`，远小于 `gvm.hpp` 的 `1e-3 + 1e-3 × abs(ref)` 容差。精确输入下，GDB 观察到两套 GVM 的 [REF 主动修正次数](evidence/fixup.txt)都为零，这次无告警可以由数值容差解释。
- 消去组让一个输出的前三个乘积依次为 `2^24, 1, -2^24`，其余项和 C 均为 0。RTL 先消去大数得到 1，Spike 顺序结果为 0。两套 GVM 都在 v8 lane 0 [报警](evidence/diagnostics.txt)，进程返回码仍为 0。将这组乘积同时缩小 `2^12` 倍，差值降为 `2^-12`，未再报告。

这些测例可分开检查机器码生成、分派、布局、混合精度计算和 GVM 的检测边界。新 MMA 的跨寄存器检查在[参考端](FRAGMENTS.md)实测，当前硬件无对应译码。硬件实际可达的分块方案见[在线监视器](ONLINE.md)。
