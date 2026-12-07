import pandas as pd

from database.db import conectar


STATUS_PAGAMENTO = [
    "Pendente",
    "Pago",
    "Atrasado",
    "Cancelado"
]


STATUS_PEDIDO = [
    "Pendente",
    "Em andamento",
    "Concluído",
    "Cancelado"
]


FORMAS_PAGAMENTO = [
    "Pix",
    "Cartão",
    "Boleto",
    "Dinheiro",
    "Transferência"
]


def criar_tabela_pedidos():

    conn = conectar()

    try:

        with conn.cursor() as cursor:

            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pedidos (

                    id SERIAL PRIMARY KEY,

                    empresa_id INTEGER DEFAULT 1,

                    cliente VARCHAR(255),

                    produto VARCHAR(255),

                    quantidade INTEGER DEFAULT 1,

                    valor_total NUMERIC(10,2) DEFAULT 0,

                    status VARCHAR(50) DEFAULT 'Pendente',

                    status_pagamento VARCHAR(50) DEFAULT 'Pendente',

                    forma_pagamento VARCHAR(50) DEFAULT 'Pix',

                    criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP

                )
            """)

        conn.commit()

    finally:
        conn.close()


def listar_pedidos(empresa_id=1, *, faixa=None, somente_leitura=False):

    if not somente_leitura:
        criar_tabela_pedidos()

    conn = conectar()

    try:

        tem_data = True
        if somente_leitura:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT to_regclass('pedidos'),
                           EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('pedidos')
                                   AND attname = 'criado_em' AND NOT attisdropped)
                """)
                tabela, tem_data = cursor.fetchone()
                if tabela is None:
                    return pd.DataFrame(columns=["criado_em"])
        consulta = """
            SELECT *
            FROM pedidos
            WHERE empresa_id = %(empresa)s
        """
        params = {"empresa": empresa_id}
        if faixa and tem_data:
            consulta += """
              AND (%(inicio)s::timestamp IS NULL OR criado_em >= %(inicio)s)
              AND (%(fim)s::timestamp IS NULL OR criado_em < %(fim)s)
            """
            params.update(inicio=faixa[0], fim=faixa[1])
        pedidos = pd.read_sql_query(consulta + " ORDER BY id DESC", conn, params=params)
        if somente_leitura and not tem_data:
            pedidos["criado_em"] = pd.NaT
            pedidos.attrs["sem_coluna_data"] = True

        return pedidos

    finally:
        conn.close()


def carregar_pedidos(empresa_id=1):
    return listar_pedidos(empresa_id)


def cadastrar_pedido(
    empresa_id,
    cliente,
    produto,
    quantidade,
    valor_total,
    status="Pendente",
    status_pagamento="Pendente",
    forma_pagamento="Pix"
):

    criar_tabela_pedidos()

    conn = conectar()

    try:

        with conn.cursor() as cursor:

            cursor.execute("""
                INSERT INTO pedidos (

                    empresa_id,
                    cliente,
                    produto,
                    quantidade,
                    valor_total,
                    status,
                    status_pagamento,
                    forma_pagamento

                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (

                empresa_id,
                cliente,
                produto,
                quantidade,
                valor_total,
                status,
                status_pagamento,
                forma_pagamento

            ))

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def salvar_pedido(
    empresa_id,
    cliente,
    produto,
    quantidade,
    valor_total,
    status="Pendente",
    status_pagamento="Pendente",
    forma_pagamento="Pix"
):

    cadastrar_pedido(
        empresa_id,
        cliente,
        produto,
        quantidade,
        valor_total,
        status,
        status_pagamento,
        forma_pagamento
    )


def atualizar_pedido(
    pedido_id,
    cliente,
    produto,
    quantidade,
    valor_total,
    status,
    status_pagamento="Pendente",
    forma_pagamento="Pix"
):

    criar_tabela_pedidos()

    conn = conectar()

    try:

        with conn.cursor() as cursor:

            cursor.execute("""
                UPDATE pedidos

                SET

                    cliente = %s,
                    produto = %s,
                    quantidade = %s,
                    valor_total = %s,
                    status = %s,
                    status_pagamento = %s,
                    forma_pagamento = %s

                WHERE id = %s
            """, (

                cliente,
                produto,
                quantidade,
                valor_total,
                status,
                status_pagamento,
                forma_pagamento,
                int(pedido_id)

            ))

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def excluir_pedido(pedido_id):

    criar_tabela_pedidos()

    conn = conectar()

    try:

        with conn.cursor() as cursor:

            cursor.execute("""
                DELETE FROM pedidos
                WHERE id = %s
            """, (
                int(pedido_id),
            ))

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()
