# Register-extension check

The test creates a short ELF, executes the real installed Spike library, then links each GVM implementation with DPI calls representing a fixed DUT sequence. The fault changes only the third dispatch ID's destination from v33 to v1. It does not modify hardware. Keep assertions enabled. Run from the environment root after building the reference library.

```bash
python3 research/ref-index/verify.py --env "$PWD" --core "$PWD/gpgpu" --output "$new_dir"
```

Use `--before` with a checkout that includes the counters and retirement fix but still has the original vector comparison. The original uninstrumented version does not emit the JSONL counters used by this test.
