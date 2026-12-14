# 线程束退出与 L2 脏替换的独立干预

工作根目录为 `ventus-env`。证据位于课题目录的 `experiments/runs/core-r10-20261214/`，R11 和 R12 分别放在其下的 `r11/` 和 `r12/`。GPGPU 与 Spike 分别固定到相应 Git 提交和 `d264ace`。使用同一驱动、相同的参考库与同一组比较开关。每组完整矩阵为 21 个工作负载、两种缓存配置和两种观测方式，共 84 次单种子仿真。比较判定与主机返回分别统计。

| 变体 | GPGPU 的基线和唯一干预 | 要检验的问题 |
|---|---|---|
| r9 | `65b876e` | 旧结果仍能追溯到原派发，但是否污染下一次分配 |
| regs | R9 只增加对标量与向量待写目的的 ENDPRG 等待 | 在两次最近邻复现中是否单独足够 |
| lsu | R9 只增加对 LSU 忙状态的 ENDPRG 等待 | 在两次最近邻复现中是否单独足够 |
| r10 | R9 加 [完整 ENDPRG 等待](../scripts/loads/endprg.patch)，硬件对应 `0490a8e` | 封闭旧生产者写回窗口后，检查其余工作负载 |
| r11 | `0490a8e` 加 [在途脏地址匹配](srad/r11.patch) | 未完成写回时阻止第二个 MSHR 发出同址 Get |
| r12 | `0490a8e` 加 [精确取消条件](srad/r12.patch) | 阻止无关请求错误清除保留路，从上游消除该窗口 |

R11 和 R12 从同一基线分别生成。R11 增加 32 个 20 位脏标签，按组、片、标签匹配选中的 Get，使优先写回仍可入队并送出。R12 在目录结果握手时逐路判断有效匹配，保持已有的标签寄存器和比较路径。无缓存整机没有实例化 L2，两种变体仍各自构建并运行无缓存部分。具体实现和局部证明见 GPGPU 子模块的 [ENDPRG 说明](../../gpgpu/docs/scoreboard-endprg.md) 与 [L2 预留说明](../../gpgpu/docs/l2-mshr-reservation.md)。

## 整机复验

下列命令使用现有环境和参考库。在新的工作目录中执行，避免写入原始日志。模拟器构建优先使用独立的覆盖目录。固定输入版本、命令和动态库散列保存在每组 `inputs.json`，运行计划和缺省环境库清单见 `plan.json`、`libraries.sha256`、`reference.sha256`。实际模型由 `inputs.json` 中的覆盖目录优先加载。

```bash
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
exp=$(realpath ../../experiments)
d="$PWD/research/lifetime"
ref="$exp/build-logs/ref-R5-20261212-194737/install"
work=$(mktemp -d "$exp/runs/lifetime-repeat-XXXXXXXX")
variant=r12
for cache in nocache withcache; do
  for observer in rtl gvm; do
    mode="$cache-$observer"
    build="$work/build-$mode"
    JOBS=24 bash "$d/build.sh" "$variant" "$cache" "$observer" "$build" || exit
    rc=0
    python3 -B "$d/run.py" "$cache" "$observer" --jobs 24 --build "$build" \
      --reference "$ref" --out "$work" > "$work/$mode.log" 2>&1 || rc=$?
    echo "$rc" > "$work/$mode.exit"
  done
done
python3 -B "$d/audit.py" "$work" "$variant" --csv "$work/matrix.csv" > "$work/summary.json"
```

改用 `variant=r10` 或 `variant=r11` 可比较不同干预。`audit.py` 还可从原始归档直接重新汇总。传入 `--strict` 后存在诊断、未完成比较或迟到写回时以非零状态退出。R10 的 SRAD 反例应使严格检查失败。运行归档使用绝对路径，移动目录后需保留相同路径映射。默认参照表为 `experiments/analysis/core-r9-20261214/R9.json` 和其中指向的日志。

```bash
archive="$exp/runs/core-r10-20261214"
python3 -B "$d/audit.py" "$archive" r10 > "$work/r10-audit.json"
python3 -B "$d/audit.py" "$archive/r11" r11 > "$work/r11-audit.json"
python3 -B "$d/audit.py" "$archive/r12" r12 > "$work/r12-audit.json"
```

## 定向复验

[集成测试驱动](test-scheduler.sh) 分别取出两份干净的 `0490a8e`，给两份安装同一个测试，仅在第二份应用待测硬件。脚本检查第一份失败的具体原因和第二份的通过数。两个实验分别针对外存乱序和目录预留丢失，故测试中对第二次读准入时刻的要求不同。

```bash
bash "$d/test-scheduler.sh" r11 "$work/test-r11"
bash "$d/test-scheduler.sh" r12 "$work/test-r12"
```

[线程束跟踪](lanes/launch.py) 重新链接只读 DPI 观察器，逐一记录 `nn_64k` 工作组、线程束派发、寄存器初始化和写回。[复核脚本](lanes/audit.py) 按线程束和软件派发还原 v33 的每次快照与读取，避免用日志上的最近同一 PC 推断写回归属。[消融计划](ablation/plan.md) 和 [统计脚本](ablation/pairs.py) 比较只等寄存器、只等 LSU、全等待和原版本。以下两组使用现有有名字的实验构建及相同目录结构，不能将原归档直接作为新输出目录。

```bash
python3 -B "$d/lanes/audit.py" "$archive/lanes/trial" > "$work/lanes.json"
python3 -B "$d/ablation/pairs.py" "$archive/ablation/trial" > "$work/ablation.json"
python3 -B "$d/lanes/launch.py" "$work/repeat-lanes"
python3 -B "$d/lanes/audit.py" "$work/repeat-lanes" > "$work/repeat-lanes.json"
python3 -B "$d/ablation/pairs.py" "$work/repeat-ablation" --run
python3 -B "$d/ablation/pairs.py" "$work/repeat-ablation" > "$work/repeat-ablation.json"
```

## SRAD 波形

[读写配对](srad/trace.py) 只检查 kernel 4 两条固定 PC 的完整掩码、相同地址向量。部分掩码另行计数，被排除的访问未做数值一致性推断。[波形解码器](srad/wave_decode.py) 处理 128 字节行、单片 32 组缓存的 FST 转换结果。每拍取上升沿前稳定的低电平样本。外存 D 通道的 ready 由 SinkD 固定为真，生成器已删除对应端口。不同类型的应答按请求源编号和应答类型配对。诊断模式 `--r10-log` 只应用于原种子 10086 的固定复现窗口，逐字复核最近写入、脏写回、旧值、外存响应和 L1 回送。

```bash
log="$archive/withcache-gvm/logs/rtlsim-with-cache-gvm/srad_1_1_64.log"
python3 -B "$d/srad/trace.py" "$log" > "$work/reads.json"
python3 -B "$d/srad/wave_decode.py" "$archive/srad" --r10-log "$log" > "$work/chain.json"
c++ -std=c++17 -O2 "$d/srad/filter.cc" -o "$work/filter"
build="$exp/build-logs/core-R9-endprg-20261214-1045"
VENTUS_WAVEFORM_BEGIN=5911000 VENTUS_WAVEFORM_END=5922000 \
  GVM_WAVEFORM_FILENAME="$work/wave.fst" \
  python3 -B "$d/srad/replay.py" "$work/fst-r10" --build "$build" \
    --reference "$ref" --mode r10 --seeds 10086
fst2vcd "$work/wave.fst" | "$work/filter" "$work/signals.tsv" > "$work/cache.vcd"
python3 -B "$d/srad/wave_decode.py" "$work" --r10-log "$log" > "$work/repeat-chain.json"
```

独立运行 `srad/replay.py` 时不设置波形变量并省略 `--seeds`，默认比较 10086 和 711337 两个种子。更换版本时同时更新 `--build` 与 `--mode`。输出文件 `results.json` 记录主机状态、全部 GVM 诊断和比较量。脚本正常结束只代表完成采集，是否存在差异应由结果字段单独判断。

## 三版交叉核查

[HDL 对照](compare_hdl.py) 重新计算每个构建的 Verilog 或 SystemVerilog 文件散列。带缓存纯 RTL 使用单一 `dut.v`，另将其中的 `module Scheduler` 与其余部分拆开核对。带缓存 GVM 按文件核对。无缓存两种模型不实例化 Scheduler。

[指令身份与波形对照](srad/compare.py) 对齐软件工作组 60、软件线程束 3 的三条指令在该内核中的第三次出现。R11 与基线的固定窗口相同。R12 的调度顺序改变，原时刻未出现目标请求，因此保留原窗口，再按照退休日志选择 `3391000` 到 `3402000` 的第二个窗口。脚本检查 R10、R11、R12 三次完整写入的 32 个字完全相同，分别核对其读取、是否发往外存以及外存访问顺序。若要重建 R12 的第二份波形，按上节替换起止时刻和模型目录，结果输出至新的 `wg60` 目录。

[逐项对账](reconcile.py) 将已生成的三个 `summary.json` 与三个版本的原始计数导出逐个核对，保留每个操作码下的分母变化和每个工作负载的周期差。R12 对应 GPGPU 提交 `967d795`。其后的 `030c0ba` 只涉及测试和文档。R10 原始汇总由归档内的 `audit.py` 产生，仓库复核版增加版本名称和比较量稳定标志。

```bash
python3 -B "$d/compare_hdl.py" "$archive" "$archive/r11" "$archive/r12" > "$work/hdl.json"
cmp "$work/hdl.json" "$archive/hdl.json"
python3 -B "$d/srad/compare.py" "$archive" > "$work/srad.json"
cmp "$work/srad.json" "$archive/srad/compare.json"
python3 -B "$d/reconcile.py" "$archive" --csv "$work/interventions.csv" > "$work/interventions.json"
```

SRAD 的预留信号在某些时钟周期即使指向空闲入口也会置位。波形中未匹配的取消次数仅反映组合逻辑的输出，不能直接换算为被破坏的预留数或错误指令数。各轮同时运行多个构建及仿真，主机墙钟时间只用于运行管理。报告中的周期差均来自模拟器的 `active cycles`。
