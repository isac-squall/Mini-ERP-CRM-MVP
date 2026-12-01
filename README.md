# Mini ERP/CRM MVP

API REST com FastAPI, interface Streamlit e banco SQL Server. O MVP cobre cadastro de clientes e produtos, criação/edição/cancelamento de pedidos, validação de dados e movimentação de estoque. Pedidos mantêm o preço praticado em cada item.

## Requisitos

- Python 3.10+
- SQL Server 2022 e Microsoft ODBC Driver 18 para SQL Server
- Para rodar os testes: `pip install -r api/requirements.txt` e `pip install pytest httpx`

## Banco de dados

Copie `.env.example` para `.env` e configure `DATABASE_URL`. O valor de exemplo usa SQL Server; para desenvolvimento rápido sem SQL Server, a API usa SQLite local quando `DATABASE_URL` não estiver definida.

Para iniciar um SQL Server local com Docker Compose, defina `MSSQL_SA_PASSWORD` no ambiente (senha forte, conforme os requisitos do SQL Server) e execute `docker compose up -d sqlserver`. Aguarde o serviço aceitar conexões antes de iniciar a API.

Exemplo de URL:

```text
mssql+pyodbc://sa:SUA_SENHA@localhost:1433/mini_erp?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes
```

O banco `mini_erp` precisa existir. As tabelas são criadas automaticamente ao iniciar a API; para produção, substitua essa inicialização por migrações versionadas.

## Executar localmente

Em um terminal:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r api/requirements.txt
uvicorn api.app.main:app --reload
```

Em outro terminal:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r frontend/requirements.txt
streamlit run frontend/app.py
```

- Interface: <http://localhost:8501>
- Swagger: <http://localhost:8000/docs>
- Verificação: <http://localhost:8000/health>

Defina `API_URL` para apontar o Streamlit a outra instância da API. Para habilitar autenticação HTTP Basic, defina **ambos** `API_USERNAME` e `API_PASSWORD`; mantenha-os fora do controle de versão. Sem essas variáveis, a API fica aberta, adequada apenas para desenvolvimento local. Em ambientes publicados, use HTTPS e credenciais fortes.

## Deploy

O Streamlit Cloud executa somente a interface. Para manter os dados online, publique a API separadamente e use um banco gerenciado; o disco local de serviços gratuitos pode ser apagado ao reiniciar. Este projeto pode usar Render Free para a API e Neon Free para o PostgreSQL. A API continua usando SQLite local quando `DATABASE_URL` não é definida.

### Publicar a API e o banco

1. Crie um projeto PostgreSQL no [Neon](https://neon.com/) e copie a connection string. O driver do projeto aceita as URLs `postgresql://` e `postgres://` e as configura para o driver psycopg.
2. No [Render](https://render.com/), crie um Blueprint a partir deste repositório. O arquivo `render.yaml` configura a API FastAPI como serviço gratuito.
3. No Render, informe a connection string do Neon para `DATABASE_URL` e defina `API_USERNAME` e `API_PASSWORD` com credenciais fortes.
4. Após o deploy, confirme que `https://SUA-API.onrender.com/health` responde com status 200.

O serviço gratuito do Render pode dormir após inatividade, e a primeira requisição pode demorar para iniciar. Os dados ficam no Neon, não no disco temporário do Render.

### Publicar a interface Streamlit

O Streamlit Cloud utiliza o `requirements.txt` da raiz do repositório. Configure:

- **Main file path:** `frontend/app.py`
- **API_URL:** URL pública da API FastAPI no Render
- **API_USERNAME** e **API_PASSWORD:** os mesmos valores configurados no serviço da API

Configure `API_URL` em **Advanced settings -> Secrets** no formato:

```toml
API_URL = "https://SUA-API.onrender.com"
API_USERNAME = "usuario"
API_PASSWORD = "senha-forte"
```

Salve as secrets e reinicie o app Streamlit. Nunca coloque credenciais no código nem envie o arquivo de secrets ao GitHub.

## Regras do MVP

- Estoque e preço não podem ser negativos; quantidade do pedido deve ser positiva.
- Criar ou editar um pedido ajusta o estoque dentro da transação e falha sem saldo suficiente.
- Cancelar um pedido devolve o estoque uma única vez. Pedidos cancelados não podem ser editados.
- Clientes com pedidos e produtos presentes no histórico não podem ser excluídos.
- SKU e e-mail (quando informado) são únicos.
- Exclusão de um pedido confirmado devolve os itens ao estoque.

## PDV

A aba **PDV** permite buscar produtos por SKU ou nome, montar um carrinho com vários itens e fechar a venda como consumidor final ou cliente cadastrado. Aceita dinheiro, crédito, débito, PIX ou voucher; para dinheiro, valida o valor recebido e calcula o troco. A finalização registra a venda no histórico e baixa o estoque. O endpoint `POST /pos/checkout` é a interface de checkout da API; `GET /pos/sales` lista as vendas do PDV.

Ao iniciar, a API adiciona às tabelas de pedidos existentes as colunas de data e pagamento do PDV, sem remover os pedidos já cadastrados.

## Conciliação de PDV e pagamentos

A aba **Conciliação PDV** aceita dois arquivos CSV (UTF-8 ou UTF-8 com BOM; separados por vírgula ou ponto e vírgula; limite de 10 MB por arquivo). Os campos obrigatórios são:

- PDV: `date,operator,payment_method,amount`
- Extrato: `date,operator,payment_method,gross_amount,fee,net_amount`

Datas aceitas: `AAAA-MM-DD` ou `DD/MM/AAAA`. Valores aceitam ponto ou vírgula decimal (em CSV separado por vírgula, coloque entre aspas valores que usem vírgula decimal). Cada linha do extrato deve satisfazer `gross_amount = fee + net_amount`, com tolerância de um centavo. Linhas repetidas são somadas. A comparação usa igualdade exata da data, operadora e forma de pagamento; portanto, ajuste os arquivos à mesma data de referência antes de importar.

O relatório marca grupos sem venda, sem recebimento ou com divergência do valor bruto, mostra taxas e valor líquido e oferece exportação Excel com abas de resumo, conciliação e pendências. O histórico fica salvo no banco configurado.

## Testes

```powershell
pip install pytest httpx
pytest -q
```
