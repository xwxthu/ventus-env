#pragma once
#include "gvmref_interface.h"
#include <cassert>

static void start_reference() {
    uint64_t grid[] = { 1, 1, 1 };
    gvmref_meta_data meta(0, grid, 32, 1, 0x90000000, 0, 0, 32, 128, 0);
    for (unsigned i = 0; i < 3; i++) {
        meta.num_thread_global[i] = meta.num_thread_local[i] = i == 0 ? 32 : 1;
        meta.threadIdxOffset[i] = 0;
    }
    meta.kernel_name = "indices";
    assert(!gvmref_vt_dev_open());
    assert(!gvmref_vt_upload_kernel_file("index.elf", 0));
    assert(!gvmref_vt_start(&meta, 0));
}
