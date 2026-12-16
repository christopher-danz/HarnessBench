FROM hlab-harness-base:1
ARG HARNESS_VERSION
USER agent
# Official installer for the pinned release; it verifies the archive's SHA-256 and installs to ~/.local/bin.
RUN curl -fsSL "https://lumo.protondownload.com/code/${HARNESS_VERSION}/install.sh" | sh
ENV PATH=/home/agent/.local/bin:$PATH LUMO_NO_SYNC=1
RUN lumo --version
