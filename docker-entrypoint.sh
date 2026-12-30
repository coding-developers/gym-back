#!/bin/sh
# web: a API. mensalidades: gera as cobranças do mês, uma vez por dia, e confere os pagamentos online a cada 5 minutos. Outro comando: executa direto.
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
      # Páginas do último dia, a cada 5 minutos: a baixa não depende de o aviso do Mercado Pago chegar.
      # Boletos, que demoram mais, ficam para a conferência diária
      vez=0
      while [ "$vez" -lt 288 ]; do
        sleep 300 &
        wait $!
        python manage.py conferir_pagamentos --horas 26 > /dev/null || echo "Conferência falhou. Nova tentativa em 5 minutos."
        vez=$((vez + 1))
      done
    done
    ;;
  *)
    exec "$@"
    ;;
esac
