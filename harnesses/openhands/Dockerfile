FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER root
RUN pip install --no-cache-dir uv==0.6.14 && apt-get update \
    && apt-get install -y --no-install-recommends tmux \
    && rm -rf /var/lib/apt/lists/*
USER agent
ENV PATH=/home/agent/.local/bin:$PATH UV_PYTHON_PREFERENCE=only-system
RUN uv tool install "openhands==${HARNESS_VERSION}" --with authlib --python 3.12 && openhands --help > /dev/null
