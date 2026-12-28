#!/bin/sh
# web: a API. mensalidades: gera as cobranças do mês, uma vez por dia. Outro comando: executa direto.
set -e

case "$1" in
  web)
    # Ligado no docker-compose. Em produção, faça backup e migre antes de ligar.
    if [ "$RUN_MIGRATIONS" = "1" ]; then
      python manage.py migrate --noinput
    fi
    python manage.py create_superuser
    exec gunicorn core.wsgi:application --bind "0.0.0.0:$PORT" --workers "${WEB_CONCURRENCY:-3}" \
      --timeout 120 --worker-tmp-dir /dev/shm --access-logfile -
    ;;
  mensalidades)
    while true; do
      python manage.py gerar_mensalidades || echo "Falhou agora. Nova tentativa amanhã."
      python manage.py conferir_pagamentos || echo "Conferência falhou. Nova tentativa amanhã."
      sleep 86400 &
      wait $!
    done
    ;;
  *)
    exec "$@"
    ;;
esac
