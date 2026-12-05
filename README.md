# Acervo Municipal

Aplicação local em **NiceGUI**, com **SQLite via SQLAlchemy ORM**, PDFs em disco e
extração contextual por um **agente Agno**, conectado à OpenRouter. Executada com **Docker Compose**.

## Iniciar

Requisitos: Docker Engine ou Docker Desktop com Docker Compose v2.

```bash
cp .env.example .env
docker compose up --build -d
```

Abra <http://localhost:8080>. Sem chave, você já pode importar, cadastrar os campos
manualmente, pesquisar, revisar e baixar os PDFs. Não há documentos fictícios
pré-cadastrados.

## Configurar a extração

O provedor é a OpenRouter. Preencha sua chave e o modelo escolhido no `.env`:

```dotenv
LLM_API_KEY=sua-chave
LLM_MODEL=identificador-do-modelo
LLM_INPUT_MODE=pdf
LLM_RESPONSE_FORMAT=json_schema
```

O agente usa o adaptador `OpenRouter` do Agno, que define o endereço da API
automaticamente. Não é necessário configurar `LLM_API_URL`; essa variável não é
mais utilizada. `LLM_MODEL` deve conter o identificador exato exibido pela
OpenRouter, no formato `provedor/modelo`. A chave continua em `LLM_API_KEY`.

- `pdf`: envia somente as duas primeiras páginas em um novo PDF como mensagem `file`, com `file_data` em base64.
  Exige suporte a esse formato no modelo escolhido via OpenRouter.
- `text`: extrai o texto das duas primeiras páginas localmente, preservando os números, e envia apenas
  esse texto. Não realiza OCR. Se alguma das páginas selecionadas não tiver texto, a extração é
  interrompida para evitar uma análise silenciosamente incompleta. O limite é de
  200 mil caracteres; o conteúdo não é truncado.
- `json_schema`: solicita resposta estruturada estrita conforme o esquema.
- `json_object`: alternativa para serviços que aceitam JSON, mas não JSON Schema.
  O esquema é incluído nas instruções e a resposta é validada pela aplicação.

Para experimentar outro modelo da OpenRouter, altere essas variáveis e recrie:

```bash
docker compose up -d --force-recreate
```

Após atualizar o código, use `docker compose up --build -d`. Configurações antigas
com nomes específicos de fornecedor não são mais lidas; preencha as variáveis
`LLM_*`. A chave fica somente no servidor. Não há conversão automática de protocolos.
O modelo utilizado é registrado nos metadados da extração para comparação técnica,
mas a interface não exibe nomes de fornecedores ou modelos.

Custos, cotas e tratamento dos dados dependem do serviço e da conta escolhidos.
A aplicação não controla o faturamento. Falhas de cota ficam disponíveis para
nova tentativa manual após esgotar até três retries automáticos (quatro chamadas
no total, contando a inicial). O SDK repete falhas de conexão, timeouts e respostas
408, 409, 429 e 5xx, conforme sua política de retry e os cabeçalhos do provedor.
Há espera entre tentativas, usando `Retry-After` quando aceito pelo SDK ou espera
progressiva. Erros permanentes, como chave inválida, normalmente não são repetidos.

O agente é criado para cada documento, com instruções de extração e
`output_schema=DocumentExtraction`. Os modelos Pydantic estão em `schemas.py`:
`DocumentFields`, `Evidence` e `DocumentExtraction`. Tanto no modo `json_schema`
quanto em `json_object`, o resultado precisa ser validado pelo Pydantic. Campos
ausentes, tipos incorretos e atributos extras são rejeitados; campos não
identificados devem ser enviados explicitamente como `null`.
Não possui ferramentas, histórico compartilhado ou telemetria do Agno. Respostas
incompletas, recusas e campos inválidos são rejeitados antes de gravar o resultado.
O transporte não segue redirecionamentos e não repete pedidos automaticamente.

## Persistência com SQLAlchemy

As consultas, inclusões e atualizações usam o modelo `Document` e sessões do
SQLAlchemy 2. Cada operação possui sua própria transação; revisões concorrentes
são verificadas atomicamente. O SQLite continua sendo o banco local.

O Alembic aplica migrações na inicialização. Bancos legados compatíveis são
reconhecidos sem reescrever registros ou PDFs; antes de migrar um acervo existente,
é criado um backup do banco em `DATA_DIR/backups/`. Estruturas desconhecidas
interrompem a inicialização para preservar os dados. Esses backups do banco não
substituem o backup conjunto de banco e PDFs descrito abaixo.

SQL específico permanece apenas na configuração do driver SQLite (`PRAGMA` e
controle de transações) e nos testes que reproduzem o banco legado. As operações
do acervo usam SQLAlchemy; a cópia consistente do banco usa a API de backup SQLite.

## Fluxo

1. Importe um ou vários PDFs (até **12 MB e 1000 páginas** por arquivo).
2. PDFs novos entram automaticamente na fila quando a IA está configurada.
3. A análise usa somente as duas primeiras páginas (ou a única página disponível).
   Sem configuração, o PDF é salvo para preenchimento manual ou extração posterior.
4. Acompanhe a situação na tabela. A fila processa um arquivo por vez e continua
   se a aba for fechada. Após concluir, reabra a revisão.
5. Compare os campos com o PDF e as evidências citadas pela IA.
6. Marque a confirmação de conferência e salve. Os campos mínimos são prefeitura,
   tipo e credor; ausências de CPF/CNPJ e data permanecem visíveis para revisão.
7. Pesquise por credor, CPF/CNPJ com ou sem pontuação, prefeitura, número, objeto ou
   nome do arquivo. Filtre por situação e período da data principal.
8. Use a lixeira de uma linha para excluir um documento, ou marque várias linhas
   e clique em **Excluir** na barra de seleção. A confirmação lista os arquivos e remove
   PDFs e cadastros. Documentos na fila ou em extração precisam terminar antes da
   exclusão. Se algum cadastro mudar após a confirmação ser aberta, o lote inteiro
   é preservado para você conferir novamente. Ao mudar filtros, somente as
   seleções que continuam nos resultados são mantidas.

Dados presentes apenas após a página 2 precisam ser preenchidos na revisão.
A extração registra as páginas analisadas e um aviso de análise limitada.

Nos processos de pagamento, o campo explícito de credor da capa tem prioridade,
inclusive quando identifica a própria prefeitura (como em folhas de pagamento).
Em capas de processos de dispensa, tipo e número principais correspondem à
dispensa, mesmo quando também constam contrato e processo administrativo.
Essas regras valem para novas extrações; cadastros anteriores não são alterados
automaticamente. Corrija-os na revisão ou exclua e importe novamente o PDF para
solicitar uma nova análise.

A identidade do cadastro segue o contexto da capa: processo de pagamento;
processo administrativo de um aditivo; dispensa; ou processo administrativo de
outros conjuntos. Documentos avulsos conservam sua própria identificação.
Contrato, licitação de origem e ordinal do aditivo não devem ser misturados com
o número principal. Uma capa de aditivo com processo administrativo identificado
é cadastrada como **Processo Administrativo**, com o número desse processo.

Além das instruções à IA, `extraction_refinements/identification.py` confere títulos explícitos na camada
de texto da primeira página e registra candidatos, regra e evidências nos metadados.
A revisão apresenta as identificações encontradas. Conflitos entre números de
mesma prioridade deixam tipo/número vazios e geram alerta. Capas sem texto legível
ou fora dos padrões reconhecidos dependem da análise visual da IA e recebem aviso
de identificação não confirmada automaticamente. Isso não equivale a OCR local
nem garante classificação correta de todos os formatos; novos modelos devem ser
avaliados com amostras e testes de regressão antes de uso em grande escala.

Datas por extenso em português (como `30 de maio de 2025` ou
`trinta de maio de dois mil e vinte e cinco`) são convertidas para `2025-05-30`.
Campos explícitos de assinatura, pagamento e vigência na capa podem recuperar
datas omitidas pela IA, preservando o trecho original como evidência. Em capas
de aditivo, a assinatura pode preencher a data principal mesmo quando o cadastro
é identificado como Processo Administrativo. Datas incompletas, impossíveis ou
conflitantes não são adivinhadas; prazos em meses não são convertidos em datas.
Quando a data principal estiver ausente, a extração também considera linhas de
local/data nas duas páginas analisadas. Uma data de DFD pode preencher o cadastro
com a natureza **Emissão do DFD (documento de apoio)** e evidência da página
correta, sem alterar o tipo/número principal nem preencher assinatura do contrato.

Duplicados são reconhecidos pelo SHA-256 do conteúdo, mesmo com outro nome.
Datas de assinatura, pagamento e vigência são distintas. O valor principal possui
uma descrição de sua natureza (mensal, total, pago etc.). Os originais não são
reescritos. A IA nunca marca um registro como revisado automaticamente.

Para evitar perda de correções, uma nova extração não sobrescreve documentos já
extraídos ou editados. Falhas de extração podem ser tentadas novamente. Duas abas
não conseguem sobrescrever silenciosamente versões diferentes do mesmo cadastro.

## Importar uma pasta inteira (inclusive subpastas)

Com o sistema atualizado e aberto (`docker compose up --build -d`) e a IA
configurada no `.env`, execute os comandos no terminal do WSL, na pasta do
projeto. O script precisa somente de Python 3, sem instalar as dependências
da aplicação no WSL:

```bash
python3 scripts/importar_pdfs.py "/caminho/para/documentos"
```

Para PDFs em uma unidade do Windows, use o caminho montado no WSL
(por exemplo, a unidade C: fica em `/mnt/c`):

```bash
python3 scripts/importar_pdfs.py "/mnt/c/Documentos do cliente"
```

Para conferir quais arquivos serão encontrados antes de enviar:

```bash
python3 scripts/importar_pdfs.py "/caminho/para/documentos" --simular
```

A busca inclui `.pdf` e `.PDF` em todas as subpastas, ignora links simbólicos e
não move nem altera os originais. Escolha a pasta que contém o acervo de origem,
evite usar a pasta de dados internos do sistema como origem.
Se usar outra porta, acrescente `--url http://127.0.0.1:PORTA`.
O script roda no WSL do cliente e acessa a aplicação local; não é necessário
montar a pasta de origem no Docker nem expor o sistema na rede.

Cada PDF novo é salvo no acervo e enviado à mesma fila sequencial da interface.
As duas primeiras páginas são enviadas à IA configurada. Duplicados por conteúdo
são ignorados, inclusive quando têm nomes diferentes. Os limites de 12 MB,
1000 páginas e ausência de senha continuam valendo. Sem configuração de IA,
os envios são recusados antes de salvar os documentos.

O terminal informa cada resultado e um resumo; erros de arquivo ou acesso não
interrompem o restante do lote. O código de saída é 1 se houver erros, ou 0 no
sucesso. `ENFILEIRADO` confirma a inclusão, não a conclusão da análise: acompanhe
o resultado na interface e mantenha o sistema em execução até terminar a fila.
O script pode terminar enquanto a aplicação continua processando.

Você pode executar novamente após uma interrupção: PDFs já cadastrados não são
reenviados à IA. Se um envio exceder o tempo limite, ele pode ter sido recebido;
a repetição será reconhecida pelo conteúdo. Falhas de extração ou documentos
interrompidos por reinício da aplicação precisam de nova tentativa pela interface.

## Dados e privacidade

O volume Docker `documents` armazena `documents.sqlite3` e `pdfs/`. O volume
persiste quando o contêiner é recriado ou após `docker compose down`.
**`docker compose down -v` apaga esse volume e os documentos.**

O upload de um PDF novo enfileira automaticamente o envio das **duas primeiras
páginas ou seu texto** à IA, quando configurada. O original completo permanece
no acervo. Duplicados não iniciam outra extração; falhas permitem tentativa manual. Consulte
as condições de privacidade do serviço antes de enviar documentos pessoais.

A chave é lida no servidor via variável de ambiente, não é enviada à interface,
não vai para SQLite e não deve ser commitada. `.env`, PDFs, dados locais e
ambientes virtuais estão ignorados pelo Git e pelo contexto de build Docker.

O Compose publica somente em `127.0.0.1`. Esta versão é para uma máquina local e
não implementa autenticação: não exponha a porta em rede pública. Execute uma
única instância apontando para o volume.

### Backup consistente

Pare a aplicação antes de copiar o banco e os PDFs em conjunto:

```bash
docker compose stop app
docker compose cp app:/app/data ./backup-acervo
docker compose start app
```

Para restaurar, com o contêiner criado e parado, copie o conteúdo do backup para
`/app/data`, preserve a propriedade do usuário UID 10001 e inicie novamente.

## Desenvolvimento e testes

```bash
docker compose run --rm --no-deps app python -m unittest discover -s tests -v
docker compose logs -f app
```

Os testes usam PDFs sintéticos e respostas simuladas; não acessam APIs de LLM nem
consomem cota. Cobrem persistência, duplicados, validação, conflitos de edição,
recuperação da fila, falhas de rede/API e interpretação da resposta estruturada.

Alternativa sem contêiner, para desenvolvimento:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Exporte LLM_API_KEY e LLM_MODEL no ambiente se desejar usar a IA.
python main.py
```

O `.env` é carregado pelo Compose; na execução direta, use variáveis de ambiente.

## Organização

- `app.py`: telas NiceGUI, consulta, revisão e acesso aos PDFs.
- `storage.py`: repositório SQLAlchemy, armazenamento de PDFs e regras de edição.
- `models.py`: modelo ORM `Document` e JSON compatível com os registros legados.
- `database.py`: engine, sessões, transações e backup do SQLite.
- `migrations/`: evolução do esquema com Alembic.
- `extract.py`: agente Agno com OpenRouter e validações de negócio.
- `extraction_refinements/`: refinamentos da extração, separados por responsabilidade:
  `identification.py` identifica o processo principal e `document_dates.py` trata datas.
- `schemas.py`: schemas Pydantic dos campos, evidências e resultado do agente.
- `service.py`: fila sequencial de extração.
- `assets/style.css`: estilos responsivos.
- `tests/`: testes sem chamadas externas.

## Limites desta primeira versão

- A extração real depende de uma chave válida e precisa ser avaliada com amostras
  representativas. JSON válido não garante informação correta.
- Evidências citadas são sugestões da IA e exigem conferência humana.
- Não há OCR local, classificação de anexos em registros separados,
  usuários/permissões ou monitoramento automático de pastas.
- PDFs acima de 12 MB precisam ser reduzidos ou divididos antes da importação.
- Datas e valores são validados; CPF/CNPJ é conferido quanto à quantidade de
  dígitos, sem consulta cadastral externa.

Referências: [NiceGUI](https://nicegui.io/documentation),
[Agno](https://docs.agno.com/reference/agents/agent) e
[SQLAlchemy](https://docs.sqlalchemy.org/en/20/orm/).

## Pasta temporária de desenvolvimento

`tmp/` contém artefatos locais de desenvolvimento, como textos e imagens de PDFs
usados em inspeções, além de arquivos de hashes para comparação de versões.
Ela é ignorada pelo Git e pelo build Docker e não é usada pela aplicação em
execução. O acervo persistente fica em `DATA_DIR` (no Docker, `/app/data`).
O recorte de duas páginas para extração é produzido em memória, sem usar `tmp/`.

## CI/CD automático

O workflow do GitHub Actions testa a imagem Docker em pushes e pull requests
para `master`. Após sucesso em um push na `master`, publica a mesma imagem em um
runner Linux x64 no computador local. O build usa cache e a imagem é publicada
no GHCR; o deploy baixa apenas as camadas ausentes pelo digest da imagem testada.
A ativação exige instalar o runner e definir
as variáveis de deploy; veja o [guia completo de CI/CD](docs/CI-CD.md).
