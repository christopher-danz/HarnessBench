# Common base for all HarnessLab harness images: non-root user, /workspace, basic tools.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
        git bash curl ca-certificates procps less patch \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest==8.4.2
RUN useradd -m -u 1000 -s /bin/bash agent \
    && mkdir -p /workspace /hlab/artifacts \
    && chown -R agent:agent /workspace /hlab
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
USER agent
WORKDIR /workspace
RUN git config --global user.email agent@hlab.local && git config --global user.name hlab-agent \
    && git config --global --add safe.directory '*'
CMD ["sleep", "infinity"]
