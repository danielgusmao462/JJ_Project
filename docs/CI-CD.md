# CI/CD no computador local

O workflow `.github/workflows/ci-cd.yml` executa CI em máquinas do GitHub e CD
em um runner Linux x64 instalado no computador que executará a aplicação.
Não há push ou deploy causado apenas por salvar esses arquivos localmente.

## Fluxo automático

1. Um push na `master` inicia o workflow. Pull requests para `master` executam
   somente CI. O botão **Run workflow** permite executar novamente; só a
   `master` pode publicar.
2. O GitHub constrói o Dockerfile (Python 3.12 e dependências fixadas).
3. Executa `unittest discover` dentro da imagem, incluindo testes de banco,
   extração simulada e HTTP da interface. Não usa chave real nem consome IA.
4. Se passar, exporta a imagem como artefato identificado pelo SHA do commit,
   retido por três dias. Não é necessário configurar Docker Hub ou GHCR.
5. O runner local baixa a imagem dessa execução e a carrega no Docker.
6. O script de deploy usa o `.env` local e o nome do projeto Compose configurado.
   Atualiza o serviço `app`, sem reconstruir a imagem, e espera até 180 segundos
   pela saúde do container. O Dockerfile verifica `/health`.

Falhas no build ou nos testes impedem o deploy. Falha de saúde marca a execução
como falha; não há rollback automático. A versão antiga pode já ter sido
substituída nesse ponto. Pode ocorrer uma breve interrupção durante a atualização.
Não há garantia de disponibilidade da IA: `/health` verifica a aplicação.

## Preparação única do computador

Use Linux x64, Docker Engine e Docker Compose com suporte a `up --wait`.
O usuário do runner precisa conseguir executar `docker info` e `docker compose
version` sem interação. Acesso ao Docker dá privilégios elevados sobre a máquina.

No GitHub, abra **Settings → Actions → Runners → New self-hosted runner**.
Escolha Linux x64 e siga os comandos gerados pelo próprio GitHub; eles incluem
um token temporário de registro. Instale em uma pasta própria, fora do projeto
(e fora da pasta que contém o `.env`), e atribua a etiqueta adicional
`jj-project-deploy` durante a configuração. O runner também precisa das etiquetas
padrão `self-hosted`, `Linux` e `X64`.

Para execução contínua, instale e inicie o serviço conforme as instruções do
runner (`svc.sh` em Linux com systemd). Confirme no GitHub que ele está **Idle**.
O computador deve estar ligado, conectado à internet, com Docker e runner ativos.
Se estiver desligado, o deploy fica aguardando um runner e pode expirar. Se o
artefato já expirou, execute novamente o workflow para gerar outro.

O runner faz conexão de saída com o GitHub; não é necessário abrir uma porta de
entrada na internet. A aplicação continua acessível apenas no próprio computador
em `http://127.0.0.1:8080`, salvo alteração de porta no `.env`.

## Variáveis do repositório

Em **Settings → Secrets and variables → Actions → Variables**, crie:

| Nome | Valor |
| --- | --- |
| `DEPLOY_ENV_FILE` | Caminho absoluto do `.env` no computador do runner, por exemplo `/home/danielgusmao/Documentos/Projects/JJ_Project_2/.env` |
| `DEPLOY_PROJECT_NAME` | Nome exato do projeto Compose que já usa o volume atual |

Essas variáveis guardam caminho e nome, não a chave de IA. A chave continua no
arquivo `.env`, legível pelo usuário do runner e fora da pasta de checkout dele.
Não coloque o conteúdo do `.env` em variáveis públicas, commits ou logs.

Descubra o nome atual antes de configurar:

```bash
docker compose ls
docker ps --format '{{.Names}}: {{.Label "com.docker.compose.project"}}'
```

Não adivinhe o nome: trocar o projeto muda o volume padrão para
`<nome-do-projeto>_documents`, fazendo parecer que os dados desapareceram, e pode
causar conflito de porta com o container antigo. Para instalação nova, escolha
um nome fixo como `jj-project`. Para instalação existente, mantenha o nome atual.

O workflow não executa `down -v` nem remove volumes. O banco e os PDFs permanecem
no volume `documents`. Migrações existentes são executadas pela aplicação na
inicialização; faça backup do acervo antes da primeira publicação automatizada.
Preservar o volume não substitui uma política de backups.

## Ativação e acompanhamento

Depois da preparação, envie o commit da configuração ao GitHub quando desejar.
O próximo push na `master` dispara testes e publicação automaticamente, sem botão
de aprovação. Em **Actions → CI/CD**, acompanhe os jobs **Testes e imagem Docker**
e **Publicar no computador**. Deploys são serializados, sem cancelar um deploy em
andamento; execuções pendentes podem ser substituídas pela mais recente.

Restrinja quem pode alterar a `master` e os workflows. Pull requests deste fluxo
usam runners do GitHub, mas isso não isola completamente um runner persistente:
quem puder modificar workflows pode tentar executar comandos nele. O GitHub
recomenda evitar runners próprios em repositórios públicos. Prefira repositório
privado com colaboradores confiáveis ou um computador/VM dedicado ao deploy.

Para suspender publicações, desative o workflow no GitHub (também suspende seu CI)
ou pare o serviço do runner. Parar o runner não desliga o container da aplicação.

## Falhas e recuperação

- **CI vermelho:** abra o passo que falhou; a versão em uso não foi atualizada.
- **Deploy aguardando:** confira se o runner está online e possui a etiqueta correta.
- **Configuração ausente:** confira as duas variáveis e as permissões do `.env`.
- **Deploy sem saúde:** confira localmente `docker ps` e os logs do container.
  Logs do provedor podem conter conteúdo de documentos; não os publique sem revisão.
- **Retornar a uma versão anterior:** reverta o commit problemático e faça um novo
  push. Isso passa novamente pelo CI. Mudanças no banco podem exigir restauração
  de backup; reverter código não desfaz migrações automaticamente.

Não há instalação automática do runner nem alteração de configurações da sua
conta GitHub por esses arquivos. O pipeline só funciona integralmente após a
preparação acima.

## Referências

- [Runners próprios](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/use-in-a-workflow)
- [Segurança de runners](https://docs.github.com/en/actions/reference/security/secure-use)
- [Docker Compose up e espera pela saúde](https://docs.docker.com/reference/cli/docker/compose/up/)
