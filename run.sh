#!/bin/bash
# Monitor Control Remote Server
cd "$(dirname "$0")"

# Kill previous instances if they exist
pkill -f server.py 2>/dev/null

echo "Starting Monitor Remote Control Server..."
python3 server.py
