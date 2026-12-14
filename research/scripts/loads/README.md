# 标量加载、线程束复用与整机证据复演

这些程序从总仓库根目录运行。初始四后端矩阵的测试程序和输入由上游回归清单固定。每个新运行使用独立目录，示例中的 `$out` 和各版本前缀由操作者指定。保存原始日志需要数十 GiB。脚本依赖 Linux、Python 3.11、GNU 链接器、Ventus 驱动、Spike 和 Verilator。执行 Python 时保留断言，禁止用优化选项跳过校验。

## 版本

- 原始安装使用 GPGPU `a17507d`、Spike `44b121e`。超时复验首先逐个检查初始库的 SHA-256。
- 生成模型使用 GPGPU `1a7fbb1`，参考库使用 Spike `d264ace`。编译模型和重链接命令见 [Core 实验](../../core/README.md)。R7b、R8、R9 在同一套生成模型上重链接，控制程序提交依次为 `11692e6`、`b6f88b1`、`65b876e`。实验用的 `--r7b`、`--r8` 等参数指向这些构建中的 `overlay` 目录，父目录必须保留各自的对象、头文件和构建配置。
- [endprg.patch](endprg.patch) 仅用于独立电路对照。它在记分牌中增加线程束结束门控，不改检查器、软件和参考模型。该候选与未修改电路分开构建和评价。

## 运行和核查

在下列命令中，`$ref` 指向含有 `lib/libgvmref.so` 的 Spike 前缀，`$r7b`、`$r8`、`$r9` 各指向相应版本的 `overlay`。四组回归脚本记录原始运行状态，即使主机测试返回成功，发现 GVM 错误也会返回非零。

```bash
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
lab=research/scripts/loads
python3 -B research/scripts/regression.py "$out/base" --jobs 24 --timeout-scale 1
python3 -B research/scripts/replay_timeouts.py "$out/base" "$out/forced" --scale 0.02
python3 -B research/scripts/replay_timeouts.py "$out/base" "$out/long" --scale 3

export VENTUS_GVM_DRAIN=1 VENTUS_GVM_STORE=1 VENTUS_GVM_DISASM_CACHE=1
python3 -B research/scripts/regression.py "$out/R8" --jobs 56 --timeout-scale 3 --coverage --overlay "$r8" --reference "$ref"
python3 -B research/scripts/regression.py "$out/R9" --jobs 112 --timeout-scale 4 --coverage --overlay "$r9" --reference "$ref"
python3 -B research/scripts/audit_matrix.py "$out/R9" > "$out/R9.audit.json"
```

[超时复验](../replay_timeouts.py) 只选择原矩阵中已超时的项目。原档案要求每个输入只执行一次，且使用 NUMA 绑定。新记录中的 `termination.pre_term_size` 是执行器清理进程组前日志文件的字节数，可与首条 `fatal_offset` 对照。缓冲刷新和进程调度会影响记录顺序，不能从文件位置单独证明信号与报错的因果关系。

[矩阵复核](../audit_matrix.py) 独立扫描每个日志，检查清单、文件散列、告警、程序返回、最后一次累计发射量、分桶加和、逐项比较、存储、结束指令和跨代回调计数。默认模式能归档带有错误的运行。使用 `--strict` 时，只有无诊断、无未决且计数完整的矩阵才返回零。进程清理时导出与显式收尾在 `exports` 中分列，不能把它们表述为同一种关闭方式。

```bash
python3 -B "$lab/run_loads.py" --prefix install --ref "$ref" --r7b "$r7b" --r8 "$r8" --out "$out/loads"
python3 -B "$lab/run_loads.py" --out "$out/loads" --verify
python3 -B research/core/opencl.py --ref "$ref" --overlay "$r9" --out "$out/switch" nn_64k
echo $? > "$out/switch.exit"
python3 -B research/core/audit.py "$out/switch" > "$out/switch.audit.json"
```

[加载程序](run_loads.py) 使用 [loader.cc](../../core/store/loader.cc) 的单线程束设备启动器。地址和数据验证独立于 Spike 及 GVM，所有加载的读回值应与预期完全一致。[flip.cc](flip.cc) 仅翻转标量写回回调的第 31 位，未改变实际运算。每版计 2 个后端、2 组输入和种子、13 个场景。全局测试还在 `gpgpu/sim-verilator/tests/test_gvm_coverage.py` 对保留编码、写零寄存器、反序完成、同拍复用、错误元数据和冲突派发号做检查。

```bash
for mode in control flip initial; do
  flags=()
  if [[ $mode != control ]]; then flags+=("--$mode"); fi
  rc=0
  python3 -B "$lab/nn_late.py" --ref "$ref" --overlay "$r9" --out "$out/$mode" "${flags[@]}" > "$out/$mode.log" 2>&1 || rc=$?
  echo "$rc" > "$out/$mode.exit"
done
python3 -B "$lab/pair_nn.py" "$out/control" "$out/flip" "$out/initial" > "$out/pair.json"
```

[单次复验](nn_late.py) 原先要求无扰动时没有告警、扰动时只有目标告警。这个绝对判据在本次三项运行中均失败，须保留失败结果。[配对分析](pair_nn.py) 用完整的动态身份和值比较每条诊断。无扰动组和额外采集初值组须一致，扰动组只允许在原诊断之外增加目标条目。程序逐项重建旧写回、新保存、重载、恢复和比较之间的对应关系。该分析只核对新增差异和已观察到的时序，不能把先前已存在的差异重新标为通过。

## 候选干预

重建带缓存模型需要从固定的 R9 提交生成全部 Verilog，不能只重链接控制程序。资源紧张时可以在启动构建前绑定足够的处理器以限制工具线程数。必须检查库文件和散列是否存在，不能仅依靠 shell 退出标记判断成功。

```bash
GPGPU_REV=65b876e SPIKE_REV=d264ace JOBS=24 MODES=withcache TARGETS=gvm \
  bash research/scripts/variant.sh "$out/gated" "$PWD/$lab/endprg.patch"
python3 -B "$lab/endprg.py" --original "$r9" --candidate "$out/gated/overlay" \
  --ref "$ref" --out "$out/paired" --jobs 6
python3 -B "$lab/endprg.py" --out "$out/paired" --verify
```

[候选对照](endprg.py) 固定十个程序，最近邻大输入另外复验第二种种子。检查器始终为 R9，两组均要求主机成功、累计发射和实际比较数相等，并原样记录所有告警。周期为模拟器的最后一份累计活动周期计数。指令级结果、周期变化和源码修复的适用范围须分别解释。
