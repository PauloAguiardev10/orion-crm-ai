BEGIN;
SET LOCAL lock_timeout = '5s';

ALTER TABLE public.central_eventos_mensagem_pendentes
    ADD COLUMN congelado boolean NOT NULL DEFAULT false;

-- A chave antiga e removida apenas depois que todos os escritores forem atualizados.
CREATE UNIQUE INDEX central_eventos_mensagem_chave_congelado
    ON public.central_eventos_mensagem_pendentes (conexao_id, alvo, chave, congelado);

ALTER TABLE public.central_ack_pendente
    ADD COLUMN congelado boolean NOT NULL DEFAULT false;

COMMIT;
