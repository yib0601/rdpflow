#!/usr/bin/env bash
# RDPFlow dev 版启动脚本（main 稳定版用 run-rdpflow.sh）。
#
# 定制 floatbar 的 xfreerdp 由 find_freerdp() 自动探测 /opt/freerdp-floatbar，
# 这个脚本内不再设 RDPFLOW_FREERDP —— 装了 rdpflow-freerdp-floatbar 就该生效，
# 环境变量只留给"临时绕开自动探测"的场景。
set -euo pipefail
cd "$(dirname "$0")"
exec python3 -m rdpflow "$@"
