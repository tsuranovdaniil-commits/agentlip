#!/bin/bash
set -e

SCREEN_SIZE="${BROWSER_SCREEN:-1440x900x24}"
DISPLAY_NUM="${DISPLAY_NUM:-99}"
export DISPLAY=":${DISPLAY_NUM}"

echo "[browser] запуск виртуального экрана ${SCREEN_SIZE} на дисплее ${DISPLAY}"
Xvfb "${DISPLAY}" -screen 0 "${SCREEN_SIZE}" -nolisten tcp &
sleep 2

# Экран отдается только внутрь контейнера, наружу его публикует noVNC.
echo "[browser] запуск x11vnc"
x11vnc -display "${DISPLAY}" -forever -shared -rfbport 5900 -nopw -quiet -bg

echo "[browser] запуск noVNC на порту 6080"
websockify --web=/usr/share/novnc 6080 localhost:5900 &

echo "[browser] запуск службы управления"
exec python -m browser serve
