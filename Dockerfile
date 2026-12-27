FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
# A chave serve só para o collectstatic rodar aqui: não fica na imagem
RUN SECRET_KEY=somente-para-o-build python manage.py collectstatic --noinput \
    && sed -i 's/\r$//' docker-entrypoint.sh \
    && useradd --uid 1000 --no-create-home app \
    && mkdir -p /app/media && chown app:app /app/media

USER app
EXPOSE 8000
ENTRYPOINT ["sh", "/app/docker-entrypoint.sh"]
CMD ["web"]
