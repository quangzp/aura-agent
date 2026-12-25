FROM --platform=linux/amd64 python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
WORKDIR /harness
COPY harness /harness/harness
RUN chmod -R a+rX /harness
