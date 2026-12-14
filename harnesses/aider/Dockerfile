FROM hlab-harness-base:1
ARG HARNESS_VERSION
RUN pip install --user --no-cache-dir "aider-chat==${HARNESS_VERSION}"
ENV PATH="/home/agent/.local/bin:${PATH}" LITELLM_LOCAL_MODEL_COST_MAP=True AIDER_CHECK_UPDATE=false
# pre-download tree-sitter / tiktoken assets while we still have network
RUN mkdir -p /tmp/warm && cd /tmp/warm && git init -q && echo "x = 1" > a.py && git add a.py && git commit -qm init \
    && (aider --help > /dev/null) \
    && python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')" || true
