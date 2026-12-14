// Run one 32-thread Ventus workgroup. The kernel's argument buffer contains
// 192 input words followed by 64 output words. start.S initializes the warp.
#include <ventus.h>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

#define CHECK(call) do { if ((call) != 0) { std::cerr << #call << " failed\n"; return 1; } } while (0)

int launch(vt_device_h device, uint32_t entry) {
    uint64_t threads = 0;
    CHECK(vt_dev_caps(&device, VT_CAPS_MAX_THREADS, &threads));
    if (threads != 32) {
        std::cerr << "the kernels require 32 threads per warp\n";
        return 1;
    }

    std::array<uint32_t, 256> words;
    words.fill(0xd15ea5ed);
    std::ifstream input("input.bin", std::ios::binary);
    if (!input.read(reinterpret_cast<char*>(words.data()), 768) || input.peek() != EOF) {
        std::cerr << "expected 768 bytes in input.bin\n";
        return 1;
    }

    vt_kernel_metadata_t meta{};
    meta.kernel_name = "matrix";
    meta.wf_size = threads;
    meta.wg_size = 1;
    meta.sgprUsage = 32;
    meta.vgprUsage = 32;
    meta.ldsSize = 1024;
    for (int i = 0; i < 3; ++i) {
        meta.kernel_size[i] = 1;
        meta.num_thread_global[i] = meta.num_thread_local[i] = i ? 1 : threads;
    }

    uint64_t args = 0;
    std::array<uint32_t, KNL_MAX_METADATA_SIZE / 4> descriptor{};
    CHECK(vt_buf_alloc(device, sizeof(words), &args, 1, 0, 0));
    CHECK(vt_buf_alloc(device, sizeof(descriptor), &meta.metaDataBaseAddr, 1, 0, 0));
    if (args > UINT32_MAX || meta.metaDataBaseAddr > UINT32_MAX) return 1;
    descriptor[KNL_ENTRY/4] = entry;
    descriptor[KNL_ARG_BASE/4] = static_cast<uint32_t>(args);
    descriptor[KNL_WORK_DIM/4] = 1;
    descriptor[KNL_LDS_STACK_SIZE_PER_WF/4] = meta.ldsSize;
    for (int i = 0; i < 3; ++i) {
        descriptor[KNL_GL_SIZE_X/4+i] = meta.num_thread_global[i];
        descriptor[KNL_LC_SIZE_X/4+i] = meta.num_thread_local[i];
    }
    CHECK(vt_upload_kernel_file(device, "kernel.riscv", 0));
    CHECK(vt_copy_to_dev(device, args, words.data(), sizeof(words), 0, 0));
    CHECK(vt_copy_to_dev(device, meta.metaDataBaseAddr, descriptor.data(), sizeof(descriptor), 0, 0));
    CHECK(vt_start(device, &meta, 0));
    CHECK(vt_ready_wait(device, 100));
    CHECK(vt_copy_from_dev(device, args, words.data(), sizeof(words), 0, 0));
    std::ofstream out("result.bin", std::ios::binary);
    out.write(reinterpret_cast<const char*>(words.data()), sizeof(words));
    out.close();
    return out ? 0 : 1;
}

int main(int argc, char** argv) {
    if (argc != 2) return 1;
    vt_device_h device = nullptr;
    CHECK(vt_dev_open(&device));
    // Record the loaded backend instead of relying on the library search path.
    std::ifstream maps("/proc/self/maps");
    std::ofstream loaded("libraries.txt");
    std::string line;
    while (std::getline(maps, line)) {
        auto pos = line.find('/');
        if (pos != std::string::npos &&
            (line.find("/libspike_main.so") != std::string::npos ||
             line.find("/libVentus") != std::string::npos ||
             line.find("/libgvmref.so") != std::string::npos))
            loaded << line.substr(pos) << '\n';
    }
    loaded.close();
    int result = launch(device, std::strtoul(argv[1], nullptr, 16));
    CHECK(vt_dev_close(device));
    return result;
}
