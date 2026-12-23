FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY sabha ./sabha
COPY knowledge ./knowledge
RUN pip install --no-cache-dir .
ENV SABHA_DB=/data/sabha.db
VOLUME /data
EXPOSE 8090
CMD ["sabha", "serve", "--port", "8090"]
