#!/bin/sh
# Copia o banco e as imagens para ./backups uma vez por dia e apaga as cópias antigas.
umask 077
while true; do
  dia=$(date +%Y-%m-%d_%H%M)
  # O nome final só aparece se a cópia terminou: arquivo .parcial é cópia interrompida
  if pg_dump -Fc -f "/backups/.parcial" && mv /backups/.parcial "/backups/banco_$dia.dump" \
    && tar -czf /backups/.parcial -C /media . && mv /backups/.parcial "/backups/imagens_$dia.tar.gz"; then
    echo "Backup $dia concluído."
    find /backups -maxdepth 1 \( -name 'banco_*.dump' -o -name 'imagens_*.tar.gz' \) -mtime "+$DIAS" -delete
    espera=86400
  else
    echo "Backup $dia FALHOU. Nova tentativa em 1 hora." >&2
    espera=3600
  fi
  [ "$1" = "agora" ] && exit
  sleep "$espera" &
  wait $!
done
