#!/bin/sh
# Start LiteLLM (internal :4001) and the hlab front proxy (:4000).
set -e
litellm --config /config/litellm.yaml --port 4001 --host 127.0.0.1 > /logs/_litellm.log 2>&1 &
exec uvicorn hlab_front:app --host 0.0.0.0 --port 4000 --app-dir /app --log-level warning
