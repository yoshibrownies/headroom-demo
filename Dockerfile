# Headroom demo Space: made-up data only, no secrets, runs as a normal user (Hugging Face uses id 1000).
FROM python:3.13-slim

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user src ./src
COPY --chown=user skills ./skills
ENV PYTHONPATH=/home/user/app/src HEADROOM_DEMO=1

EXPOSE 7860
CMD ["python", "-m", "headroom", "demo", "--host", "0.0.0.0", "--port", "7860", "--allow-host", "*.hf.space", "--behind-proxy", "--no-browser"]
