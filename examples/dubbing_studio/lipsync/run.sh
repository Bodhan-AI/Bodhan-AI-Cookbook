#!/bin/bash
# What this file does, in plain English
#
# This wrapper script launches one visual / lip-sync step (`faces`, `prepass`, `worker`, or `syncscore`) as an
# isolated subprocess inside the LatentSync virtual environment (`$LATENTSYNC_DIR/venv`, default `third_party/latentsync/venv`),
# pinned to a qualified GPU and jailed inside a hard system RAM limit (`systemd-run --user --scope`).
#
# How the script works and why:
# 1. Separate venv (`VENV`): InsightFace, ONNX Runtime, PySceneDetect, DeepCache, and LatentSync have dependencies
#    that differ from the main FastAPI backend's `venv`, so `studio._lipsync_proc` invokes them through this script.
# 2. GPU selection (`BUSY` and `nvidia-smi` loop): Queries `nvidia-smi --query-compute-apps=pid,gpu_bus_id` and
#    ignores `$PPID` (the app's own FastAPI backend process, which is allowed to share its GPU if no dedicated idle
#    GPU is available), then picks the first GPU with no other compute processes and at least 8000 MB (`8 GB`) of
#    free VRAM. If no GPU qualifies, it exits with code 1 rather than crashing mid-inference with CUDA OOM.
# 3. Hard RAM cap (`systemd-run --user --scope -p MemoryMax="$MEM_MAX" -p MemorySwapMax=0`): Caps anonymous + page
#    cache memory at `LIPSYNC_MEM_MAX` (default `12G`) with swap disabled. If a pathological video causes a memory
#    spike, the Linux kernel OOM-kills only this transient systemd scope (`signal 9`, which `studio._lipsync_proc`
#    reports cleanly) instead of hanging the host machine or killing the main FastAPI server.

# Run one lip-sync step for one run, with a hard RAM cap and only a free GPU.
#   lipsync/run.sh faces <run dir> [video name]    (at diarization, see faces.py)
#   lipsync/run.sh prepass <run dir> [--debug]
#   lipsync/run.sh worker <run dir> [--only 0,3]
#   lipsync/run.sh syncscore <run dir>
# RAM: a systemd scope with MemoryMax (the kernel kills the job, not the machine, if it's exceeded).
# GPU: the first one with no compute processes on it (other than the app's backend) and at least 8 GB free; refuses to start otherwise.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
# LatentSync, Light-ASD and their venv (setup.sh builds them here); override with LATENTSYNC_DIR
export LATENTSYNC_DIR=${LATENTSYNC_DIR:-$(cd "$HERE/.." && pwd)/third_party/latentsync}
VENV=$LATENTSYNC_DIR/venv
MEM_MAX=${LIPSYNC_MEM_MAX:-12G}
STEP=$1
shift
[ -f "$HERE/$STEP.py" ] || { echo "unknown step: $STEP" >&2; exit 2; }

# started from the app, the environment may lack the user's systemd bus
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}

# the app's own backend (our parent process) doesn't count as busy: lip-sync may share its GPU
BUSY=$(nvidia-smi --query-compute-apps=pid,gpu_bus_id --format=csv,noheader | awk -F', ' -v me="$PPID" '$1 != me {print $2}' | sort -u)
GPU=""
while IFS=', ' read -r idx bus free; do
  if ! grep -qiF "$bus" <<<"$BUSY" && [ "$free" -ge 8000 ]; then GPU=$idx; break; fi
done < <(nvidia-smi --query-gpu=index,pci.bus_id,memory.free --format=csv,noheader,nounits)
[ -n "$GPU" ] || { echo "no free GPU (every GPU has other processes or < 8 GB free)" >&2; exit 1; }
echo "$STEP: GPU $GPU, RAM cap $MEM_MAX" >&2

# no user systemd (e.g. in a container): run without the RAM cap; give the container a memory limit instead
CAP=(systemd-run --user --scope --quiet -p MemoryMax="$MEM_MAX" -p MemorySwapMax=0)
if ! systemd-run --user --scope --quiet true 2>/dev/null; then
  CAP=(); echo "$STEP: systemd-run --user unavailable, no RAM cap" >&2
fi
TIME=(/usr/bin/time -v); [ -x /usr/bin/time ] || TIME=()

exec "${CAP[@]}" \
  env PATH="$VENV/bin:$PATH" CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$GPU" HF_HUB_OFFLINE=1 \
  "${TIME[@]}" "$VENV/bin/python" "$HERE/$STEP.py" "$@"
