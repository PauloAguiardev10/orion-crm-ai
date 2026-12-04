BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE TABLE IF NOT EXISTS public.central_liberacoes_envio (
    empresa_id integer NOT NULL,
    conversa_id integer NOT NULL,
    mensagem_id integer NOT NULL,
    conexao_id integer NOT NULL,
    sessao_origem varchar(120) NOT NULL,
    sessao_destino varchar(120) NOT NULL,
    chamado text NOT NULL CHECK (btrim(chamado) <> ''),
    operador text NOT NULL CHECK (btrim(operador) <> ''),
    papel_banco name NOT NULL DEFAULT session_user,
    liberado_em timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (empresa_id, conversa_id, mensagem_id),
    FOREIGN KEY (empresa_id, conversa_id, mensagem_id)
        REFERENCES public.mensagens (empresa_id, conversa_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (empresa_id, conexao_id)
        REFERENCES public.conexoes_canais (empresa_id, id) ON DELETE RESTRICT,
    CHECK (sessao_origem <> sessao_destino)
);

COMMIT;
