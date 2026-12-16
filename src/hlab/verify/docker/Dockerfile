# HarnessLab verifier image: the harness base (python, pytest, git) + ruff for the
# change-quality metrics (lint errors introduced). Never used for harness runs.
FROM hlab-harness-base:1
USER root
RUN pip install --no-cache-dir ruff==0.17.7
USER agent
