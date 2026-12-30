# gym-back

API de gestão de academias de luta: academias, funcionários com permissões, alunos, modalidades e
turmas, produtos, vendas e financeiro. Django 5.2, Django REST Framework e PostgreSQL.

## Rodar com Docker

```bash
cp .env.example .env            # preencha SECRET_KEY e DB_PASSWORD
docker compose up -d --build    # sobe tudo e aplica as migrações
docker compose exec web python manage.py criar_admin --central --email voce@exemplo.com --nome "Seu Nome"
```

| Contêiner | Função |
|---|---|
| `academia_web` | API em http://localhost:8000 |
| `academia_db` | PostgreSQL 15, em `localhost:5438` só para este computador |
| `academia_mensalidades` | Gera as mensalidades do mês, uma vez por dia |
| `academia_nginx` | Opcional: `docker compose --profile nginx up -d` |

Para abrir o banco no DataGrip: host `localhost`, porta `5438`, e `DB_NAME`, `DB_USER` e `DB_PASSWORD`
do `.env`. A senha só vale na criação do banco: mudar o `.env` depois não muda a senha dele.

Depois de alterar o código, repita `docker compose up -d --build`. `docker compose down` desliga e
mantém os dados; com `-v`, apaga banco e imagens.

Para produção ou para mostrar ao cliente por ngrok, veja [PRODUCAO.md](PRODUCAO.md).

Documentação interativa em `/swagger/`. Testes: `python manage.py test --settings=core.settings_test`
(usa SQLite; com `TEST_DB=postgres`, usa o banco do `.env` e inclui os testes de concorrência).

## Quem acessa o quê

| Nível | Acesso |
|---|---|
| `platform` | Painel central: cria, edita, suspende e exclui clientes. Vê totais, nunca os dados deles. Criado só pelo comando `criar_admin --central` |
| `admin` | Tudo, somente nas academias do próprio cliente. Criado pela central |
| `personal` | Funcionário: só a academia em que está alocado e só as permissões recebidas |
| `client` | Aluno: não acessa as rotas de gestão |

### Clientes (whitelabel)

Cada cliente (`tenants.Tenant`) tem endereço, logo, cor, administradores e dados próprios. `Company`, `Role`,
`Category` e `User` guardam o `tenant_id`; o resto pertence a uma academia. O painel manda no cabeçalho
`X-Tenant` o domínio do cliente (ou `central`), e a API recusa login e sessão de quem é de outro. Os dados
sempre vêm do vínculo do usuário, nunca do cabeçalho. Suspender um cliente corta o acesso na hora; não há exclusão.
O e-mail de login é único na plataforma inteira.

Permissões têm o formato `area.acao`. Lista completa em `GET /api/permissions/`.

| Área | Ações |
|---|---|
| `funcionarios`, `alunos`, `modalidades`, `produtos`, `vendas`, `financeiro` | `ver`, `criar`, `editar`, `excluir` |
| `academias` | `ver`, `editar` |
| `estoque` | `ver`, `criar` |
| `relatorios` | `ver` |

Um funcionário não concede permissão que não tem, nem altera o próprio cadastro ou o de quem tem mais.

## Rotas (`/api`)

| Rota | Uso |
|---|---|
| `POST /auth/login/`, `/auth/refresh/`, `/auth/logout/`, `/auth/change-password/`, `GET /auth/me/` | Sessão. O login recebe `login` (usuário ou e-mail) e `password`. Login e `me` devolvem `permissions` e `gyms` |
| `GET`/`PATCH /me/`, `GET /me/payments/`, `/me/purchases/` | Área do aluno: só o que é dele. Altera só contato e endereço |
| `POST /me/payments/{id}/checkout/`, `/sync/` | Abre a página do Mercado Pago e confere se o pagamento caiu |
| `POST /enrollments/{id}/graduate/`, `GET /students/{id}/graduations/` | Mudança de faixa (`alunos.graduar` ou `alunos.editar`) e histórico |
| `/gateway/{gym_id}/` | Só o admin: conecta a conta do Mercado Pago da academia. O token fica cifrado e nunca é devolvido |
| `/online-payments/review/` | Pagamentos online que precisam de decisão: em dobro, valor diferente, devolvidos |
| `POST /webhooks/mercadopago/{chave da academia}/` | Aviso do Mercado Pago. Só dispara a consulta da order; nada do corpo é aceito como verdade |
| `/tenants/`, `/tenants/{id}/admins/` | Só a central: clientes e os administradores deles. `DELETE` apaga tudo do cliente e exige o domínio em `confirm` |
| `GET /brand/` | Marca do cliente em `X-Tenant`, sem sessão |
| `/companies/` | Academias: CNPJ, razão social, inscrições, endereço, logo |
| `POST /uploads/` | Envia imagem (campo `file`) e devolve a `url` para `logo`, `avatar_url` ou `image_url` |
| `/staff/`, `/roles/` | Funcionários (com e-mail, senha, academia e permissões) e cargos-modelo |
| `/students/`, `/enrollments/` | Alunos e matrículas (turma, desconto, graduação, trancamento) |
| `/modalities/` | Modalidades com preço e turmas (dias, horário, professor, vagas) |
| `/categories/`, `/products/` | Tipos de produto e produtos |
| `/sales/`, `POST /sales/{id}/pay/` | Vendas. `status: "open"` deixa na conta de quem consumiu |
| `/product-transactions/` | Entradas e saídas sem venda: compra, consumo, perda, ajuste |
| `/payments/`, `POST /payments/generate/`, `/payments/{id}/pay/`, `/payments/{id}/reopen/` | Mensalidades |
| `/entries/` | Contas a pagar e a receber |
| `GET /payments/summary/`, `/payments/transactions/` | Resumo e extrato |
| `GET /reports/{financeiro,inadimplencia,vendas,estoque,alunos}/` | Relatórios. `?export=csv` ou `?export=pdf` baixa o relatório completo |
| `GET /dashboard/`, `/permissions/` | Totais e catálogo de permissões |

`/users/` é a rota antiga do painel: lista alunos e funcionários, mas só grava alunos.

Toda lista aceita `?gym_id=`. Com `?page=1&limit=20`, a resposta traz `metadata`; sem `page`, vem a
lista inteira. Vendas, financeiro e relatórios aceitam `start_date` e `end_date` (AAAA-MM-DD).

### Exemplos

```json
// POST /api/staff/
{"gym_id": 1, "full_name": "Rui", "email": "rui@exemplo.com", "password": "...",
 "job_title": "Recepção", "permissions": ["alunos.ver", "alunos.criar", "vendas.criar"]}

// POST /api/modalities/
{"gym_id": 1, "name": "Jiu-jitsu", "price": "200.00", "class_groups": [
  {"name": "Noite", "weekdays": ["seg", "qua"], "start_time": "19:00", "end_time": "20:30",
   "teacher_id": 5, "max_capacity": 20}]}

// POST /api/students/
{"gym_id": 1, "full_name": "Lia", "day_of_payment": 10, "enrollments": [
  {"modality_id": 1, "class_group_id": 1, "discount_type": "percent", "discount_value": "10",
   "graduation": "Branca"}]}

// POST /api/sales/
{"gym_id": 1, "customer_id": 12, "status": "open", "items": [{"product_id": 3, "quantity": 2}]}
```

## Regras que valem saber

- Mensalidade = preço da modalidade menos o desconto da matrícula. `generate` não duplica cobranças.
  No Docker, o contêiner `academia_mensalidades` faz isso todo dia. Fora dele, agende
  `python manage.py gerar_mensalidades`.
- Vencimento 29, 30 ou 31 cai no último dia dos meses mais curtos. Sem dia definido, vence no dia 10.
- O financeiro usa regime de caixa: conta o que foi pago, na data do pagamento.
- Estoque nunca fica negativo. Cancelar a venda devolve os itens.
- Excluir é lógico: cadastros somem das telas, cobranças e vendas ficam como canceladas.

## Publicar

1. Faça backup do banco. As migrações `gym/0011` e `gym/0012`, anteriores a esta versão, apagam as
   matrículas antigas e o vínculo do usuário com a academia em bancos que ainda não passaram por elas.
2. Gere uma `SECRET_KEY` nova: a antiga ficou exposta no histórico do Git.
3. Rode `python manage.py migrate`. A imagem só migra ao subir com `RUN_MIGRATIONS=1`, já ligado no `docker-compose.yml`.
4. Rode `criar_admin --central`. A migração transforma cada admin que já existia em um cliente, com um domínio
   provisório terminado em `.localhost`: troque-o na central. Academias sem dono
   ficam escondidas até rodar `criar_admin --cliente DOMINIO --email ... --assumir-academias`.
5. Rode `gerar_mensalidades` todo dia (ou use a mesma imagem com o comando `mensalidades`).
6. Aponte `MEDIA_ROOT` para um volume persistente, ou as imagens somem a cada publicação.
