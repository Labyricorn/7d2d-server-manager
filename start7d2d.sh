#!/bin/bash
SERVER_DIR="/root/.local/share/Steam/steamapps/common/7 Days to Die Dedicated Server"
cd "$SERVER_DIR"
export LD_LIBRARY_PATH="$SERVER_DIR"
exec ./7DaysToDieServer.x86_64 -logfile /root/7d2d/server.log -batchmode -nographics -dedicated -configfile=serverconfig.xml
