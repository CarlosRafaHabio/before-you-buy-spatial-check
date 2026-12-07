#!/usr/bin/env bash
# Environment check for the Chronos-3 Mini lab: hardware, Python, and reachability of the hosts the lab needs.
# Read-only: changes nothing. Usage: bash env_check.sh [PYTHON]
PY=${1:-python3}
echo "== date: $(date -u +%FT%TZ)"
echo "== python: $($PY --version 2>&1) ($(command -v $PY))"
echo "== cpu: $(nproc) x $(lscpu | sed -n 's/^Model name: *//p')"
lscpu | grep -o -w -E 'avx2|avx512f|amx_tile|avx512_bf16' | sort -u | tr '\n' ' '; echo
echo "== ram: $(free -h | awk '/Mem:/{print $2" total, "$7" available"}')"
echo "== disk (cwd): $(df -h . | awk 'NR==2{print $4" free of "$2}')"
if command -v nvidia-smi >/dev/null; then nvidia-smi --query-gpu=name,memory.total --format=csv,noheader; else echo "== gpu: none (nvidia-smi absent)"; fi
echo "== proxy: HTTPS_PROXY=${HTTPS_PROXY:-unset}"
for u in https://pypi.org/simple/chronos-forecasting/ \
         https://huggingface.co/api/models/amazon/chronos-3-mini \
         https://cas-bridge.xethub.hf.co https://cdn-lfs.huggingface.co \
         https://raw.githubusercontent.com/amazon-science/chronos-forecasting/e92ce1f306e69c4a2f734057178dc33b7d11e218/pyproject.toml \
         https://download.pytorch.org/whl/cpu/; do
  code=$(curl -s -o /dev/null -w "%{http_code}" --max-time 15 "$u")
  echo "   $code  $u"
done
