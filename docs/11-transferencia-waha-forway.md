# Transferência da conexão comercial #6 da Forway

Procedimento para a empresa 1, conexão **WhatsApp - Paulo** e especialista 6. A origem é `orion-waha:piloto_b:default`, NOWEB, porta 3002. O destino é `orion-waha:piloto_a:default`, WEBJS, porta 3001. O cadastro de teste #7 só pode ser removido se estiver vazio e as duas reservas ainda corresponderem ao inventário.

## Antes da janela

Para usar o congelamento, instale a [migração e os serviços em duas etapas](#instalação-e-isolamento-dos-webhooks) antes da transferência.

1. Confirme a autorização para a janela e defina quem controla WAHA, webhooks, fila de entrada e PostgreSQL. Reserve interlocutores e um grupo controlado para homologação. Qualquer envio real de teste requer autorização explícita.
2. Confirme a versão e a edição do WEBJS na VPS, o alias em `config.metadata.orionSessao` e a autenticação HMAC de cada rota `/webhook/waha/piloto_a` e `/webhook/waha/piloto_b`. O nome físico `default` é compartilhado entre as instâncias e não identifica a origem. Preserve o armazenamento próprio do piloto B para reversão. Confirme A em `SCAN_QR_CODE` sem conta pareada e valide que B pertence à conta autorizada da #6.
3. Confirme a cópia restaurada em PostgreSQL temporário informada pela operação em `/opt/orion-backups/pre_troca_webjs_20261202_022331/banco.dump`. Registre a referência do backup e faça um novo ponto de segurança se a base tiver avançado. As 72 conversas e 6.293 mensagens são a referência do backup.
4. Revise os escopos por alias. Exclua A de `ORION_WAHA_CATALOGO_COMERCIAL` e `ORION_WAHA_PAREAMENTO_CONTATOS` durante a prova, quando usados para ativar a sincronização NOWEB. Configure apenas os grupos aprovados da própria Forway em `ORION_WAHA_GRUPOS_AUTORIZADOS` para A. Preserve os valores das outras instâncias. Verifique que Sofia está desativada na #6 e que o worker de Follow-up não tem agendamento pendente, em processamento ou inconclusivo para seus atendimentos. Confirme que nenhum processo externo agenda Follow-up para a #6 durante a janela.
5. Confirme com os responsáveis que é possível represar e drenar somente os dois pilotos. O backend pode responder com evento ignorado enquanto a conexão está suspensa. A barreira deve ficar antes dele e cobrir webhooks, reentregas, chamadas comerciais e trabalho em voo. Para a janela sem ingestão, combine captura durável ou reconciliação pelo WhatsApp, registrando horários e origem. Se não houver como verificar o que chegou durante a janela ou impedir reentregas antigas, adie a troca.
6. Na sessão administrativa do PostgreSQL, confirme o banco e o papel autorizados. Use o papel com visibilidade integral das dependências, inclusive sob RLS. Revise vínculos lógicos sem FK, integrações externas, automações e triggers de exclusão da #7 antes de autorizar a remoção.

```sql
SELECT current_database(), current_user;
SELECT id, empresa_id, especialista_id, nome_conexao, sessao_waha, ativo,
       operacao_suspensa, pareamento_waha_pendente, sofia_institucional, sofia_ativa
FROM public.conexoes_canais WHERE id IN (6, 7) ORDER BY id;
SELECT sessao_crm, conexao_id FROM public.waha_capacidade
WHERE sessao_crm IN ('orion-waha:piloto_a:default', 'orion-waha:piloto_b:default');
SELECT conexao_id, verificado_em FROM public.waha_numeros_verificados
WHERE conexao_id IN (6, 7);
SELECT count(*) FROM public.conversas WHERE empresa_id = 1 AND conexao_canal_id = 6;
SELECT count(*) FROM public.mensagens m
WHERE m.empresa_id = 1 AND (m.conexao_canal_id = 6 OR EXISTS (
    SELECT FROM public.conversas c
    WHERE c.empresa_id = 1 AND c.conexao_canal_id = 6 AND c.id = m.conversa_id
));
SELECT conexao_id, sessao, executar_em, ultimo_sucesso, falhas
FROM public.central_sync_noweb WHERE conexao_id IN (6, 7);
```

Guarde o resultado e as saídas dos comandos em um registro operacional restrito, com horário, operador, chamado, ID da transação e resultado do `COMMIT`. Registre o cadastro de teste e seus vínculos com campos administrativos, sem credenciais, telefone completo ou conteúdo de conversas. O script inspeciona as FKs em tempo de execução, inclusive compostas e do tipo `CASCADE`, e bloqueia se houver dados no piloto A. Qualquer dependência impeditiva exige reconciliação e nova análise. Uma alternativa é adiar a remoção e homologar o WEBJS em outra sessão aprovada, mantendo o cadastro e sua contabilização até resolver a dependência.

## Transferência

1. Trave novos envios e rotinas para a #6 pela janela do piloto. Drene entregas de ACK, edições, exclusões, reações, envios em andamento e mídias antigas antes de fechar o ingresso em B. Aplique a barreira e confirme que não há requisições, recuperações ou chamadas à WAHA em voo para a sessão. Mantenha A em quarentena desde o início.
2. A partir da raiz do repositório, use o arquivo SQL abaixo com a conexão administrativa ao banco Orion já selecionada. Capture saída padrão e erros no chamado. Execute cada comando isoladamente e confirme seu código de saída antes de prosseguir.

```sh
psql -X -v acao=suspender_b -f backend/scripts/transferir_waha_forway.sql
```

3. Pare apenas a sessão física `default` no piloto B pela gestão WAHA e confirme `STOPPED`. Preserve seu login e descarte somente reentregas antigas cuja reconciliação tenha sido comprovada. Em caso de timeout, consulte a sessão e o registro de ingresso antes de repetir a ação. Mantenha a barreira de B também depois da troca.
4. Repita as verificações com a operação já suspensa. Execute o diagnóstico abaixo e confronte cada linha pendente com logs de requisição, correlação por ID, resultado do transporte e comprovação de que a operação foi drenada. Registre operador, fonte e conclusão por linha no chamado. Somente depois disso monte a lista separada por vírgulas de pares `id:xmin` da coluna `revisao`, incluindo linhas históricas que permanecem com seu estado original. O script trava essas mensagens e exige que a lista revisada corresponda ao conjunto atual. Um estado ou linha que mudou exige nova revisão. Follow-ups pendentes e mensagens pendentes atribuídas a outro alias bloqueiam a troca.

```sh
psql -X -f backend/scripts/diagnosticar_filas_waha_forway.sql
```

   - `processando` com `aceito_waha`, `enviada_waha` ou `lida_waha` tem evidência de transporte já registrada. Verifique se a execução terminou e preserve cada estado. Aceite HTTP, envio e leitura são evidências distintas.
   - Em `recebida` ou `processando` com resultado nulo, confira remetente, direção, IDs e logs. Uma entrada gravada não prova que a Sofia a processou. Uma saída sem resultado pode ter sido interrompida antes ou depois de chamar a WAHA. A idade da linha serve para triagem. Compare com requisições e workers em voo.
   - Para `timeout_envio_inconclusivo`, procure o ID WAHA ou o ID prévio e a mesma conta, conversa e direção no piloto B. Se a evidência não fechar, mantenha o estado inconclusivo e registre o caso. Não reaproveite a chave de envio nem retransmita. A proteção da Central pode bloquear novas saídas na mesma conversa, inclusive no piloto A. Use outra conversa controlada para o primeiro teste de envio.
   - Para ACKs, compare a chave armazenada, a origem B e o alvo. Só encaminhe para processamento um evento autêntico com alvo inequívoco e estado compatível. Estado já atingido, resultado nulo, zero candidatos ou múltiplos candidatos exigem revisão separada. O diagnóstico procura correspondência exata e não trata um possível alias como prova de entrega. Durante a quarentena, mantenha os ACKs restantes em B.
   - Para edições, reações e exclusões, confirme a origem no log ou evento autenticado e o alvo em B. O registro pendente legado não guarda o alias. Sem comprovação de origem e alvo, mantenha-o congelado para revisão manual, inclusive após a reversão. Nenhuma edição ou exclusão histórica deve ser aplicada por inferência.

```sh
psql -X -v acao=transferir -v "mensagens_revisadas=$ORION_MENSAGENS_REVISADAS" +  -f backend/scripts/transferir_waha_forway.sql
```

5. Confirme após o `COMMIT` que A pertence à #6, B não está em `waha_capacidade`, a #7 não existe e a #6 segue suspensa com pareamento pendente. Compare os totais de histórico e filas antes e depois. O cursor NOWEB fica pausado. As mídias de B ficam fora da seleção do worker enquanto o alias divergir, com estado, erro, tentativas e agendamento preservados. Os ACKs e eventos históricos ficam congelados, mesmo depois de reativar B.
6. Com B parado, pareie o mesmo número no QR exibido para a **#6**. Confirme `WORKING` e o número em canal restrito. Use **Confirmar número** na Central, ou `POST /api/central-whatsapp/conexoes/6/confirmar-numero` com autenticação de gestão da empresa 1. Essa operação compara a conta da WAHA com o vínculo de número já registrado e reativa a #6 após a confirmação. Mantenha acesso comercial restrito até concluir a prova. Se a conta divergir ou a confirmação recusar, suspenda a sessão A, mantenha o ingresso fechado e investigue ou reverta.
7. Libere a entrada autêntica de A para o teste supervisionado. Preserve o registro de eventos da janela por alias e por ID original. Separe tráfego antigo e só reconcilie eventos cuja conta, chat e mensagem tenham correspondência inequívoca. Mantenha B isolado durante todo o piloto.

## Correlação e homologação

Compare as amostras dentro da empresa 1 e da conexão 6. Compare conversa, direção, ID da mensagem, participante em grupo e instante como evidência adicional. O código reconhece `@s.whatsapp.net` e `@c.us` para o mesmo telefone. Um `@lid` precisa de associação confirmada pela WAHA. Mesmo texto, horário aproximado ou coincidência da parte numérica de um LID são insuficientes. O CRM tem caminhos de deduplicação e de ACK delimitados pelo alias da sessão. A troca preserva os IDs e estados gravados, mas uma reentrega de outro motor pode escapar da deduplicação existente. Evite replay e importação histórica no piloto e aborte a liberação comercial se houver duplicidade ou alias de contato ambíguo.

| Recurso | Evidência exigida na versão instalada |
| --- | --- |
| Entrada em tempo real | Uma mensagem ao número, uma linha na conversa existente, sem duplicata entre `message` e `message.any`. |
| Envio pelo CRM | Um envio autorizado conclui pelo piloto A e o eco da API não vira segunda mensagem. |
| Envio pelo celular | Uma mensagem no celular aparece no CRM como saída da conta, com ID e destinatário corretos. |
| ACK de envio, entrega e leitura | Observe as transições sobre a mesma linha. Teste leitura com recibos habilitados, valide `tagsEventsOn` quando exigido pela versão WEBJS e compare o estado de um ACK atrasado de B. |
| Agenda, nomes e fotos | Em contatos já autorizados, compare pesquisa da agenda, nome, foto disponível e fallback. Teste também contato identificado por LID e uma consulta de outra empresa. |
| Grupos autorizados | Confira o nome configurado, participante da mensagem e bloqueio de grupo fora da lista. |
| Áudio, imagem, vídeo e documento | Valide entrada, abertura do arquivo e vínculo com a linha original. Se houver autorização, envie os quatro tipos e confira reprodução ou download no destinatário. Abra também mídia do histórico antigo. |
| Conversas e histórico | Verifique acesso às conversas existentes e a continuidade das novas. Compare com histórico retornado pela WAHA em leitura, sem ingestão no CRM. |
| Atualização sem F5 | Com dois navegadores diferenciados por perfil, observe atualização da lista, conversa aberta e ACK pelo fluxo de eventos da Central, incluindo reconexão. |

O importador, os cursores por chat e a fila de recuperação de mídias do Orion foram implementados para NOWEB. A API de histórico do WEBJS pode ser avaliada por leitura, mas o Orion não tem importação e recuperação histórica homologadas para ele. Verifique se lacunas dessa janela inviabilizam a operação antes de liberar atendimento regular. Nenhum item da matriz está homologado pela simulação local. [Motores WAHA](https://waha.devlike.pro/docs/how-to/engines/) · [Eventos](https://waha.devlike.pro/docs/how-to/events/) · [Contatos](https://waha.devlike.pro/docs/how-to/contacts/) · [WEBJS](https://waha.devlike.pro/docs/engines/webjs/)

## Reversão e recuperação

Se o banco ainda apontar para B, mantenha A isolado e retome B pelo fluxo existente de conectar e confirmar número. Se o banco já apontar para A, repare o pareamento mantendo a operação suspensa ou use a sequência abaixo. Após uma queda entre etapas, confira a reserva e o alias persistidos e consulte a WAHA antes de decidir qual passo retomar.

1. Feche novos envios em A. Drene e reconcilie eventos e mídias de A com o CRM, guarde a lista dos registros WEBJS inseridos e trave o ingresso dos dois pilotos. Confirme que não há operações em voo.
2. Execute `suspender_a`, pare apenas o piloto A e confirme `STOPPED`. Mantenha a quarentena de A. Confirme que nenhum operador reinseriu B no catálogo e que reentregas antigas de B foram reconciliadas. Se a origem de um evento de B não puder ser estabelecida, mantenha B isolado.

```sh
psql -X -v acao=suspender_a -f backend/scripts/transferir_waha_forway.sql
psql -X -v acao=reverter -v "mensagens_revisadas=$ORION_MENSAGENS_REVISADAS" +  -f backend/scripts/transferir_waha_forway.sql
```

3. O `COMMIT` reinsere a reserva B para a #6, retira A do catálogo e volta a programar o cursor NOWEB. O procedimento preserva os registros WEBJS e o alias em cada mensagem. As mídias ficam elegíveis quando B for reativado. Os ACKs e o evento legado permanecem consultáveis e protegidos contra consumo, sobrescrita e expiração. Para recuperar um efeito no histórico, confirme origem, alvo e estado e use apenas a evidência autêntica no fluxo de B. A #7 continua removida. Pendências do piloto A ou divergências na lista revisada bloqueiam a reversão.
4. Inicie B com o armazenamento original. Repare o pareamento se necessário e confirme o mesmo número pela Central. Valide que as mensagens recebidas em A continuam visíveis, que a mídia histórica abre e que os eventos recentes de B chegam corretamente. Só reabra o atendimento depois de verificar a janela e o histórico. A reversão usa a base corrente e mantém os registros posteriores ao backup.

## Instalação e isolamento dos webhooks

1. Rode o diagnóstico antes de instalar a migração. Ele aceita o esquema anterior. Além das 89 mensagens, confira a seção de leads históricos. Zero agendamentos na fila é insuficiente quando há leads antigos com data de entrada que o scheduler ainda pode avaliar. O script bloqueia a troca e a reversão se encontrar esses candidatos da #6. Mantenha a configuração do scheduler das demais conexões.

```sh
psql -X -f backend/scripts/diagnosticar_filas_waha_forway.sql
```

Mantenha a saída em canal restrito. Ela lista IDs WAHA e chaves de correlação necessárias para comparar com os logs, sem incluir texto das mensagens.

2. No proxy que recebe o webhook, isole somente `/webhook/waha/piloto_a` e `/webhook/waha/piloto_b`. Se a VPS usar Nginx, adicione as localizações abaixo ao bloco do host de ingresso. Inclua o caso com barra final. Valide a precedência no proxy instalado e confirme que as instâncias não conseguem chegar ao FastAPI por um endereço que contorne a barreira.

```nginx
location = /webhook/waha/piloto_a  { add_header Retry-After 60 always; return 503; }
location = /webhook/waha/piloto_a/ { add_header Retry-After 60 always; return 503; }
location = /webhook/waha/piloto_b  { add_header Retry-After 60 always; return 503; }
location = /webhook/waha/piloto_b/ { add_header Retry-After 60 always; return 503; }
```

```sh
sudo nginx -t
sudo systemctl reload nginx
```

Confirme o `503` apenas nos dois pilotos e o acesso normal à rota institucional `/webhook/waha` ou ao alias institucional identificado no inventário. A barreira não deve responder com sucesso ao tráfego rejeitado. A política de retentativas da WAHA depende da instalação e não substitui captura durável. Registre o último evento aceito, incluindo hora UTC, alias e ID. Drene requisições já aceitas e bloqueie novos envios da #6. Mantenha a autenticação HMAC separada por instância.

3. Após autorização, aplique a migração aditiva. A chave anterior continua apta a atender os escritores antigos durante o deploy.

```sh
psql -X -v ON_ERROR_STOP=1 -f backend/migrations/20261205_central_eventos_congelados.sql
```

4. Publique a versão aprovada usando o processo de deploy já estabelecido. Atualize todas as réplicas que executam o FastAPI ou os workers da Central. Use atualização gradual com verificação de saúde para preservar o atendimento institucional. Se a instalação tiver apenas uma instância e não suportar atualização gradual, combine uma janela de deploy separada antes de prosseguir. Confirme a saúde e o SHA de todos os processos e confira o webhook institucional sem enviar mensagens reais por conta própria. Depois de retirar todos os escritores antigos, finalize a chave.

```sh
psql -X -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.central_eventos_mensagem_pendentes
    DROP CONSTRAINT central_eventos_mensagem_pendentes_pkey,
    ADD CONSTRAINT central_eventos_mensagem_pendentes_pkey
        PRIMARY KEY USING INDEX central_eventos_mensagem_chave_congelado;
COMMIT;
SQL
```

5. Execute o diagnóstico novamente e siga a [transferência](#transferência). Só abra a rota A após confirmar o pareamento e o número, e mantenha B bloqueado. Retire apenas as duas regras de A, valide e recarregue o proxy. Comece com um contato controlado sem pendência anterior de envio e registre os IDs do primeiro recebimento, do envio autorizado e dos ACKs.
6. Para reconciliar a janela, compare eventos represados e mensagens da conta no WhatsApp ou em consultas de leitura às instâncias com as linhas do Orion. Use hora UTC, alias original, direção, chat, ID e participante. Deduplicate a lista de reconciliação antes de liberar qualquer evento. Eventos B atrasados devem permanecer em B. Reentregue apenas um evento original autenticado ao próprio alias ativo, após identificar que falta no CRM e verificar sua ordem. Nunca remapeie a origem para A. Se a mesma mensagem tiver IDs diferentes em A e B ou se a captura estiver incompleta, revise manualmente e mantenha o uso comercial fechado até resolver a lacuna. Para reverter, aplique a mesma barreira a A e só reabra B depois de conferir a janela anterior de B e a janela de A.
