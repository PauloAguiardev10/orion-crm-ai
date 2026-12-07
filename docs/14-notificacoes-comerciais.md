# Notificações comerciais por WhatsApp

A ficha de atendimento continua sendo a fonte do destinatário. A administração Orion ou do parceiro usa **Empresas**. O administrador da própria empresa também pode usar **Configurações Operacionais**. O serviço de gravação verifica a autorização e o vínculo da empresa antes de alterar a ficha. Para a Forway, o LID legado tem prioridade enquanto o destinatário existente permanecer sem alteração. Uma alteração explícita do WhatsApp da ficha passa a ter prioridade.

O padrão para todas as empresas existentes é **Desativado**. O modo **Todas** inclui o registro de leads ainda sem classificação. No modo **Temperaturas selecionadas**, uma análise passa a valer para o alerta quando a Sofia encontra sinal comercial no score já calculado ou conclui a qualificação. A cor provisória e o score inicial de cadastro ficam fora desse critério. A data de ativação impede alertas opcionais para leads anteriores, mesmo quando elas voltam a conversar. Os alertas de encaminhamento e de pedido humano seguem seus gatilhos anteriores. Eles podem coexistir com um único alerta opcional por lead.

## Operação

1. Em uma publicação autorizada, aplicar `backend/migrations/20261209_notificacoes_comerciais.sql` antes de iniciar a nova revisão. A migração preserva o destinatário existente e começa com a fila vazia.
2. Preparar um serviço independente para o módulo `python -m app.services.notificacoes_comerciais_worker`, a partir de `backend`, com o mesmo banco e a mesma configuração WAHA do backend. O processo exige `ORION_NOTIFICACOES_WORKER_ATIVO=1`. Validar a prontidão desse serviço junto com o corte do backend, pois também processa os alertas obrigatórios já existentes.
3. Observar a fila e as tentativas por empresa. `aceita` registra a aceitação pela WAHA. `entregue` exige correlação com ACK autenticado de dispositivo ou leitura. A conexão e a política atuais são validadas ao reservar. Alterações de destinatário alcançam itens ainda não reservados.

O worker repete apenas falhas de conexão reconhecidas como anteriores ao envio e respostas HTTP 429, com limite de três tentativas. Timeouts de leitura, retornos ambíguos e uma interrupção após a reserva ficam inconclusivos. Um ACK autenticado atualiza o item quando já existe um ID correlacionável. Sem ID ou evidência verificável no provedor, mantenha o resultado inconclusivo. A fila não reenvia esses itens automaticamente. Qualquer recuperação deve identificar a tentativa e confirmar o resultado com o provedor antes de uma nova ação.

Na reversão, preserve as tabelas e os registros. A revisão anterior volta a enviar seus próprios alertas obrigatórios. Pare o worker novo antes do retorno e reconcilie os itens em aberto por empresa, conexão e lead antes de reativá-lo.
