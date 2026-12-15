# Repeated execution cost of the scalar comparison change

The inputs of this experiment are the R12 and R13 archived simulators and the same reference, application list and driver. Use Python 3.12 on the lab Linux system with 128 physical CPU cores on two sockets. The task runner restricts the worker's affinity to 10 distinct primary threads and child processes inherit it. The control and two GVM configurations have the same seed within a case and use the six permutations once each. No pinned CPU was reserved exclusively from other users. The design includes five workloads, two cache policies and six blocks of three executions each.

Source the repository's env.sh and use a fresh output path. Use --smoke for an initial matadd test. The primary run writes logs to the archive directly. The repeat restricts concurrency from 12 to 6 CPU groups and temporarily writes logs to a fresh private tmpfs directory. The repeat archive is copied and verified before its temporary folder is removed. This changes several conditions simultaneously. Do not treat a between-batch contrast as an isolated I/O experiment.

```sh
python3 run.py "$PRIMARY" --csv "$A/balanced.csv"
python3 repeat.py "$REPEAT" --csv "$A/repeat.csv"
python3 run.py "$PRIMARY" --verify --csv "$WORK/balanced.csv"
python3 run.py "$REPEAT" --verify --csv "$WORK/repeat.csv"
python3 report.py "$WORK/balanced.csv"
python3 report.py "$WORK/repeat.csv"
```

Within each block compute R13 relative to RTL and to R12 before taking the median of six ratios. Retain all points, including timeouts, errors and unusually long runs. A failed run prevents a clean aggregate. The execute phase includes application startup, runtime compilation, simulation, memory and diagnostic output. CPU and peak RSS use the upstream process summary including compile and execute. RTL and GVM may have different simulated cycle counts. The R12 and R13 GVM results are required to have identical active cycles and a difference of 408 comparisons for heartwall_1, zero elsewhere. The original script hashes in plan.json and actual log hashes in run.json support a read-only replay.
