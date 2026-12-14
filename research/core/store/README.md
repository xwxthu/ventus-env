# 标量 SW 整机验证

本目录用完整 Ventus GVM 跑单工作组、单 warp 的 RV32 小程序，核查逐条 Store 记录和设备回读的 256 字节。脚本不修改源码、原编译目录或安装库。

## 运行

从 ventus-env 根目录运行。设置 `ref` 为新版 Spike 安装目录，`overlay` 为 `research/scripts/variant.sh` 生成的 GVM 安装目录。需要 Python 3.11 以上版本、系统 C++ 编译器和 binutils。两个输出目录须为新路径。

```bash
for backend in gvm-no-cache gvm-with-cache; do
  python3 -B research/core/store/run.py --prefix "$PWD/install" --ref "$ref" \
    --overlay "$overlay" --backend "$backend" --out "$out/$backend" --force
done
```

省略 `--force` 时仅需已安装的工具链、驱动、两个模型之一及导出 `gvmref_get_last_store` 的 Spike 库。此时运行四项对照，覆盖正常、关闭检查、无 Store、仅 SH 与 SB。同一 opcode 下的 SH、SB 会真实改写内存，应计入跳过。默认种子为 10086，按场景独立设置 `VENTUS_GVM_STORE` 和 `VENTUS_GVM_COVERAGE`，关闭 Spike 文本日志。

## 故障与判据

使用 `--force` 时另外从 `$overlay/../gpgpu` 读取原来的 release GVM 模型头文件及 `ventus_rtlsim.o`、`libVdut.a`、`libverilated.a`。脚本只编译测试层并在输出目录重链接独立库。需要与原模型一致的 Verilator 5.050、FST、C++20 和 GNU ld 兼容的 `--wrap`，依赖本版生成信号名。只在测试库里、选定 SW 的输入已锁存后、下一次模型求值前翻转一个 LSU 寄存器位。另一个只读包装记录实际 DPI 参数，再原样交给真实 GVM。保留无翻转的重链接对照。

程序首条 SW 在 `0x8000001c`，指令字 `0x08652023`，派发号 8。其后共享内存写入、读回并复制到主缓冲区，再执行末条 SW。初始保护字为 `0xd15ea5ed`，以 32 位字从零编号。下表给出独立的内存预期。

| 场景 | 改动 | 设备缓冲区预期 |
|---|---|---|
| clean | 无 | 字 32 和 35 为 `0x12345678`，字 34 为经共享内存读回的 `0xabcdef01` |
| data | in3 第 0 位 | 字 32 变为 `0x12345679` |
| address | in2 第 2 位 | 偏移从 128 变为 132，字 32 保持保护值，字 33 被改写 |
| mask | mem_whb 第 1 位 | 低半字写入，掩码 `0x3`，字 32 变为 `0xd15e5678` |
| overwrite | 同 data，末条 SW 重写字 32 | 回读全部字节与此程序的无故障对照相同，首条 SW 仍应报错 |

每个故障都有相同程序和输入下的关闭检查对照。启用时要求定位首条 SW，精确匹配错误字段和 REF，其他 SW 通过。关闭时要求内存效应相同且无 GVM 错误。验证范围为本组指令与特定单次寄存器翻位，不能外推为通用硬件故障检出率。

## 查验

每个场景的 `loaded.txt` 由进程实际枚举。通过模型自身的动态链接依赖查询 Store 接口并用 `dladdr` 保存提供者到 `store-symbol.txt`。两者须与指定路径匹配。`summary.json` 含对象和源码 SHA-256、每项判据及偏离无故障对照的字编号。重链接时另存 `instrumented/objects.json` 和 `instrumented/link.log`。

查看 `sim.log` 中的 `STORE_FORCE`、`STORE_REQUEST` 和 `GVM ERROR[STORE]`，再核对 `metrics.jsonl`。二进制 `result.bin` 为设备读回，`reference.bin` 为无故障预期，`expected.bin` 为本场景预期。运行成功要求检查项全部通过，进程返回零本身不足以判断真实比对结果。
