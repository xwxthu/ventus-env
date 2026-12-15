# R13 标量目的寄存器的完整编号

在 `heartwall_1` 中，地址 `0x800004e0` 的 `LW` 编码为 `0xf4412003`。只看主指令的第 11 至 7 位，目的号为零。前一条扩展指令却给出了高三位 001，加载结果实际写入 x32。R12 把这次写回当成写给 x0 的无效结果，比较器看不到它。这个例子揭示了两个需要分别验证的问题。一条指令是否进入比较集合，以及进入集合后比较是否正确。

## 设计与实现

两套后端的改动保存在 `gpgpu` 的 `2f5896c0f3bf131791889fded7b135d5e1cc23f4`。在 [带缓存实现](../../gpgpu/sim-verilator/gvm.cpp) 和 [无缓存实现](../../gpgpu/sim-verilator-nocache/gvm.cpp) 中，从 `getDutInsnDispatch`、`getDutXRegWbFinish`、`stepRef` 到 `doSingleInsnCmp` 即可读完这条路径。[共有函数](../../gpgpu/sim-verilator/gvm_compare.hpp) 负责识别两种前缀并提取目的寄存器号。

1. 派发时先保留全部候选标量结果。写回时保存硬件给出的完整目的号和数值。
2. 退休时，若该指令带前缀，先保存 Spike 实际执行的前缀字。对主指令目的低五位为零的标量候选，检查前缀类型以及主指令的一致性。REGEXT 和 REGEXTI 共用第 22 至 20 位作为目的号高三位。还原逻辑编号的公式为 `(((prefix >> 20) & 7) << 5) | ((word >> 7) & 31)`。无前缀时取高位为零。
3. 若参考模型给出了标量提交记录，检查记录中的目的号是否与重建结果相同。仅在重建结果为 x0、参考模型没有寄存器结果且硬件写回的目的号也为零时，才将该项从候选集合移至 `skipped_x0`。此时同步移除待比较记录。已派发但未退休的候选保留在待处理计数中。
4. 其余记录继续走原有的类型、目的号和数值比较。假如 x32 错写为 x0，仅依赖硬件目的号决定跳过会再次漏检。反方向的 x0 错写为 x32 同样必须报告。

[合成事件测试](../../gpgpu/sim-verilator/tests/gvm_coverage_test.cpp) 对两个后端分别遍历 256 个目的号、两类前缀、正确写回、数据错误和目的错误。每后端共 1536 条，另测非法前缀和参考记录矛盾。[Python 测试](../../gpgpu/sim-verilator/tests/test_gvm_coverage.py) 同时检查各关键计数之间的关系。

## 证据目录

所有路径相对毕业课题工作区。原始记录保存在服务器，实验脚本纳入 Git。

| 证据 | 路径或入口 | 复核内容 |
| --- | --- | --- |
| R12 正常回归 | `experiments/runs/core-r10-20261214/r12/` | 旧版 84 份日志及 42 份 GVM 计数 |
| 原始边界复现 | `experiments/runs/xreg-20261215/` | x0、x31、x32、x33 四个 ELF 和宿主加载器 |
| R12 被动观测 | `experiments/runs/heartwall-20261215/` | 两后端的硬件与参考模型配对记录 |
| R13 构建 | `experiments/build-logs/scalar-r13-20261215/` | 源码版本、编译及链接命令、链接映射、输入和产物哈希 |
| R13 实测 | `experiments/runs/scalar-r13-20261215/` | 以下表格中的所有相对路径 |

| R13 实测目录内的文件 | 对应程序 | 内容 |
| --- | --- | --- |
| `units.log`、`smoke/summary.json` | [check.py](check.py)、[smoke_verify.py](smoke_verify.py) | 18 项测试及 8 次无插桩整机复测 |
| `{nocache,withcache}-{rtl,gvm}/` | [check.py](check.py)、[../lifetime/run.py](../lifetime/run.py) | 计划、构建与库清单、日志、JSONL 计数和退出码 |
| `loaded.json` | [loaded.py](loaded.py) | 四类配置同时运行时，对本次实验进程实际映射的动态库抽样 |
| `matrix.csv`、`summary.json` | [audit.py](audit.py) | 四配置逐例校验、动态写回、主动周期及 R12 逐项差异 |
| `directed/{records.csv,summary.json,breakdown.json}` | [directed.py](directed.py)、[observe.cc](observe.cc)、[breakdown.py](breakdown.py) | 每次干预的原始值、送入值、读回值、诊断和路径 |
| `heartwall/{pairs.csv,summary.json}` | [heartwall.py](heartwall.py)、[heartwall.cc](heartwall.cc)、[audit_heartwall.py](audit_heartwall.py) | 4 次应用级运行，按物理及软件身份核对 1632 个目标事件 |
| `pilot/`、`heartwall-preflight/` | 预试与启动排错 | 48 次预试，以及早期启动时日志目录参数次序错误的记录。后者在启动模拟器前退出。两者均单独保留 |

## 实验怎样解读

**正常回归。** [build.py](build.py) 读取已验证的 R12 编译选项，重新编译两个后端的 `gvm.cpp`。链接时将新对象置于包含旧对象的归档之前，并检查链接映射。RTL 模型、其余仿真对象和 R5 参考库保持不变。正常回归使用这种无探针版本，控制组沿用 R12 的两套纯 RTL 模型。所有运行使用种子 10086，开启 SW 比较、结束排空和反汇编缓存。此次并发运行用于功能校验，不能从四组进程的墙钟时间估算检查器开销。

四配置各 21 个用例均通过。与 R12 逐例核对，84 次运行的发射数和硬件活跃周期完全相同。两种缓存配置下的 `heartwall_1` 各新增 408 次比较。同一位置的加载请求、硬件写回和退休日志按 SM、硬件线程束、PC 和指令字分组后，计数一致。其余用例的 GVM 计数均保持原值。42 份计数中，4 份由模拟器显式结束时导出，38 份由进程退出时导出。

| 两种 GVM 配置合计 | R12 | R13 |
| --- | ---: | ---: |
| 跟踪且已退休指令 | 14,215,820 | 14,215,820 |
| 进入比较且通过的结果 | 11,501,986 | 11,502,802 |
| 标量加载总数 | 1,664,640 | 1,664,640 |
| 标量加载比较数 | 1,663,824 | 1,664,640 |
| 计入 x0 豁免的结果 | 699,978 | 699,162 |
| 失败、待比较或未知结果 | 0 | 0 |

重新读取 R13 的硬件写回日志，在标量比较指令集合内找到 699,162 次真实 x0 和 4,971,732 次非零目的写回。逐操作码核对后，前者与修订版的 x0 豁免计数完全一致。两版加载的比较差额来自过去误归入 x0 的 816 次 x32 写回。

**定向程序。** 选取 LB、LH、LW、LBU、LHU 和 ADDI。输入字为 `0x9abcfedc`，最低字节和半字的符号位均为 1，便于区分有符号和无符号扩展。REGEXT 用扩展后的 x42 读地址或 x39 读操作数，即使写 x0 也真正读取高编号源。REGEXTI 对应地读 x10 或 x7。每次仿真仅在目标 PC 上改变一份送给检查器的写回副本，RTL 和 Spike 的执行不受影响。随后用 ADDI 读出目标寄存器，经 SW 写至宿主缓冲区。校验覆盖全部 64 个字，包括输入区和 31 个保护字。

| 每修订版 864 次运行 | 应报警 | R12 检出 | R13 检出 |
| --- | ---: | ---: | ---: |
| 翻转数据第 31 位，目的为非零寄存器 | 264 | 96 | 264 |
| 翻转目的号第 5 位，含 x0 与 x32 互换 | 288 | 96 | 288 |
| 未改动的 288 次与写入 x0 时仅改数据的 24 次 | 0 | 0 | 0 |

单版包含 6 个操作、2 类前缀、12 个目的、2 种缓存配置和 3 种处理方式的笛卡尔积。目的号取 0、1、31、32、33、64、96、128、160、192、224 和 255。这个集合有意集中到低五位为零的边界上。按日志离线推演，若改成只检查硬件写回号是否为零，会遗漏其中 24 次 x32 错写为 x0 的事件。这个数字来自 [breakdown.py](breakdown.py) 对既有记录的计算。

**应用中的逐项配对。** 在运行前，由 R12 被动轨迹确定 `heartwall_1` 中目标指令的物理身份和软件工作组。按工作组号除以 3 的余数，分别保留原值、翻转数据的第 31 位、把目的从 x32 改成 x0。每组 17 个工作组，每个工作组 8 个线程束。两版各运行两种缓存配置，四次主机结果都通过。每版共有 544 个应报警事件和 272 个对照事件。R12 和 R13 分别报告 0 和 544 个应报警事件，对照均无误报。相同动态事件在两种配置中重复观察，统计单位是事件。原始日志中的 `GVM ERROR[XREG]` 是这项干预实验所要测量的输出。

在 `heartwall/pairs.csv` 中选一行，先以 `version` 和 `cache` 定位 `heartwall/logs/<version>-<cache>/heartwall_1.log`，再按 `alarm_line` 查看原始诊断。未报警时该列为空。`sm`、`hw_warp` 与 `dispatch` 关联硬件回调，`wg`、`sw_warp` 关联 Spike 被动记录。校验程序还要求应用中该位置的实际硬件写回序列及退休序列与无干预运行相同。

## 在原服务器上复核

由 `fork/ventus-env` 目录执行以下命令。核验会重新读取全部日志和硬件写回，使用 Python 3.12、GNU grep 和 sha256sum。保持原始目录及 Git 中对应的脚本版本不变，所有核验命令均为只读。

```bash
base=$(realpath ../../experiments)
build="$base/build-logs/scalar-r13-20261215"
run_dir="$base/runs/scalar-r13-20261215"
bash research/extended-scalar/run.sh verify "$build" "$run_dir"
```

如需重新生成全部正式实验，为新实验指定两个尚不存在的目录。依赖原服务器已有的 R12 归档、参考库、Ventus 工具链和环境配置。脚本使用本机的双 NUMA 拓扑，心墙两组进程分别绑定 CPU 60–63、188–191 和 124–127、252–255。更换服务器时须相应修改 [heartwall.py](heartwall.py) 中的 CPU 表。复现实验程序自动组织四配置的启动顺序，本次原始归档提前启动两组纯 RTL。两种顺序的用例、种子和检查规则相同。

```bash
stamp=$(date +%Y%m%d-%H%M%S)
bash research/extended-scalar/run.sh run \
  "$base/build-logs/scalar-r13-$stamp" "$base/runs/scalar-r13-$stamp"
```
