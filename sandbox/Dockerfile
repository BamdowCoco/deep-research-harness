FROM python:3.12-slim

# 预装只读依赖：不给用户在运行时装包的机会
RUN pip install --no-cache-dir numpy==2.1.* pandas==2.2.*

RUN useradd --uid 10001 --create-home runner
WORKDIR /home/runner

COPY runner.py /opt/sandbox/runner.py

USER runner
ENTRYPOINT ["python", "/opt/sandbox/runner.py"]