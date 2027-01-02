# Second physical GPU (#321): Apple M5, Metal

Recorded 2027-01-02 on macOS 26.7.4 (25G429) with CPython 3.12. The device is
the built-in GPU of an Apple M5 Mac (10 cores, Metal 4, per
`system_profiler SPDisplaysDataType`), not the previously recorded
NVIDIA A800-SXM4-80GB.

Each revision used a separate worktree and virtual environment, installed with
`python -m pip install -c requirements/ci-constraints.txt -e ".[gpu]"`, then ran
the commands in the [reproduction template](../private-acceptance.md#second-physical-gpu-321).

| | Issue pin | Main |
| --- | --- | --- |
| SHA | `5a9af705ae53afe10b644ad393b08c7a13bc9b0e` | `8660f8f324c9529bc1686d5321b4235231610ee8` |
| Adapter | Apple M5 (IntegratedGPU) | Apple M5 (IntegratedGPU) |
| Backend | Metal | Metal |
| wgpu | 0.31.0 | 0.31.0 |
| MolCrysKit | 0.8.1.dev17 | 0.11.2 |
| Exits (capabilities / render) | 0 / 0 | 0 / 0 |
| `available`, `hardware_accelerated` | true, true | true, true |
| `actual_backend`, `fallback` | `gpu`, `null` | `gpu`, `null` |
| PNG SHA256 | `304bd2472023dc13ed5807047297092c1ee17b9160194a9b57e3092303e799ba` | `d95cf1b43570bab6041d0b015dd1d9de00ef92b18193eb157fae687ff3b441a4` |

Receipts: [issue pin capabilities](issue-pin-capabilities.json),
[issue pin render](issue-pin-render.json),
[main capabilities](main-capabilities.json), [main render](main-render.json).
Only local paths were replaced (`<repo>`, `<out>`) and the JSON re-indented.
The PNGs are not committed.

This verifies the device and no-fallback checks. It does not measure
performance or feature equivalence, and does not explain why the two PNG
hashes differ.
