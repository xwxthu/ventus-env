// Based on ../core/store/loader.cc. One CTA. One complete input/output buffer.
#include <array>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <link.h>
#include <ventus.h>

#define CHECK(expr)                                                            \
  do {                                                                         \
    if ((expr) != 0) {                                                         \
      std::cerr << #expr << " failed\n";                                       \
      return 1;                                                                \
    }                                                                          \
  } while (0)
int main(int argc, char **argv) {
  if (argc != 2)
    return 1;
  unsigned warps = std::strtoul(argv[1], nullptr, 10);
  if (!warps || warps > 8 || (warps & (warps - 1)))
    return 1;
  vt_device_h dev = nullptr;
  CHECK(vt_dev_open(&dev));
  uint64_t lanes = 0;
  CHECK(vt_dev_caps(&dev, VT_CAPS_MAX_THREADS, &lanes));
  if (lanes != 32)
    return 1;
  std::array<uint32_t, 64> words;
  std::ifstream input("input.bin", std::ios::binary);
  if (!input.read(reinterpret_cast<char *>(words.data()), sizeof(words)) ||
      input.peek() != EOF)
    return 1;
  vt_kernel_metadata_t m{};
  m.kernel_name = "probe";
  m.wf_size = lanes;
  m.wg_size = warps;
  m.sgprUsage = m.vgprUsage = 32;
  m.ldsSize = 1024;
  uint64_t args = 0;
  std::array<uint32_t, KNL_MAX_METADATA_SIZE / 4> desc{};
  CHECK(vt_buf_alloc(dev, sizeof(words), &args, 1, 0, 0));
  CHECK(vt_buf_alloc(dev, sizeof(desc), &m.metaDataBaseAddr, 1, 0, 0));
  if (args > UINT32_MAX || m.metaDataBaseAddr > UINT32_MAX)
    return 1;
  desc[KNL_ENTRY / 4] = 0x80000010;
  desc[KNL_ARG_BASE / 4] = args;
  desc[KNL_WORK_DIM / 4] = 1;
  desc[KNL_LDS_STACK_SIZE_PER_WF / 4] = m.ldsSize;
  for (int i = 0; i < 3; ++i) {
    m.kernel_size[i] = 1;
    m.num_thread_global[i] = m.num_thread_local[i] = i ? 1 : lanes * warps;
    desc[KNL_GL_SIZE_X / 4 + i] = desc[KNL_LC_SIZE_X / 4 + i] =
        m.num_thread_local[i];
  }
  CHECK(vt_upload_kernel_file(dev, "kernel.riscv", 0));
  CHECK(vt_copy_to_dev(dev, args, words.data(), sizeof(words), 0, 0));
  CHECK(
      vt_copy_to_dev(dev, m.metaDataBaseAddr, desc.data(), sizeof(desc), 0, 0));
  std::ofstream libs("loaded.txt");
  dl_iterate_phdr(
      [](dl_phdr_info *info, size_t, void *f) {
        if (*info->dlpi_name)
          *static_cast<std::ofstream *>(f) << info->dlpi_name << "\n";
        return 0;
      },
      &libs);
  libs.close();
  CHECK(vt_start(dev, &m, 0));
  CHECK(vt_ready_wait(dev, 100));
  CHECK(vt_copy_from_dev(dev, args, words.data(), sizeof(words), 0, 0));
  std::ofstream output("result.bin", std::ios::binary);
  output.write(reinterpret_cast<char *>(words.data()), sizeof(words));
  output.close();
  CHECK(vt_dev_close(dev));
  return (libs && output) ? 0 : 1;
}
