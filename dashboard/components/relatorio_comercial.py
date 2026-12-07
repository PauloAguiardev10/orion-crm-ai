"""Exportação empresarial dos dados apurados pelo Orion Analytics."""

from html import escape
from io import BytesIO

from components.indicadores_relatorio import (
    COLUNAS, NOTA_COMPARACAO, descricao_indicador, linhas_indicadores, numero_br, resumo_executivo,
    temperatura_relatorio, valores, variacao_visual,
)


AZUL = "#142C4B"
CORES = ("#147DA2", "#3D55A8")
PALETA = "#EAF3FA"
RODAPE = "Powered by Orion Systems"
CORES_VARIACAO = {"favoravel": "#166149", "atencao": "#9A4228", "neutro": "#445D78"}


def _apresentar_secoes(secoes):
    resultado = {}
    for nome, (colunas, linhas) in secoes.items():
        if "Temperatura" in colunas:
            indice = colunas.index("Temperatura")
            linhas = [(*linha[:indice], temperatura_relatorio(linha[indice]), *linha[indice + 1:]) for linha in linhas]
        resultado[nome] = colunas, linhas
    return resultado


def _series(secoes):
    for nome, (colunas, linhas) in secoes.items():
        if linhas and not nome.startswith("Detalhes"):
            temporal = nome.startswith("Evolução")
            yield nome, colunas, linhas, temporal


def _pares_graficos(secoes):
    pares = {}
    for nome, colunas, linhas, temporal in _series(secoes):
        base = nome.removesuffix(" comparado").removesuffix(" comparada")
        par = pares.setdefault(base, [None, None])
        par[nome != base] = (nome, colunas, linhas, temporal)
    return pares.items()


def exportar_excel(titulo, contexto, secoes, indicadores, logo=None):
    import xlsxwriter

    secoes = _apresentar_secoes(secoes)
    destino = BytesIO()
    with xlsxwriter.Workbook(destino, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as livro:
        cabecalho = livro.add_format({"bold": True, "bg_color": AZUL, "font_color": "#FFFFFF", "text_wrap": True})
        titulo_fmt = livro.add_format({"bold": True, "font_size": 19, "font_color": AZUL})
        campo = livro.add_format({"bold": True, "font_color": AZUL})
        resumo = livro.add_format({"bg_color": PALETA, "text_wrap": True, "valign": "vcenter"})
        moeda = livro.add_format({"num_format": '"R$ " #,##0.00'})
        percentual = livro.add_format({"num_format": "0.0%"})
        formatos = {"moeda": moeda, "taxa": percentual}
        estilos_variacao = {
            (cor, tipo): livro.add_format({"font_color": CORES_VARIACAO[cor], "num_format": mascara})
            for cor in CORES_VARIACAO
            for tipo, mascara in {"quantidade": "#,##0", "moeda": '"R$ " #,##0.00', "taxa": "0.0%", "pontos": '0.0" p.p."'}.items()
        }

        def aba(nome, colunas=None):
            planilha = livro.add_worksheet(nome)
            planilha.hide_gridlines(2)
            planilha.set_footer(f"&L{RODAPE}&RPágina &P de &N")
            if colunas:
                planilha.set_row(0, 28)
                planilha.write_row(0, 0, colunas, cabecalho)
                planilha.freeze_panes(1, 1)
                for i, rotulo in enumerate(colunas):
                    planilha.set_column(i, i, 30 if i == 0 else max(18, min(34, len(rotulo) + 4)))
            return planilha

        capa = aba("Visão executiva")
        capa.set_column("A:A", 26)
        capa.set_column("B:G", 17)
        capa.merge_range("A1:G2", titulo, titulo_fmt)
        if logo:
            capa.set_row(3, 63)
            capa.embed_image("A4", "", {"image_data": BytesIO(logo), "description": contexto["Empresa"]})
        for linha, (rotulo, valor) in enumerate(contexto.items(), 5):
            capa.write(linha, 0, rotulo, campo)
            capa.merge_range(linha, 1, linha, 6, valor)
        inicio_resumo = 6 + len(contexto)
        tem_comparacao = contexto.get("Período comparado") != "Sem comparação"
        capa.merge_range(inicio_resumo, 0, inicio_resumo + 3, 6, resumo_executivo(indicadores, tem_comparacao), resumo)
        if tem_comparacao:
            capa.merge_range(inicio_resumo + 4, 0, inicio_resumo + 5, 6, NOTA_COMPARACAO, resumo)
        capa.write(inicio_resumo + 7, 0, RODAPE)

        principais = aba("Indicadores", COLUNAS[:2])
        comparativos = aba("Comparativos", COLUNAS) if tem_comparacao else None
        for linha, indicador in enumerate(indicadores, 1):
            medidas = valores(indicador)
            formato = formatos.get(indicador.tipo)
            principais.write(linha, 0, indicador.nome)
            principais.write(linha, 1, medidas[0] if medidas[0] is not None else "—", formato)
            if comparativos:
                comparativos.write(linha, 0, indicador.nome)
                _, cor = variacao_visual(indicador)
                estilos = (formato, formato, estilos_variacao[cor, indicador.tipo],
                           estilos_variacao[cor, "taxa"], estilos_variacao[cor, "pontos"])
                for i, (valor, estilo) in enumerate(zip(medidas, estilos), 1):
                    comparativos.write(linha, i, valor if valor is not None else "—", estilo)
        principais.autofilter(0, 0, len(indicadores), 1)
        if comparativos:
            comparativos.autofilter(0, 0, len(indicadores), len(COLUNAS) - 1)
        definicoes = aba("Como interpretar", ("Indicador", "Descrição"))
        definicoes.set_column("B:B", 60)
        for indice, indicador in enumerate(indicadores, 1):
            definicoes.write_row(indice, 0, (indicador.nome, descricao_indicador(indicador)))
        graficos = aba("Gráficos")
        planilhas = {}
        for nome, (colunas, linhas) in secoes.items():
            folha = nome[:31]
            planilhas[nome] = folha
            planilha = aba(folha, colunas)
            planilha.autofilter(0, 0, len(linhas), len(colunas) - 1)
            for i, linha in enumerate(linhas, 1):
                for j, valor in enumerate(linha):
                    estilo = moeda if "(R$)" in colunas[j] and isinstance(valor, (int, float)) else None
                    planilha.write(i, j, valor, estilo)
        posicao = 0
        for _, par in _pares_graficos(secoes):
            escala = max(1, max(max(linha[1:3]) for quadro in par if quadro for linha in quadro[2])) * 1.2
            for indice, quadro in enumerate(par):
                if not quadro:
                    continue
                nome, _, linhas, temporal = quadro
                folha = planilhas[nome]
                tipo = "line" if temporal and len(linhas) > 1 else "column" if temporal else "bar"
                chart = livro.add_chart({"type": tipo})
                limite = len(linhas) if temporal else min(8, len(linhas))
                for coluna, cor in enumerate(CORES, 1):
                    opcoes = {"name": [folha, 0, coluna], "categories": [folha, 1, 0, limite, 0],
                              "values": [folha, 1, coluna, limite, coluna]}
                    if tipo == "line":
                        opcoes.update(line={"color": cor, "width": 2}, marker={"type": "circle", "size": 4})
                    else:
                        opcoes.update(fill={"color": cor}, data_labels={"value": True, "font": {"size": 9}})
                    chart.add_series(opcoes)
                periodo = contexto.get("Período comparado" if indice else "Período analisado")
                rotulo = f"{nome} · {limite} grupos" if limite < len(linhas) else nome
                chart.set_title({"name": f"{rotulo}\n{periodo}" if periodo else rotulo, "name_font": {"size": 11}})
                chart.set_legend({"position": "bottom", "font": {"size": 9}})
                chart.set_size({"width": 515, "height": 300})
                eixo = chart.set_x_axis if tipo == "bar" else chart.set_y_axis
                eixo({"min": 0, "max": escala, "num_format": "#,##0"})
                if temporal:
                    chart.set_x_axis({"interval_unit": max(1, len(linhas) // 5), "num_font": {"size": 9}})
                graficos.insert_chart(posicao, indice * 9, chart)
            posicao += 16
        if posicao == 0:
            graficos.write(0, 0, "Sem dados para gerar gráficos neste recorte.")
    return destino.getvalue()


def _grafico_pdf(colunas, linhas, temporal, largura, escala, maximo_grupos):
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.graphics.shapes import Drawing, Rect, String
    from reportlab.graphics.widgets.markers import makeMarker
    from reportlab.lib.colors import HexColor

    cores = tuple(HexColor(cor) for cor in CORES)
    if temporal and len(linhas) > 1:
        desenho = Drawing(largura, 98)
        grafico = LinePlot()
        grafico.x, grafico.y, grafico.width, grafico.height = 33, 23, largura - 56, 70
        grafico.data = [[(i, linha[c]) for i, linha in enumerate(linhas, 1)] for c in (1, 2)]
        for i, cor in enumerate(cores):
            grafico.lines[i].strokeColor = cor
            grafico.lines[i].symbol = makeMarker("FilledCircle", size=4, fillColor=cor)
        grafico.yValueAxis.valueMin = 0
        grafico.yValueAxis.valueMax = escala
        grafico.yValueAxis.labelTextFormat = numero_br
        grafico.xValueAxis.valueMin, grafico.xValueAxis.valueMax = 1, len(linhas)
        grafico.xValueAxis.valueSteps = list(range(1, len(linhas) + 1, max(1, (len(linhas) + 3) // 4)))
        grafico.xValueAxis.labelTextFormat = lambda x: linhas[int(x)-1][0]
        grafico.xValueAxis.labels.fontSize = 8
        desenho.add(grafico)
        if len(linhas) <= 6:
            for indice, linha in enumerate(linhas):
                x = grafico.x + grafico.width * indice / (len(linhas) - 1)
                for coluna, cor, deslocamento in ((1, cores[0], 4), (2, cores[1], -11)):
                    y = grafico.y + grafico.height * linha[coluna] / grafico.yValueAxis.valueMax
                    desenho.add(String(x + 3, y + deslocamento, numero_br(linha[coluna]), fontSize=8, fillColor=cor))
    else:
        amostra = linhas[:maximo_grupos]
        altura = 12 + len(amostra) * 19
        desenho = Drawing(largura, altura)
        inicio = min(largura * .44, 144)
        for i, linha in enumerate(amostra):
            y = altura - 11 - i * 19
            rotulo = str(linha[0])
            desenho.add(String(0, y - 5, rotulo if len(rotulo) <= 26 else rotulo[:25] + "…", fontSize=8))
            for j, cor in enumerate(cores, 1):
                valor = linha[j]
                tamanho = (largura - inicio - 31) * valor / escala
                base = y - (j - 1) * 9
                if tamanho:
                    desenho.add(Rect(inicio, base, tamanho, 7, fillColor=cor, strokeColor=None))
                desenho.add(String(inicio + tamanho + 5, base + 1, numero_br(valor), fontSize=8))
    legenda = "   ".join(f'<font color="{cor}">■</font> {escape(coluna)}' for cor, coluna in zip(CORES, colunas[1:3]))
    if not temporal and len(linhas) > maximo_grupos:
        legenda += f" · {maximo_grupos} de {len(linhas)} grupos"
    return desenho, legenda


def exportar_pdf(titulo, contexto, secoes, indicadores, logo=None, *, detalhado=False):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import KeepTogether, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    secoes = _apresentar_secoes(secoes)
    destino = BytesIO()
    doc = SimpleDocTemplate(destino, pagesize=landscape(A4), leftMargin=37, rightMargin=37,
                            topMargin=62, bottomMargin=35, title=titulo, author="Orion Systems")
    cor_azul = colors.HexColor(AZUL)
    titulo_estilo = ParagraphStyle("Título", fontName="Helvetica-Bold", fontSize=25, leading=30, textColor=cor_azul)
    texto = ParagraphStyle("Texto", fontName="Helvetica", fontSize=10, leading=14, textColor=cor_azul)
    nota = ParagraphStyle("Nota", parent=texto, fontSize=8, leading=11)
    secao = ParagraphStyle("Seção", parent=texto, fontName="Helvetica-Bold", fontSize=13, leading=18, keepWithNext=True)
    celula = ParagraphStyle("Célula", parent=texto, fontSize=8.3, leading=11)
    branca = ParagraphStyle("Cabeçalho", parent=celula, textColor=colors.white, fontName="Helvetica-Bold")
    modalidade = "Relatório detalhado" if detalhado else "Relatório executivo"
    tem_comparacao = contexto.get("Período comparado") != "Sem comparação"
    itens = [Paragraph(modalidade.upper(), nota), Paragraph(escape(titulo), titulo_estilo), Spacer(1, 4)]
    metadados = []
    for chave, valor in contexto.items():
        if chave != "Empresa" or logo:
            metadados.append(Paragraph(f"<b>{escape(chave)}</b> · {escape(valor)}", nota))
    if metadados:
        linhas_meta = [metadados[i:i+2] for i in range(0, len(metadados), 2)]
        if len(linhas_meta[-1]) == 1:
            linhas_meta[-1].append("")
        meta = Table(linhas_meta, colWidths=[(doc.width - 12) / 2] * 2)
        meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 1),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), 1), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
        itens.append(meta)
    itens.extend((Spacer(1, 8), Paragraph("Principais indicadores", secao)))
    destaque = ParagraphStyle("Número", parent=texto, fontName="Helvetica-Bold", fontSize=21, leading=24)
    nome_card = ParagraphStyle("Indicador", parent=nota, fontName="Helvetica-Bold", fontSize=9)
    texto_card = ParagraphStyle("Descrição do indicador", parent=nota, textColor=colors.HexColor("#445D78"))
    linhas = linhas_indicadores(indicadores)
    if linhas:
        destaques = indicadores[:4]
        cartoes_conteudo = []
        for indicador, linha in zip(destaques, linhas):
            texto_variacao, cor = variacao_visual(indicador)
            celulas = [Paragraph(escape(indicador.nome), nome_card), Paragraph(escape(linha[1]), destaque)]
            if descricao := descricao_indicador(indicador):
                celulas.append(Paragraph(escape(descricao), texto_card))
            if texto_variacao:
                celulas.append(Paragraph(f'<font color="{CORES_VARIACAO[cor]}"><b>{escape(texto_variacao)}</b></font>', nota))
            cartoes_conteudo.append(celulas)
        cartoes = Table([cartoes_conteudo], colWidths=[(doc.width - 12) / len(destaques)] * len(destaques))
        cartoes.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(PALETA)),
                                     ("BOX", (0, 0), (-1, -1), .4, colors.HexColor("#CBDCEB")),
                                     ("INNERGRID", (0, 0), (-1, -1), .4, colors.HexColor("#CBDCEB")),
                                     ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                     ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
        itens.append(cartoes)
    itens.extend((Spacer(1, 7), Paragraph("Resumo executivo", secao),
                  Paragraph(escape(resumo_executivo(indicadores, tem_comparacao)), texto)))

    def tabela(nome, colunas, registros, variacoes=()):
        if not registros:
            return
        itens.append(Spacer(1, 9))
        dados = [[Paragraph(escape(nome), secao), *([""] * (len(colunas) - 1))],
                 [Paragraph(escape(str(v)), branca) for v in colunas]]
        for indice, linha in enumerate(registros):
            cor = CORES_VARIACAO[variacoes[indice]] if variacoes else None
            celulas = []
            for coluna, (campo, valor) in enumerate(zip(colunas, linha)):
                texto_celula = escape(numero_br(valor, 2) if "(R$)" in campo and isinstance(valor, (int, float))
                                      else str(valor if valor is not None else "—"))
                if cor and coluna >= 3 and valor != "—":
                    texto_celula = f'<font color="{cor}"><b>{texto_celula}</b></font>'
                celulas.append(Paragraph(texto_celula, celula))
            dados.append(celulas)
        pesos = [1.65 if c in ("Cliente", "Vendedor", "Indicador") else 1 for c in colunas]
        quadro = LongTable(dados, colWidths=[(doc.width - 12) * p / sum(pesos) for p in pesos], repeatRows=2, splitInRow=1)
        quadro.setStyle(TableStyle([("SPAN", (0, 0), (-1, 0)),
                                    ("BACKGROUND", (0, 1), (-1, 1), cor_azul),
                                    ("ROWBACKGROUNDS", (0, 2), (-1, -1), [colors.white, colors.HexColor(PALETA)]),
                                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        itens.append(KeepTogether([quadro]) if len(registros) <= 6 else quadro)

    def painel_grafico(titulo_painel, quadro, escala, periodo=None):
        conteudo = [Paragraph(escape(titulo_painel), nome_card)]
        if periodo:
            conteudo.append(Paragraph(escape(periodo), texto_card))
        if not quadro:
            return conteudo + [Spacer(1, 7), Paragraph("Sem registros no recorte.", nota)]
        _, colunas, registros, temporal = quadro
        desenho, legenda = _grafico_pdf(colunas, registros, temporal, (doc.width - 12) / 2 - 20, escala,
                                       maximo_grupos=6 if detalhado else 4)
        return conteudo + [Paragraph(legenda, nota), desenho]

    def exibir_paineis(paineis):
        grade = Table([paineis], colWidths=[(doc.width - 12) / 2] * 2)
        grade.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F3F7FB")),
                                    ("INNERGRID", (0, 0), (-1, -1), 1, colors.white), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                    ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10)]))
        itens.append(KeepTogether([Spacer(1, 6), grade]))

    simples = []
    for nome, par in _pares_graficos(secoes):
        escala = max(1, max(max(linha[1:3]) for quadro in par if quadro for linha in quadro[2])) * 1.2
        if tem_comparacao:
            exibir_paineis([painel_grafico(f"{nome} · {rotulo.lower()}", quadro, escala, contexto.get(rotulo))
                           for rotulo, quadro in zip(("Período analisado", "Período comparado"), par)])
        elif par[0]:
            simples.append(painel_grafico(nome, par[0], escala))
    for i in range(0, len(simples), 2):
        par = simples[i:i+2]
        exibir_paineis(par if len(par) == 2 else [par[0], ""])

    if detalhado:
        if tem_comparacao:
            tabela("Comparativo de indicadores", COLUNAS, linhas,
                   [variacao_visual(indicador)[1] for indicador in indicadores])
            itens.extend((Spacer(1, 4), Paragraph(escape(NOTA_COMPARACAO), nota)))
        else:
            tabela("Indicadores", COLUNAS[:2], [linha[:2] for linha in linhas])
        for nome, (colunas, registros) in secoes.items():
            tabela(nome, colunas, registros)

    imagem = ImageReader(BytesIO(logo)) if logo else None

    def moldura(canvas, pagina):
        largura, altura = pagina.pagesize
        canvas.setFillColor(cor_azul)
        if imagem:
            w, h = imagem.getSize()
            fator = min(150 / w, 36 / h)
            canvas.drawImage(imagem, 37, altura - 52, width=w * fator, height=h * fator, mask="auto")
        else:
            marca = Paragraph(escape(contexto["Empresa"]), secao)
            _, h = marca.wrap(largura - 80, 35)
            marca.drawOn(canvas, 37, altura - 24 - h)
        canvas.setStrokeColor(colors.HexColor("#B9CDDD"))
        canvas.line(37, altura - 55, largura - 37, altura - 55)
        canvas.line(40, 30, largura - 40, 30)
        canvas.setFont("Helvetica", 8)
        canvas.drawString(40, 18, RODAPE)
        canvas.drawRightString(largura - 40, 18, f"Página {pagina.page}")

    doc.build(itens, onFirstPage=moldura, onLaterPages=moldura)
    return destino.getvalue()


def botoes_relatorio(titulo, contexto, secoes, indicadores, arquivo, logo=None):
    import streamlit as st

    a, b, c = st.columns(3)
    a.download_button("PDF executivo", exportar_pdf(titulo, contexto, secoes, indicadores, logo),
                      f"{arquivo}-executivo.pdf", "application/pdf", on_click="ignore")
    b.download_button("PDF detalhado", exportar_pdf(titulo, contexto, secoes, indicadores, logo, detalhado=True),
                      f"{arquivo}-detalhado.pdf", "application/pdf", on_click="ignore")
    c.download_button("Excel completo", exportar_excel(titulo, contexto, secoes, indicadores, logo),
                      f"{arquivo}-completo.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                      on_click="ignore")
