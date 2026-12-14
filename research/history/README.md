# H01 浮点执行单元目的号截断

H01 对应 Ventus GPGPU 提交 [38ffe4f](https://github.com/xwxthu/ventus-gpgpu/commit/38ffe4fd90788546efb471cc27436f72edada229) 修复的单一缺陷。[H01.patch](H01.patch) 把该提交的硬件变更反向移植到课题起始版本，保留当前依赖和子模块地址。历史提交中的另外两处地址变更不参与实验。

FPU 入口的寄存器号宽 8 位。删除执行单元控制束中的重载后，继承自 fpuv2 的字段只保留 5 位。于是扩展编号 32e+d 在写回端表现为 d，算术结果本身仍可能全部正确。参见 GPGPU 的 ventus/src/pipeline/execution.scala、dependencies/fpuv2/src/main/scala/utils/FPUSubModule.scala 与 ventus/src/pipeline/scoreboard.scala。

## 如何复验

从课题总仓库根目录执行。需要先完成起始版的编译并保留其 install 目录，驱动、编译器、原版两类模拟器和参考库均从该前缀读取。目标平台为 Linux，依赖 GNU 工具链、Python 3、Verilator、Ventus 依赖项和 GTKWave 的 fst2vcd。完整复验包含以下操作。

1. 用 [fpu/build.sh](fpu/build.sh) 在新目录生成隔离模拟器。三组分别为无故障 R4、H01 配原版检查器、H01 配 R4。脚本从固定 Git 对象导出源码，在独立副本内应用历史补丁，校验子模块与已初始化的本地依赖一致。输出目录不得复用。
2. [fpu/reproduce.sh](fpu/reproduce.sh) 运行单元测试、构建单条件消融、完成配对仿真并核查覆盖计数、FST 和 PMU 告警。指定 gvm-no-cache 或 gvm 选择后端。
3. [fpu/audit.py](fpu/audit.py) 从归档重新读取程序、输入与输出、仿真日志、计数器和波形，核对配对关系并生成论文表格行。可传 --chapter 指定含表格的 LaTeX 文件。
4. [fpu/sweep.py](fpu/sweep.py) 在无缓存配置下另行枚举全部 256 个目的号。默认使用与正式试验相同的工具链和三个库。--pilot 只跑 10 个包含分配冲突的开发输入，--audit 基于留存档案复算。

~~~bash
export VENTUS_INSTALL_PREFIX="$PWD/install"
source ./env.sh
study="$PWD/research/history/fpu"
work=$(mktemp -d /tmp/h01.XXXXXXXX)
for config in nocache withcache; do
    mode=gvm-no-cache
    if [[ "$config" == withcache ]]; then mode=gvm; fi
    for kind in clean-r4 h01 h01-r4; do
        JOBS=12 bash "$study/build.sh" "$work/$config-$kind" "$kind" "$config"
    done
    for seed in 10086 7919; do
        bash "$study/reproduce.sh" "$work/$config-$seed" "$PWD/install" \
            "$work/$config-clean-r4" "$work/$config-h01" "$work/$config-h01-r4" "$mode" "$seed"
    done
    python3 "$study/audit.py" "$work/$config-10086" "$work/$config-7919"
done
python3 "$study/sweep.py" "$work/destinations" --paired-run "$work/nocache-10086"
python3 "$study/sweep.py" "$work/destinations" --audit
~~~

已有服务器归档时，可直接执行第 3、4 步的复算命令。保留原始构建目录、安装前缀和原型运行位置，以便重新核验二进制库。归档内的 command 记录生成时的完整路径，若要再次运行，需改用新输出目录。验证记录和原始日志留在服务器。

## 证据与计数口径

| 位置 | 内容和判据 |
| --- | --- |
| [fpu/cases.py](fpu/cases.py)、[fpu/probe.S](fpu/probe.S) | 32 个线程的精确计算、5 个不触发对照、6 个读取低位别名、2 个不使用或覆盖，以及额外的直接消费程序 |
| [fpu/start.S](fpu/start.S)、[fpu/loader.cc](fpu/loader.cc) | 单线程束入口、256 个逻辑向量寄存器、程序参数与实际装载库。输入 128 字节，读回完整的 256 字节 |
| [fpu/run.py](fpu/run.py) | 每次核对入口、前缀、目标指令、写回掩码和全部数据、退休记录、告警字段、输出和退出状态。每个输出目录留存 report.json 与 results.csv |
| [fpu/ablate.py](fpu/ablate.py) | 复用原有 Verilator 静态库，先验证对原始 gvm.cpp 重新编译得到完全相同的目标文件，随后只把产生报错的联合条件改为比较掩码。浮点同步门控保持原样。带缓存版本更新模型指纹 |
| [fpu/compare.py](fpu/compare.py) | 拒绝程序、输入、参考库、种子、写回、比较次数或控制分组不匹配的数据。comparison.json 仅统计正常完成的 13 个程序 |
| [fpu/direct.py](fpu/direct.py) | 直接消费 v33 的独立观测。读取 FST 中的发射、写回、访存读源、读依赖和阻塞信号。校验程序计数器、硬件与软件事件顺序，以及无故障程序能正常结束 |
| [fpu/test_cases.py](fpu/test_cases.py) | 日志、位域、重复写回、失配位置、消融和依赖解析的单元测试。合成数据只用于检查脚本 |

每个后端和种子包含 98 次启动。13 个可终止程序分别运行 Spike、原版 RTL、原版 GVM、无故障 R4、H01 配原版、H01 配目的号消融和 H01 配 R4，共 91 次。额外的直接消费试验在 PMU 无进展阈值为 50,000 时跑 3 组并保存前 10,000 个仿真时间单位的波形，在阈值为 5,000、100,000 时各跑 2 组。标为 stalled 的组必须由 PMU 明确报告无进展且未返回结果缓冲区，主机超时、崩溃或缺少库均算失败。不得把这些试验拼入正常终止组的输出对照比例。

目的号穷举只覆盖单线程束、所有线程有效的单精度向量加法。指令、低位别名、浮点操作数和访存地址寄存器分别核对。低五位为 2、3、10 时会把相冲突的输入或指针改放在寄存器 4、5、11。其余位域保持不变。所有变体均源于同一个历史根因。不同寄存器、输入、缓存配置和种子只用于检验机制，不计为独立缺陷。

## 无故障等待与误报边界

带缓存的 direct33 无故障程序在较短阈值下可能已经派发 endprg，却尚未向主机返回完成响应。复验保留 clean-r4 的非零状态、缺失的输出和实际告警。只有在所有比较已完成、存储完成、无错误写回、明确存在结束指令并在此后由 PMU 中止时，才另记为 post-endprg。不得将该运行计作仿真通过。若无同一输入、同一仿真器在更长阈值下完成的证据，也不能仅凭结束指令判定误报。

[watchdog.py](fpu/watchdog.py) 按 5,000、5,255、5,256、50,000 四个阈值复演。阈值来自该实例最后一次计数变化与最后一个未完成的仿真采样之差。前两组对照保留失败报告，后两组需要正确输出。上层验证程序退出 0 仅表示上述观测与边界判据一致。[completion.py](fpu/completion.py) 对相邻阈值读取完整波形前缀并逐项核对八个 PMU 计数和两个响应握手信号。以下命令接续前面的代码块。

~~~bash
for seed in 10086 7919; do
    python3 "$study/watchdog.py" "$work/pmu-$seed" --prefix "$PWD/install" \
        --r4-build "$work/withcache-clean-r4" --seed "$seed"
    python3 "$study/watchdog.py" "$work/pmu-$seed" --audit
done
for interval in 5255 5256; do
    rc=0
    python3 "$study/run.py" --out "$work/wave-$interval" --prefix "$PWD/install" \
        --backend gvm --overlay "$work/withcache-clean-r4/overlay" --comparator fixed \
        --case direct33 --watchdog "$interval" --trace-end 10000 --timeout 120 || rc=$?
    echo "$interval exit-code=$rc"
done
python3 "$study/completion.py" "$work/wave-5255" "$work/wave-5256"
~~~

停滞监测时间以仿真器单位表示。主机进程的墙钟超时仅作为基础设施保护。直接读取被截断的高位寄存器会在结束指令之前阻塞，单次 PMU 告警不足以区分这一结果与结束指令之后的正常等待。短阈值是本实验的敏感性参数，不能当作推荐配置。

进一步对照 H01 时，用 [contrast.py](fpu/contrast.py) 核对四组运行的程序、库、写回时间和阻塞证据。可直接使用上一步的输出。两个相邻整数阈值可能落在相邻的仿真采样点上。控制程序以第一个达到阈值的 5 单位采样点为准。

~~~bash
mkdir "$work/contrast"
for interval in 5255 5256; do
    ln -s "../wave-$interval" "$work/contrast/clean-$interval"
    python3 "$study/run.py" --out "$work/contrast/h01-$interval" --prefix "$PWD/install" \
        --backend gvm --overlay "$work/withcache-h01-r4/overlay" --comparator fixed \
        --expect stalled --case direct33 --watchdog "$interval" --trace-end 10000 --timeout 120
done
python3 "$study/contrast.py" "$work/contrast"
~~~
