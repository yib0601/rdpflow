#!/usr/bin/env bash
# RDPFlow dev 版启动脚本：让 GUI 进程自动使用定制 floatbar 的 xfreerdp。
# main 稳定版请用 run-rdpflow.sh（原生 floatbar）。
set -euo pipefail
cd "$(dirname "$0")"
export RDPFLOW_FREERDP=/opt/freerdp-floatbar/bin/xfreerdp
exec python3 -m rdpflow "$@"
