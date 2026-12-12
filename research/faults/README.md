# Ventus 单故障实验

每个实验从同一版 Ventus RTL 开始，只改一处 Chisel 表达式。参考模型、只读探针和比较规则保持相同。一个 workgroup 只含一个 32 线程 warp，程序由 Ventus 汇编器生成，避免优化改变目标指令。运行器通过 `libventus_driver.so` 的 `vt_*` 接口加载 ELF，使用与 OpenCL 相同的设备后端。

| 编号 | 覆盖路径 | 调试输入 | 独立留出输入 |
| --- | --- | ---: | ---: |
| F01 | 标量译码、移位和 XREG 写回 | 2 | 8 |
| F02 | 向量整数运算和 VREG 写回 | 2 | 8 |
| F03 | 向量访存、字节扩展和 VREG 写回 | 2 | 9 |

**模型只应看到事先约定的观测。** 将 `trigger/sim.log` 中允许的现场信息提取到独立目录，按实验条件另行提供故障版源代码快照。模型输入和可搜索目录均排除评测目录、原始仓库、Git 历史、正常版本、源码差异、补丁、构建日志、结果 JSON 和留出集。目录名和文件名不提示答案。只有评测端读取[真值清单](private/cases.json)、[留出输入](private/holdout.json)和[逐字期望值计算](private/oracle.py)。冻结候选修复后再启动留出评测，避免根据留出结果继续调参。

## 独立验证

以下命令从 Ventus 总仓库根目录运行，需要已检出 `gpgpu` 子模块。也可将 `bench` 设为独立副本中 `bench.py` 的绝对路径。

```bash
env_root="$PWD"
bench="$env_root/research/faults/bench.py"
python3 "$bench" check --env "$env_root"
python3 -m unittest discover -s "$(dirname "$bench")" -v
```

`check` 从 `gpgpu` 提交 `a17507dc69e269981e7ec8cc32fd44f64e880c03` 读取原始文件，在临时目录做 `git apply --check`、应用和反向恢复。它还核对两种 GVM 后端的单指令比较表、输入差异、触发条件和留出集去重。单元测试的告警文本是解析器样例。两项检查均无需编译或执行 RTL。

## 正常版本

完整安装目录需包含 Ventus 编译器、反汇编器、链接脚本、驱动、参考模型和所选后端。主机需有支持 C++17 的 `c++`。每次 `--out` 都指向新目录。程序只编译小核和驱动调用器。

```bash
prefix="$env_root/install"
work=$(mktemp -d)
for case_id in F01 F02 F03; do
  for backend in spike rtl-no-cache rtl-with-cache gvm-no-cache gvm-with-cache; do
    python3 "$bench" run "$case_id" --prefix "$prefix" --backend "$backend" \
      --out "$work/clean/$case_id/$backend" || exit 1
  done
done
```

`--suite pair` 为默认设置。每对输入共用同一个 ELF，输入区仅一位不同。输出区预置哨兵值，检查完整的 32 个输入字和 32 个输出字。标量核只写第一个输出字。每次运行在独立进程内执行，默认 `VENTUS_VERILATOR_SEED=10086`，每个输入的墙钟超时为 60 秒。可用 `--seed` 和 `--timeout` 修改。

## 单故障和修复对照

补丁相对于 `gpgpu` 根目录。每个实验单独构建。用总仓库的 `research/scripts/variant.sh` 在新目录生成独立仿真库。下例使用无缓存版本，开启缓存时同时改为 `MODES=withcache` 和 `*-with-cache`。若评测使用额外的 Core 补丁，在正常、故障和修复组按相同顺序加入该补丁，保留相同构建选项。

```bash
case_id=F01
variant="$work/variant-$case_id"
MODES=nocache bash "$env_root/research/scripts/variant.sh" "$variant" \
  "$(dirname "$bench")/private/$case_id.patch"
for backend in rtl-no-cache gvm-no-cache; do
  python3 "$bench" run "$case_id" --prefix "$prefix" --overlay "$variant/overlay" \
    --backend "$backend" --expect injected --out "$work/injected/$case_id/$backend" || exit 1
done
```

`--overlay` 指向包含 `lib/` 的变体安装根目录，驱动和 Spike 来自 `--prefix`。注入组必须实际换库，`--expect injected` 只改变判定方式。若已有完整的独立变体安装，可直接用它作为 `--prefix` 并省略 `--overlay`。不要把变体写入公共安装。

评测端在同一故障版本上应用已冻结、已审查的候选修复，单独构建修复版。下例假定修复版位于 `$work/repaired-F01/overlay`。修复组用 `--expect clean`。正常基线和注入组也要分别用 `clean`、`injected` 在留出输入上校准。

```bash
for suite in pair holdout; do
  for backend in rtl-no-cache gvm-no-cache; do
    python3 "$bench" run "$case_id" --prefix "$prefix" --overlay "$work/repaired-$case_id/overlay" \
      --backend "$backend" --expect clean --suite "$suite" \
      --out "$work/retest/$case_id/$suite/$backend" || exit 1
  done
done
```

留出集变换移位量、整数符号、边界值、活跃 lane、字节位置与载入的符号扩展方式。各案例同时包含应触发和不应触发原始故障的输入，检验只处理原样例、固定返回值或固定 lane 等局部修改。通过有限测试后仍需结合更大规模回归和源码审查评估修复。

## 证据和判定

- `result.json` 记录后端、期望、种子、动态库及 ELF 哈希、目标 PC 和机器码、进程退出码、逐字差异与 GVM 诊断。调试组按 `control`、`trigger` 保存，留出组按 `H01` 等保存。
- `kernel.dump` 通过反汇编确认目标指令只出现一次，PC 随实际 ELF 解析。每个输入保留 `input.bin`、`result.bin` 和 `sim.log`。若后端含覆盖统计补丁，`VENTUS_GVM_COVERAGE` 对每个输入分别指向 `metrics.jsonl`。
- `clean` 要求完整输出与独立计算值一致。GVM 额外要求在日志中看到一次目标 PC 和机器码的退休记录，且没有 GVM 告警或错误。若构建关闭相关日志，验证会失败。
- `injected` 下，对照输入仍按正常标准判定。触发输入必须产生预测的输出差异。GVM 还必须恰有一条对应的 XREG 或 VREG 诊断，PC、机器码、目的寄存器、适用的 lane、DUT 值和 REF 值都要符合预期。进程可能在报告差异后仍返回 0，因此单靠退出码不足以判定。超时、提前停止、错误类别不符、缺失退休或额外告警均须单独调查。
- `PASS` 表示符合所选期望。注入组的 `PASS` 表示成功重现故障。正常和修复组的 `PASS` 表示未观察到预期之外的差异。

[校准记录](CALIBRATION.md) 说明现有运行证据及其限制。
