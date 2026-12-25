FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

COPY proxy.py /proxy.py
USER 10002:10002
ENTRYPOINT ["python", "-I", "/proxy.py"]
