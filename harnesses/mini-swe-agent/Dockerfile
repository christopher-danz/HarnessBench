FROM hlab-harness-base:1
ARG HARNESS_VERSION
RUN pip install --user --no-cache-dir "mini-swe-agent==${HARNESS_VERSION}"
ENV PATH="/home/agent/.local/bin:${PATH}" MSWEA_CONFIGURED=true LITELLM_LOCAL_MODEL_COST_MAP=True
