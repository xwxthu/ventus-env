# GVM Core 终止、存储与开销实验

从总仓库根目录执行。需要 Linux、Python 3.11 以上版本、Ventus 构建依赖、GNU ld 和与模型一致的 Verilator。运行时模型独立存放，保留基线安装。生成文件和日志放到仓库外，输出目录不可重用。下表中的版本均为 gpgpu 子模块提交。配套 Spike 从 R5 起取 `d264ace`，R4 以前的开销对照取 `44b121e`。

| 路径 | 对象与证据 |
| --- | --- |
| [profile/](profile/README.md) | R4 `b405cd7`，单线程束的等量工作验证、边界修复隔离、主机 CPU、墙钟与峰值 RSS 配对测量。 |
| [store/](store/README.md) | R5 `1a7fbb1`，两种完整 RTL 模型、两种种子、标量存储握手与主机回读。 |
| [store/drain.py](store/drain.py) | R6 `8e05ccd`，标量和向量程序的迟到写回。仅在探针侧扰动，未改变真实计算。 |
| [opencl.py](opencl.py)、[audit.py](audit.py) | R6、R7 开发版、R7b `11692e6`，两个缓存后端的终止边界、线程坐标和短线程束。 |
| [profile/cache.py](profile/cache.py)、[store/replay.py](store/replay.py) | R7b 反汇编表缓存、逐条轨迹与故障响应复核。 |

## 构建

在单独的签出中，按需将子模块固定到上表目标提交，执行下列步骤。运行 `source env.sh` 前应已按总仓库说明构建驱动及工具链。使用临时目录仅作示例，长久保留证据时请使用独立档案目录。

```bash
repo="$PWD"
export VENTUS_INSTALL_PREFIX="$repo/install"
source ./env.sh
out=$(mktemp -d)
bash research/scripts/ref-variant.sh "$out/ref"
ref="$out/ref/install"
JOBS=16 MODES="nocache withcache" TARGETS=gvm bash research/scripts/variant.sh "$out/core"
overlay="$out/core/overlay"
python3 -B gpgpu/sim-verilator/tests/test_gvm_coverage.py -v
```

已有匹配的 R5 整机模型时，R6 与 R7b 也可只重编控制程序。两版沿用同一套探针、生成的 RTL、参考模型 ABI 及参数。[relink.sh](relink.sh) 只替换依赖变化头文件的编译单元，按 `.d` 检查集合。要求能从原来的构建目录读到 `Vdut.mk`、生成头文件、依赖和静态库。归档中 `source.rev` 与 `control.patch` 合起来描述控制程序的实际版本。不能将此步骤用于任意改过探针或生成模型的提交。全量重新构建使用上面的 `variant.sh`。

```bash
bash research/core/relink.sh "$r5_build" "$ref" "$out/relinked"
overlay="$out/relinked/overlay"
```

## 回放单线程束与真实 OpenCL 程序

每一小节按相应版本设置 `overlay`。本轮将 R5 的结果保留到 R7b 重用。单模块实验的独立作用域见 GVM 覆盖说明及服务器端实验记录。不能用未完成比较的总数充当已检出故障数。

```bash
lab="$repo/research/core"
for mode in gvm-no-cache gvm-with-cache; do
  for seed in 10086 711337; do
    python3 -B "$lab/store/run.py" --prefix "$repo/install" --ref "$ref" --overlay "$overlay" \
      --backend "$mode" --force --seed "$seed" --out "$out/sw/$mode-$seed"
  done
done
python3 -B "$lab/store/evidence.py" "$out"/sw/gvm-*-cache-*[0-9] --csv "$out/sw/evidence.csv"
```

在 R6 下，测试程序独立重链接两个后端。先验证选定的目的号、指令地址、机器码及写回值，检查目标回调发生在 ENDPRG 回调之后。无存储程序的第七条标量指令与向量程序的第六条指令各自执行开关对照。向量程序只翻转第 11 号线程的最低位。通过 `loaded.txt`、`store-symbol.txt` 及哈希清单检查实际加载路径。每个种子得到 16 条记录。

```bash
for seed in 10086 711337; do
  python3 -B "$lab/store/drain.py" --prefix "$repo/install" --ref "$ref" --overlay "$overlay" \
    --seed "$seed" --out "$out/drain/$seed"
done
```

OpenCL 试验用原始回归测试用例与独立工作目录。每个程序分别打开和关闭终止边界，不改变其他开关。R6 在 matadd、nn_1024、backprop_1024 和 heartwall_1 上诊断未完成比较。R7 初版把七个坐标地址加入 PICS，仍对 32 位掩码直接判断，matadd 和 gaussian_16 出现差异。最终 R7b 在这两个用例以及 nn_1024、vecadd_4096 上复验。父进程对模拟器显式收尾有严格要求，原始退出码保留。下例以 R7b 为例。

```bash
run="$out/opencl"
rc=0
VENTUS_GVM_DISASM_CACHE=1 python3 -B "$lab/opencl.py" --ref "$ref" --overlay "$overlay" \
  --out "$run" matadd nn_1024 vecadd_4096 gaussian_16 >"$run.log" 2>&1 || rc=$?
echo "$rc" > "$run.exit"
python3 -B "$lab/audit.py" "$run" > "$run.audit.json"
```

`finish` 表示仿真器主动收尾。部分主机应用只在退出清理回调写出 `process_exit`，原始脚本对该情况返回 1。独立核查器保留两种分类，读取实际日志并检查回归结果、散列、最终累计发射量、操作码分桶、开启终止边界时的线程束释放及未决记录。通过核查可用于诊断计数差异，不能推定已执行显式收尾。检查器报告的 `eligible` 含未开启终止边界并有待比较条目的对照。未处理指令的告警另记于 `warnings`，错误另记于 `errors`。核查器不更改原始结论，失败样本不得作为无故障通过数。

## R7b 缓存验证

参考 [profile 说明](profile/README.md) 挑选同一非一致内存访问节点的八个不同物理核。以 512 轮、一次预热和 12 个成对区组，对同一库的缓存开关随机进行平衡排序。日志保留完整助记符，除命中与扫描数外全部覆盖计数须完全相同。配对时直接复核每条退休日志，包括助记符、地址和指令字。用量记录与 R4 的计时口径相同。两侧均使用 R7b，关闭后不移除分配的缓存数组。

```bash
python3 -B "$lab/profile/cache.py" --prefix "$repo/install" --ref "$ref" --overlay "$overlay" \
  --out "$out/cache" --cpus 237,104,210,67,245,243,223,220
python3 -B "$lab/profile/cache.py" --out "$out/cache" --verify
for mode in gvm-no-cache gvm-with-cache; do
  for config in off on; do
    switches=()
    if [[ $config == on ]]; then switches+=(--cache); fi
    python3 -B "$lab/store/replay.py" --source "$out/sw/$mode-10086" --prefix "$repo/install" \
      --ref "$ref" --overlay "$overlay" --out "$out/replay/$mode-$config" "${switches[@]}"
  done
done
```

重放时使用 R5 的同一启动器、输入与可执行文件，对 R7b 开启终止边界，再独立开关反汇编表缓存。每项重查请求、比较、错误位置、内存与原始 R5 的一致性，新要求包括全部入队指令退休及全部选中比较有终态。耗时属于共享服务器上的本次 Linux 进程运行，不能解释成硬件频率、硬件面积或能效变化。
