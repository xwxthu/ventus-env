# VFTTA 片段监视器与 MMA 全形状复演

本文档对应学位论文的“矩阵运算的译码与片段核验”。[原有对照](README.md)说明取指冲突、ISA 扫描及布局。[原生 MMA 写回](FRAGMENTS.md)在全形状程序上进一步检查参考模型的寄存器写入与完整性。所有程序都运行一个包含 32 个线程的线程束，语言运行时为小端 Linux、Python 3.10 及以上、C++20。编译依赖 Ventus 基线和生成该基线时保留的 Spike 与 Verilator 中间文件。

## 从源码复演

工作目录为 Ventus 总仓库。研究代码可以与基线源码位于两个不同目录。首次搭建请把 `base` 指向按课题基线锁定并已完整编译的 Ventus 树。核心起点为 GPGPU `a17507dc` 与 Spike `44b121e9`，LLVM、FPU 和 driver 见 [版本表](evidence/provenance.json)。基线安装需含四套模拟器及 `libgvmref.so`。Verilator 版本 5.050，8 个模型线程，开启跟踪。脚本只写新建的结果目录。整套模拟较长，将运行信息保存在 `replay.log`。

```bash
lab="$PWD/research/wmma"
base="$PWD"
out="$(mktemp -d)/replica"
JOBS=5 bash "$lab/reproduce-all.sh" "$base" "$out"
cat "$out/exit-code" "$out/report/audit.json" "$out/wide-audit.json"
```

版本检查分两层。子模块工作树可以包含后续 GVM 更改，但 `link-monitor.sh` 要求两个基线构建目录的模拟器文件与 `base/install/lib` 中对应的版本逐字节相同。请保留原有对象文件。若在新环境重建，建议在基线提交上先完成所有编译，再从当前研究分支调用上述脚本。`rebuild.sh` 从指定旧提交提取 Spike 源码，拒绝处理器实现之外的无关算术改动。编译目标树的版本可能早于当前工作树，确认来源请核对构建日志、共享库摘要和每个实例的 `libraries.txt`。

| 阶段 | 输入与复验入口 | 产物 |
| --- | --- | --- |
| 汇编、译码与程序级对照 | [reproduce.sh](reproduce.sh) | `matrix/decoder.log`、`matrix/full/results.csv`、`matrix/scan/scan.json` |
| 全形状程序 | [wide.S](wide.S)、[wide.py](wide.py)、[audit_wide.py](audit_wide.py) | `wide/results.csv`、`wide-audit.json` |
| FP32 分块 | [tiles.py](tiles.py)、[tiles.S](tiles.S) | `tiles/reports.json`、每个子块的原始输出和组装后的 `packed.bin` |
| 隔离重链接 | [link-monitor.sh](link-monitor.sh)、[instrument.py](instrument.py)、[monitor.cc](monitor.cc) | `overlay/inputs.sha256`、两个后端的 `*.patch`、`link.map`、`lib/` |
| 在线检查 | [monitor.py](monitor.py)、[test_monitor.py](test_monitor.py) | `online/manifest.json`、`online/results.csv`、每次执行的 `events.txt` 和 `sim.log` |
| 逐例交叉核查 | [audit.py](audit.py) | `report/audit.json` 与 [论文表格行](evidence/matrix-rows.tex) |

### 在课题服务器上复查已有档案

在 `/data0/xiewx/graduate-paper/fork/ventus-env` 下执行。只读取既有测量值和当前研究代码。新建的汇总报告位于临时目录。输出目录中不存放密钥。

```bash
archive=$(realpath ../../experiments/runs)
lab="$PWD/research/wmma"
out="$(mktemp -d)/verified"
python3 -m unittest discover -s "$lab" -v
python3 "$lab/audit_wide.py" "$archive/matrix-wide-20261212-2028"
python3 "$lab/audit.py" "$archive/matrix-1954" "$archive/tiles-1954" \
    "$archive/matrix-monitor-build-2" "$archive/matrix-online-20261212-2022" "$out" \
    --check-tex ../../thesis/chapters/05-matrix.tex
cmp "$out/matrix-rows.tex" "$lab/evidence/matrix-rows.tex"
cmp "$archive/matrix-online-20261212-2022/results.csv" "$lab/evidence/online.csv"
cmp "$archive/matrix-wide-20261212-2028/results.csv" "$lab/evidence/wide.csv"
```

## 全形状与重排对照

全形状试验复用启动与驱动代码。输入矩阵直接内嵌于 ELF 的只读数据段，写回区使用完整的 1,024 字节参数区。`v4..v7`、`v8..v11`、`v12..v19` 分别容纳 A、B 和 C/D。按形状和输出精度确定结果寄存器的个数，剩余寄存器保存原有守卫值。三组输入分别检查固定种子的伪随机矩阵、最近偶数舍入与次正规数、负零与正负无穷和 NaN。有限乘积选为能在 FP32 中精确表示的值。除 NaN 只比较类别外，其他值均比较二进制位，包括零的符号。

[全形状逐例结果](evidence/wide.csv)中，192 个程序在原版和校正版本分别执行。原版有 18 次非法指令、9 次加载访问异常，165 次输出与期望一致。异常都来自九种 8×8×16 编码。校正版本 192 次结果一致，共核对 27,648 个元素，包含 640 个 NaN 和另外 24,960 个输出窗口之外的 32 位守卫字。仅凭本试验不能评价任意舍入模式、NaN 载荷、浮点异常标志或部分活跃线程的执行语义。和首轮的 32 个程序使用不同寄存器窗口，不合并计算修订有效率。

分块试验仍然针对原始 32 个 8×8 程序。每组拆成四个 4×4 子块，乘积维为 16 时执行两条依赖的 VFTTA。四种后端的 512 次执行均通过，所有输出在主机重新打包后与独立数值结果一致。不同原始布局有时还原成完全相同的 FP32 运算。将指令数及子块实际输入合并去重后，只有 18 种组合。这里没有建立从原生 MMA 到分块 FP32 的普遍等价关系。

## 在线检测依据

监视器通过链接器的 `--wrap` 观察 GVM 已有的 DPI 接口。普通运行中两个回调的全部参数原样传递。例外仅为实验指定的丢失或重复回调，此时向两套检查逻辑提供相同的扰动。每次单独启动直线程序，将一个或两个预期写回按派发顺序绑定到 SM、硬件线程束号和派发号的三元组。各事件按动态身份独立处理，写回顺序可以逆序，线程回调可交错。元数据、掩码与数值在写回到达时检查，重复回调在合并前检查，遗漏事件在进程收尾时判定。缺少 `finish` 的实例不具备完整证据。单元测试另以相同 PC、不同派发号的事件验证交错次序、槽位误传、重复派发、整条遗漏及目的号错误。没有验证多线程束并发执行时的硬件槽位复用。

监视器预先从输入文件计算每次写回的低 16 个值，按照 Tensor.scala 的实际树形归约顺序逐级舍入。高 16 个线程的值只留档，仍约束其写使能和掩码。与逐项累加相比，消去输入在两种缓存配置下均使原 GVM 报警，缩小后差异低于容差。两者都满足本次实现的树形数值模型。这组试验检验了手工选择的有限输入及舍入边界，不能代替通用浮点实现的完备性证明。

### 干预与反例

[逐例表](evidence/online.csv)的 836 行由 256 次分块重放、4 次消去对照和 576 次定向运行组成。定向部分使用 1 条及 2 条指令两种深度，每种深度各有单位基、单热、16 组伪随机输入，种子为 317120 加上深度。每个输入有 1 个无扰动对照与 7 个处理。两种缓存配置的原始输出、监视器和原 GVM 结果逐例相同，汇总只列一份。

- 在 Verilator 生成的结果队列入队处，扰动第一个有效的 VFTTA 结果。前四项处理分别对线程 0 翻转第 0 位或第 16 位、交换线程 0 与 1、清除线程 0 的写掩码。第五项只翻转线程 23 的最低位。源位置记录 `MATRIX_QUEUE`，依次为线程 0、线程 1、掩码、线程 23 的入队前后数值。在 `events.txt` 再核对真正送达的写回值和掩码。输入与期望值分别在 `input.bin`、`expectation.txt`。这是仿真模型的单次干预，未在 Chisel 源码中植入持久缺陷。
- 第六、七项只丢弃或重复线程 0 的首个 DPI 写回回调。前者令合并后的写掩码不符，后者会被合并覆盖。两者均无法由最终程序值判断，和硬件数值故障分开统计。
- 触发以目标队列字段实际变化或回调计数变化为准。单热输入的两个零互换未触发。高位线程的扰动不进入低 16 个输出元素，第一组 18 次单条运算可在高位存储区观察到变化，第二组被下一次写回覆盖。
- `directed/random-00-2/gvm-no-cache/lsb/` 的第一条矩阵指令派发号为 18，线程 0 从 `bfe9f000` 变为 `bfe9f001`。下一条开始于 PC `0x80000088`，点积贡献为 45.21875。两条路径都舍入成 `422d9080`。受扰动的 36 组最低位翻转中，在线监视器报告 36 次，原 GVM 报告 0 次，低 16 个输出字只有 30 次变化。相同的注入机制跨输入重复，不能解释成 36 个独立缺陷。
- `matrix-monitor-pilot-1` 暴露了错误的注入时机。带缓存模型在目标派发前出现结果队列初始化活动，简单取第一次入队会把无关活动当作触发。改为首次 VFTTA 派发后使能，并核对队列数据与 DPI 送达记录。`matrix-monitor-pilot-2` 复验后才使用新的随机种子运行正式试验。`matrix-audit-20261212-2023/first.log` 还记录了首版审计程序误将所有陷阱都视作非法指令的失败。修订后逐个校验陷阱标记、原因、PC 和异常值。

## 第二次测量

服务器上的 `experiments/runs/matrix-repeat-20261212-2027` 从原有安装、Spike 归档及 Verilator 对象重新构建独立的参考变体与监视器，重编所有核函数后复验。该次将全形状阶段并行执行，其余阶段顺序执行，均正常返回。原始 134 行结果、512 个子块对应的 128 条重组报告、384 条全形状记录、836 条监视器记录及论文表格源行均逐字节一致。当前脚本按顺序安排全形状与分块阶段。可在新输出目录用下列命令逐项核查[五个摘要](evidence/replay.sha256)。

```bash
(cd "$out" && sha256sum --check "$lab/evidence/replay.sha256")
```

本次复演使用同一服务器与相同的编译中间文件，未在独立机器上全量重建工具链。首次和复演的共享库路径、时间、地址及环境记录可以不同，以上摘要只约束列出的五项派生文件。
