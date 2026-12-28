# Colocar no ar

O `docker-compose.prod.yml` sobe painel, API, mensalidades e banco. De fora só se chega ao painel: a API, o
Swagger e o admin do Django ficam dentro da rede do Docker. As pastas `gym-back` e `gym-painel` precisam estar
lado a lado (ou defina `PAINEL_DIR`).

## Teste do cliente, por ngrok

Roda neste computador, com um banco separado do de desenvolvimento.

```bash
cp .env.teste.example .env.teste      # preencha as chaves e o caminho do ngrok
docker compose -f docker-compose.prod.yml --env-file .env.teste up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.teste logs ngrok | grep -o "url=https.*"
docker compose -f docker-compose.prod.yml --env-file .env.teste exec web python manage.py criar_admin --central --email voce@exemplo.com --nome "Seu Nome"
```

O ngrok dá um endereço só, então o link serve um cliente por vez. Com `TENANT` vazio, entre com o acesso da
central e crie o cliente. Depois ponha o endereço dele em `TENANT` e repita o `up -d`: o link passa a mostrar a
marca dele e deixa de aceitar os outros, inclusive a central.

Desligar o link: troque o final por `stop`. Religar: `up -d`. Apagar tudo, inclusive os dados do teste: `down -v`.

- O link muda a cada vez que o ngrok é religado: mande o novo ao cliente.
- O link só funciona com o computador ligado, sem suspender, e o Docker aberto.
- No plano gratuito, o ngrok mostra um aviso antes da primeira visita: basta clicar em "Visit Site".
- Quem tem o link chega à tela de login. Use senhas fortes e desligue quando o teste acabar.

## Servidor próprio (VPS com Ubuntu)

1. Aponte `*.seudominio.com.br` (registro A, com o asterisco) para o IP do servidor. O domínio principal fica livre
   para o seu site.
2. Entre por chave SSH, desative o login por senha e ligue as atualizações automáticas (`unattended-upgrades`).
3. No firewall, libere só 22, 80 e 443. Portas publicadas pelo Docker ignoram o `ufw`: por isso o compose só
   publica 80 e 443, e o banco fica preso a `127.0.0.1`.
4. Instale o Docker, clone os dois repositórios lado a lado e rode, dentro do `gym-back`:

```bash
cp .env.prod.example .env.prod && chmod 600 .env.prod     # preencha o domínio e as chaves
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.prod exec web python manage.py criar_admin --central --email voce@exemplo.com --nome "Seu Nome"
```

Entre em `https://central.seudominio.com.br` e crie os clientes. Cada um passa a responder em
`https://endereco.seudominio.com.br`, sem mexer no servidor. O certificado HTTPS sai sozinho na primeira visita,
que demora alguns segundos. O Let's Encrypt emite até 50 certificados novos por domínio por semana.

 Para atualizar: faça um backup, `git pull` nos dois
repositórios e repita o `up -d --build`, que aplica as migrações.

**DataGrip:** ative o túnel SSH com os dados do servidor e conecte em `localhost`, porta `5439`, banco e usuário
`academia`, com a `DB_PASSWORD`.

## Backup

No servidor, uma cópia do banco e das imagens vai para `backups/` ao subir e depois a cada dia, por 14 dias.
**Copie essa pasta para fora do servidor**: se a máquina se perder, os backups vão junto.

```bash
C="docker compose -f docker-compose.prod.yml --env-file .env.prod"
$C exec backup sh /backup.sh agora                        # backup na hora
# Restaurar (substitui os dados atuais):
$C stop web mensalidades
$C exec backup pg_restore --clean --if-exists -d academia /backups/banco_DATA.dump
$C run --rm --no-deps -T --entrypoint tar web -xzf - -C /app/media < backups/imagens_DATA.tar.gz
$C start web mensalidades
```
