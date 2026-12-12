# GVM Harness development experiments

These scripts use the DeepSeek HTTPS API directly. Store an owner-readable key only in `~/.config/gvm-thesis/deepseek.key` with mode 0600. This directory and the output directory must remain outside version control. The model name is `deepseek-flash`. The published mapping to DeepSeek-V4.1-Flash-1017 was checked on 2026-12-12 against the [model table](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/). Recheck it on each experiment date. Metadata stores the lookup date separately from the provider's actual response name, fingerprint and usage. The alias cannot pin a server-side release.

From the repository root, run `python3 -m unittest discover -s research/gvm-harness`. The optional `pilot.py` issues one paid call on a known C++ checker defect. Do not include this call in RTL localization or repair statistics.

## Development protocol

The three fault probes are deliberately small. All tasks expose the same three Chisel windows, assembly, input and discrepancies between Spike and the failing RTL. The selected files narrow the search space in advance. These runs test mechanics and establish counterexamples. They cannot estimate repository-wide repair rates. Do not include their results in a blind evaluation.

| Arm | Additional evidence |
| --- | --- |
| final | None |
| trace | Offline DUT register and memory trace |
| gvm | Lines emitted by the online checker |
| guide | Same GVM lines plus a short procedural guide, distinct from a full interactive skill |
| harness | First diagnostic, dynamic identifiers and recent same-warp retirements when a unique match exists, plus the guide |

The fixed seed permutes 15 development calls. Freeze all tasks before inference. The provider receives only the task and format instruction. No model tools, directory browsing, clean sources, hidden inputs or answer keys are provided. Only the requested visible completion is stored. The pipeline checks the source range and exact original text, records a single-line diff in the evidence archive and leaves the working tree unchanged. It never runs a model-generated program. A fresh context may challenge the candidate, with its additional usage counted separately. This review uses the same model and is not a proof of correctness.

```bash
tools=research/gvm-harness
# builds is an absolute path pattern containing {case}, e.g. /path/to/{case}-build
# pairs is produced by research/scripts/probes.py with --expect injected and the
# three backends spike rtl-no-cache gvm-no-cache. out must be a new directory.
python3 "$tools/campaign.py" freeze "$out" --builds "$builds" --pairs "$pairs"
# These two steps make paid requests.
python3 "$tools/campaign.py" infer "$out"
python3 "$tools/campaign.py" review "$out"
python3 "$tools/campaign.py" score "$out"
```

Score exact source location, candidate status and restoration of the original file bytes separately. Score only after all tasks have been attempted. Alternative correct edits may fail byte comparison. Runtime validation requires a reviewed build, replay, independent inputs, regression and semantic review. Report rejected patches, abstentions and infrastructure failures separately. Never equate exact source restoration, a positive model review or a zero exit status alone with a validated repair.
