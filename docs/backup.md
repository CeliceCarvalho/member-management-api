# Backup do banco e das fotos

Execute na VM, com os containers `api` e `db` ativos. Usa o PostgreSQL 16
do container e o SDK OCI ja instalado na API. Nao exige outro servico permanente,
rebuild da API ou instalacao do OCI CLI.

## Destino e permissoes

Destino: `members-data-backup`, no mesmo namespace do bucket de fotos.
Por padrao, usa a regiao `OCI_REGION` da API (atualmente `sa-saopaulo-1`).
O bucket deve existir, ser **privado** (`NoPublicAccess`) e ter tier **Standard**.
O script verifica essas propriedades e nao cria buckets nem altera permissoes.

O instance principal da VM, usado tambem no upload de fotos, precisa de:

- Leitura e listagem dos objetos `members/` no bucket de fotos.
- Leitura dos metadados do bucket de backup e criacao de objetos nesse bucket.

Restrinja a politica IAM ao grupo dinamico da VM e aos respectivos buckets.
Nenhuma chave de acesso ou senha adicional e armazenada pelos scripts.

## Executar

Copie a pasta `scripts` deste repositorio para a mesma pasta na VM e execute:

```bash
cd ~/projects/member-management-api
bash scripts/backup.sh members-data-backup
```

Se o bucket de destino estiver em outra regiao, informe-a como segundo argumento:

```bash
bash scripts/backup.sh members-data-backup sa-saopaulo-1
```

O script captura o inventario das fotos, gera um dump consistente do banco,
verifica a leitura de todo o arquivo com `pg_restore` e envia banco e fotos.
Se uma foto mudar ou desaparecer durante a operacao, o backup falha; execute
novamente em um periodo com menos alteracoes. Dados e fotos sao processados em
arquivos temporarios, sem carregar o backup inteiro na memoria. Reserve espaco
temporario para aproximadamente duas vezes o tamanho comprimido do banco e
a maior foto. Os arquivos temporarios sao removidos ao terminar normalmente
ou quando uma etapa falha.

Cada execucao gera um prefixo unico:

```text
member-management/DATA-IDENTIFICADOR/
  database.dump
  photos/members/...
  COMPLETE.json
```

Considere um backup concluido **somente se houver `COMPLETE.json`**. Esse arquivo
contem origem, datas UTC, nomes, tamanhos e SHA-256 dos arquivos. Uma falha pode
deixar objetos parciais no destino, sem esse marcador. Nenhum backup anterior e
sobrescrito ou apagado. Nao ha agendamento ou retencao automatica nesta implementacao.

Inclui esquema, dados e sequencias do banco configurado em `POSTGRES_DB`, e todos
os objetos `members/` do bucket de fotos. Nao inclui roles globais do PostgreSQL,
credenciais, configuracao da VM ou imagens de URLs externas.

## Conferir uma restauracao

Baixe `COMPLETE.json` e `database.dump` do mesmo prefixo pelo Console da Oracle.
Compare `sha256sum database.dump` com o SHA-256 correspondente no manifesto.
Para testar, restaure em **um banco novo**, sem sobrescrever o banco do projeto:

```bash
docker compose exec -T db createdb -U member_management member_management_restore
docker compose exec -T db pg_restore --exit-on-error --single-transaction --no-owner --no-acl -U member_management -d member_management_restore < database.dump
docker compose exec -T db psql -U member_management -d member_management_restore -c 'SELECT count(*) FROM members;'
```

Se o banco de teste ja existir, escolha outro nome. Confira tambem grupos,
eventos e presencas antes de planejar a substituicao do banco de producao.

Para recuperar fotos, confira os hashes do manifesto e restaure cada objeto
`photos/members/NOME` como `members/NOME` no bucket de origem indicado no manifesto.
Preserve os nomes e a configuracao de acesso original para manter as URLs do banco.
O teste de restauracao nao altera automaticamente o banco nem o bucket de producao.

Referencias: [pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html),
[pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html),
[SDK OCI Object Storage](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/object_storage/client/oci.object_storage.ObjectStorageClient.html).
