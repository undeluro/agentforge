FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

# The runtime lives in its own environment: the project's packages can never replace its code.
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/agentforge \
    && /opt/agentforge/bin/pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY agentforge /opt/agentforge/lib/python3.12/site-packages/agentforge

RUN useradd --uid 10001 --user-group --create-home agent \
    && mkdir /work \
    && chown agent:agent /work
ENV HOME=/home/agent PATH=/home/agent/.local/bin:/usr/local/bin:/usr/bin:/bin \
    PIP_USER=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
USER 10001:10001
ENTRYPOINT ["/opt/agentforge/bin/python", "-I", "-m", "agentforge.agent", "/work"]
