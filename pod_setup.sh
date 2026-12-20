#!/bin/bash
# One-shot setup on a pod started from opencfd/openfoam-default:2412 (OpenFOAM already in the image).
# Claude Code first (so the user can sign in early), then the Python stack, Chromium and ffmpeg.
set -e
export DEBIAN_FRONTEND=noninteractive
echo "STEP curl"; apt-get update -qq && apt-get install -y -qq curl ca-certificates git >/dev/null
echo "STEP claude"; curl -fsSL https://claude.ai/install.sh | bash >/dev/null 2>&1
echo "CLAUDE_READY"
echo "STEP apt"; apt-get install -y -qq python3-venv python3-pip libgl1 libxrender1 libegl1 ffmpeg >/dev/null
echo "STEP venv"; python3 -m venv /opt/venv
/opt/venv/bin/pip install -q --upgrade pip
/opt/venv/bin/pip install -q -r /root/foam-agent/requirements.txt
echo "STEP chromium"; /opt/venv/bin/playwright install --with-deps chromium >/dev/null 2>&1
echo "SETUP_DONE"
