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

A central abre só neste computador, em `http://central.localhost:3010`. O link do ngrok mostra um cliente por vez: crie
o cliente na central com um domínio como `chesshall.localhost`, ponha o mesmo domínio em `TENANT` e repita o `up -d`.
O link passa a ter a marca dele e recusa os outros acessos, inclusive o da central. Se mudar o domínio na central, mude
também em `TENANT`.

Desligar o link: troque o final por `stop`. Religar: `up -d`. Apagar tudo, inclusive os dados do teste: `down -v`.

- O link muda a cada vez que o ngrok é religado: mande o novo ao cliente.
- O link só funciona com o computador ligado, sem suspender, e o Docker aberto.
- No plano gratuito, o ngrok mostra um aviso antes da primeira visita: basta clicar em "Visit Site".
- Quem tem o link chega à tela de login. Use senhas fortes e desligue quando o teste acabar.

## Servidor próprio (VPS com Ubuntu)

1. Aponte o domínio da central (registro A, e outro para o `www`) para o IP do servidor.
2. Entre por chave SSH, desative o login por senha e ligue as atualizações automáticas (`unattended-upgrades`).
3. No firewall, libere só 22, 80 e 443. Portas publicadas pelo Docker ignoram o `ufw`: por isso o compose só
   publica 80 e 443, e o banco fica preso a `127.0.0.1`.
4. Instale o Docker, clone os dois repositórios lado a lado e rode, dentro do `gym-back`:

```bash
cp .env.prod.example .env.prod && chmod 600 .env.prod     # preencha o domínio da central e as chaves
docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.prod exec web python manage.py criar_admin --central --email voce@exemplo.com --nome "Seu Nome"
```

Entre no domínio da central e crie os clientes.

**Domínio de cada cliente:** no registro do domínio dele, crie um registro A para o IP do servidor (e outro para o
`www`, se quiser), e cadastre o domínio na central. Não precisa mexer no servidor: o certificado HTTPS sai sozinho na
primeira visita, que demora alguns segundos. Enquanto o cliente não tem domínio, use um subdomínio seu, como
`chesshall.centralgym.com`, apontado do mesmo jeito.

**Excluir um cliente** apaga os dados na hora, mas eles continuam nos backups até vencerem (`BACKUP_DIAS`).

Para atualizar: faça um backup, `git pull` nos dois
repositórios e repita o `up -d --build`, que aplica as migrações.

**DataGrip:** ative o túnel SSH com os dados do servidor e conecte em `localhost`, porta `5439`, banco e usuário
`academia`, com a `DB_PASSWORD`.

## Pagamento online (Mercado Pago)

Cada academia conecta a própria conta: Academias > ícone de cartão > Access Token de produção. Não há nada para
configurar no servidor nem no painel do Mercado Pago: o endereço de aviso vai em cada cobrança.

- Precisa de HTTPS. Sem ele, o aluno paga, mas a baixa só sai quando ele toca em "Já paguei" ou na conferência diária.
- Trocar a `SECRET_KEY` desconecta as contas: conecte de novo.
- Antes de liberar aos alunos, faça um pagamento real de valor baixo e confira a baixa.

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
