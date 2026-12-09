import {test,expect} from "@playwright/test";

test("separa conexões no fluxo ao vivo e restaura a seleção após recarregar",async({page})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  const filtro=central.getByRole("combobox",{name:"Filtrar por conexão"});
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const stream=page.waitForRequest(r=>r.url().includes("/eventos?")&&new URL(r.url()).searchParams.get("conexao_id")==="6");
  await filtro.selectOption("6");
  await stream;
  await expect(central.getByRole("button",{name:/Bruno Lima/})).toBeVisible();
  await expect(central.getByRole("button",{name:/Ana Martins/})).toHaveCount(0);
  await expect(central.getByRole("textbox",{name:"Mensagem",exact:true})).toHaveCount(0);
  await page.reload();
  await expect(filtro).toHaveValue("6");
  await expect(central.getByRole("button",{name:/Bruno Lima/})).toBeVisible();
  await expect(central.getByRole("button",{name:/Ana Martins/})).toHaveCount(0);
});

test("retoma o histórico NOWEB após falha transitória sem trocar o cursor",async({page})=>{
  await page.route("**/api/central-whatsapp/capacidades*",route=>
    route.fulfill({json:{envio:true,historico_progressivo:true}}));
  const cortes:string[]=[];
  await page.route("**/api/central-whatsapp/conversas/*/historico-noweb*",route=>{
    cortes.push(new URL(route.request().url()).searchParams.get("ate")!);
    return cortes.length===1
      ? route.fulfill({status:409,json:{detail:"historico_noweb_indisponivel"}})
      : route.fulfill({json:{proxima:null}});
  });
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const entrada=central.getByRole("textbox",{name:"Mensagem",exact:true});
  await entrada.fill("Rascunho durante a recuperação");
  await expect.poll(()=>cortes.length).toBe(2);
  expect(cortes[0]).toBe(cortes[1]);
  await expect(entrada).toHaveValue("Rascunho durante a recuperação");
  await expect(entrada).toBeFocused();
});

test("mantém rascunho, foco, seleção e rolagem durante eventos e reconexão",async({page,request},info)=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const entrada=central.getByRole("textbox",{name:"Mensagem",exact:true});
  await entrada.fill("Rascunho em edição");
  const historico=central.locator(".historico");
  await expect(historico.getByText("Mensagem fictícia 36 para validar a rolagem.")).toBeAttached();
  await historico.evaluate(el=>{el.scrollTop=120;});
  await expect.poll(()=>historico.evaluate(el=>el.scrollTop)).toBe(120);
  await entrada.press("End");
  const digitacao=entrada.pressSequentially(" continua", {delay:55});
  const evento=await (await request.post("/__evento")).text();
  await expect(historico.getByText(evento)).toHaveCount(1);
  await digitacao;
  await expect(entrada).toBeFocused();
  await expect(entrada).toHaveValue("Rascunho em edição continua");
  await expect.poll(()=>historico.evaluate(el=>el.scrollTop)).toBe(120);
  const seguinte=await (await request.post("/__reconectar")).text();
  await expect(historico.getByText(seguinte)).toHaveCount(1);
  await expect(entrada).toHaveValue("Rascunho em edição continua");
  await expect(central.getByRole("button",{name:/Ana Martins/})).toHaveClass(/selecionada/);
  await entrada.press("End");
  await central.getByRole("button",{name:"Emojis"}).click();
  await central.getByRole("button",{name:"😀",exact:true}).click();
  await expect(entrada).toHaveValue("Rascunho em edição continua😀");
  for(const [estado,icone] of [["Aguardando envio","relogio"],["Aceita pela WAHA","aceito"],["Enviada","check"],["Entregue","duplo"],["Visualizada","duplo"],["Falha no envio","alerta"],["Envio inconclusivo","incerto"]]){
    await expect(central.getByRole("img",{name:estado,exact:true})).toHaveAttribute("data-icone",icone);
  }
  await expect(central.locator(".data-mensagem")).toHaveCount(1);
  const fixar=central.getByRole("button",{name:"Fixar neste navegador"});
  await fixar.click();
  await expect(central.getByRole("button",{name:"Desafixar neste navegador"})).toHaveAttribute("aria-pressed","true");
  await central.getByRole("button",{name:"Informações",exact:true}).click();
  await expect(central.locator(".ficha").getByText(/Empresa fictícia/)).toBeVisible();
  await historico.evaluate(el=>{el.scrollTop=40;});
  await page.screenshot({path:info.outputPath("central-orion-completa.png")});
  await central.getByRole("img",{name:"Visualizada",exact:true}).scrollIntoViewIfNeeded();
  await page.screenshot({path:info.outputPath("central-orion-confirmacoes.png")});
});

test("descarta a agenda atrasada ao trocar de conexão",async({page})=>{
  let liberar!:()=>void;
  const atraso=new Promise<void>(resolve=>{liberar=resolve;});
  await page.route("**/api/central-whatsapp/conexoes/1/contatos?*",async route=>{
    await atraso;
    await route.fulfill({json:{contatos:[{id:"5511999999999@c.us",nome:"Contato anterior"}],proxima:null}});
  });
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:"Nova conversa"}).click();
  const conexao=central.getByRole("combobox",{name:"Conexão",exact:true});
  await conexao.selectOption("1");
  const iniciada=page.waitForRequest(r=>r.url().includes("/conexoes/1/contatos?"));
  await central.getByRole("button",{name:"Consultar contatos"}).click();
  const consulta=await iniciada;
  await conexao.selectOption("0");
  liberar();
  const resposta=await consulta.response();
  if(resposta) await resposta.finished();
  await expect(central.getByText("Contato anterior")).toHaveCount(0);
});

test("pesquisa percorre páginas vazias e agrega resultados até o fim",async({page})=>{
  const offsets:number[]=[];
  await page.route("**/api/central-whatsapp/conexoes/1/contatos?*",async route=>{
    const offset=Number(new URL(route.request().url()).searchParams.get("deslocamento"));
    offsets.push(offset);
    const contatos=offset===200?[]:[{id:`5511999999${offset?99:98}@c.us`,nome:offset?"João Final":"João Inicial",telefone:"5511999999999",salvo:true}];
    await route.fulfill({json:{contatos,proxima:offset<400?offset+200:null}});
  });
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:"Nova conversa"}).click();
  await central.getByRole("combobox",{name:"Conexão",exact:true}).selectOption("1");
  await central.getByRole("textbox",{name:"Pesquisar contatos"}).fill("joao");
  await central.getByRole("button",{name:"Pesquisar",exact:true}).click();
  await expect(central.getByRole("button",{name:/^João Inicial/})).toBeVisible();
  await expect(central.getByRole("button",{name:/^João Final/})).toBeVisible();
  await expect(central.getByText("Consultando a agenda…")).toHaveCount(0);
  expect(offsets).toEqual([0,200,400]);
});

test("SSE atualiza confirmações sem inserir outra mensagem",async({page,request})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  await expect(central.getByRole("img",{name:"Aceita pela WAHA",exact:true})).toHaveAttribute("data-icone","aceito");
  await request.post("/__confirmar-envio?estado=enviada_waha");
  await expect(central.getByRole("img",{name:"Enviada",exact:true})).toHaveCount(2);
  await request.post("/__confirmar-envio");
  await expect(central.getByRole("img",{name:"Aceita pela WAHA",exact:true})).toHaveCount(0);
  await expect(central.getByRole("img",{name:"Visualizada",exact:true})).toHaveCount(2);
  await expect(central.getByText("Mensagem fictícia 4 para validar a rolagem.",{exact:true})).toHaveCount(1);
});

test("SSE atualiza a mensagem paginada e inclui um novo cliente @lid sem recarregar",async({page,request})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const fluxo=page.waitForResponse(r=>r.url().includes("primeira_id=200")&&r.ok());
  await central.getByRole("button",{name:"Carregar mensagens anteriores"}).click();
  await fluxo;
  const bolha=central.locator(".linha-mensagem").filter({hasText:"Saída antiga paginada"});
  await expect(bolha.getByRole("img",{name:"Aceita pela WAHA"})).toBeVisible();
  expect(await (await request.post("/__confirmar-antiga")).text()).toBe("1");
  await expect(bolha.getByRole("img",{name:"Visualizada"})).toBeVisible();
  await expect(bolha).toHaveCount(1);
  await request.post("/__novo-cliente");
  await expect(central.getByRole("button",{name:/Cliente LID fictício/})).toHaveCount(1);
});

test("atividade SSE sobe conversa com mídia sem perder o rascunho",async({page,request})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const entrada=central.getByRole("textbox",{name:"Mensagem",exact:true});
  await entrada.fill("Rascunho preservado");
  const linhas=central.locator(".linha");
  await expect(linhas.first()).toContainText("Ana Martins");
  await request.post("/__atividade");
  await expect(linhas.first()).toContainText("Bruno Lima");
  await expect(linhas.first()).toContainText("Áudio");
  await expect(linhas.first().getByLabel("Mensagens não lidas")).toHaveText("1");
  await expect(entrada).toHaveValue("Rascunho preservado");
  await expect(central.getByRole("button",{name:/Ana Martins/})).toHaveClass(/selecionada/);
});

test("pesquisa contatos e exige autenticação para receber eventos",async({page,request})=>{
  expect((await request.get("/api/central-whatsapp/eventos")).status()).toBe(401);
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:"Nova conversa"}).click();
  await central.getByRole("combobox",{name:"Conexão",exact:true}).selectOption("1");
  await central.getByRole("button",{name:"Consultar contatos"}).click();
  await central.getByRole("textbox",{name:"Pesquisar contatos"}).fill("Martins");
  const busca=page.waitForRequest(r=>r.url().includes("busca=Martins"));
  await central.getByRole("button",{name:"Pesquisar",exact:true}).click();
  await busca;
  await central.getByRole("button",{name:/Ana Martins ·/}).click();
  await expect(central.getByRole("textbox",{name:"Telefone com DDI"})).toHaveValue("+5511999999999");
});


test("reserva e executa o texto pelo fluxo existente",async({page})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const entrada=central.getByRole("textbox",{name:"Mensagem",exact:true});
  await entrada.fill("Envio simulado do Orion");
  const requisicao=page.waitForRequest(r=>r.url().includes("/reservar-mensagem"));
  const execucao=page.waitForResponse(r=>r.url().includes("/executar-mensagem"));
  await central.getByRole("button",{name:"Enviar",exact:true}).click();
  expect((await requisicao).postDataJSON()).toMatchObject({conversa_id:1,texto:"Envio simulado do Orion"});
  expect((await execucao).ok()).toBeTruthy();
  await expect(entrada).toHaveValue("");
});


test("carrega e reproduz audio recebido e envia anexo pelo fluxo simulado",async({page})=>{
  await page.goto("/");
  const central=page.frameLocator("iframe");
  await central.getByRole("button",{name:/Ana Martins/}).click();
  const anexo=(texto:string)=>central.locator("article").filter({hasText:texto}).getByRole("button",{name:"Abrir anexo"});
  await anexo("Imagem de teste").click();
  await expect.poll(()=>central.getByAltText("Imagem da conversa").evaluate(el=>(el as HTMLImageElement).naturalWidth)).toBe(1);
  await anexo("Vídeo de teste").click();
  const video=central.locator(".historico video");
  await video.evaluate(async el=>{const v=el as HTMLVideoElement;v.muted=true;await v.play();});
  await expect.poll(()=>video.evaluate(el=>(el as HTMLVideoElement).currentTime)).toBeGreaterThan(0);
  await anexo("Áudio de teste").click();
  const audio=central.locator("audio");
  await expect(audio).toBeAttached();
  await audio.evaluate(async el=>{const a=el as HTMLAudioElement;a.muted=true;await a.play();});
  await expect.poll(()=>audio.evaluate(el=>(el as HTMLAudioElement).currentTime)).toBeGreaterThan(0);
  await central.locator('input[type=file]').setInputFiles({name:"documento.pdf",mimeType:"application/pdf",buffer:Buffer.from("%PDF-1.7")});
  const reserva=page.waitForResponse(r=>r.url().includes("/reservar-anexo"));
  await central.getByRole("button",{name:"Enviar",exact:true}).click();
  expect((await reserva).ok()).toBeTruthy();
});
