# HarnessLab model gateway: LiteLLM proxy behind the hlab front proxy
# (attribution, budgets, fault injection, JSONL trajectory logging).
FROM python:3.12-slim
ARG LITELLM_VERSION=1.113.4
RUN pip install --no-cache-dir "litellm[proxy]==${LITELLM_VERSION}"
ENV LITELLM_VERSION=${LITELLM_VERSION} PYTHONUNBUFFERED=1
WORKDIR /app
COPY hlab_front.py /app/hlab_front.py
COPY hlab_sink.py /app/hlab_sink.py
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh
EXPOSE 4000 53/udp 80 443 8080
ENTRYPOINT ["/app/entrypoint.sh"]
